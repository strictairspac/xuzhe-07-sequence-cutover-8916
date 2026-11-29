from sqlalchemy import and_, or_, select

from src.constants import Action, LEASE_MS, MAX_ATTEMPTS, Status
from src.database import engine
from src.domain.trial import TrialPlan
from src.encoding import checksum, new_id, now_ms
from src.models import inputs, plans, receipts, results, runs
from src.repositories.audit import record


public = [column for column in runs.c if column.name not in {"claim", "lease_at_ms"}]


def enqueue(batch_id: str, actor: str):
    row = {
        "id": new_id(), "input_id": batch_id, "actor": actor,
        "status": Status.QUEUED, "attempts": 0, "created_at_ms": now_ms(),
    }
    with engine.begin() as connection:
        connection.execute(runs.insert().values(**row))
        record(connection, actor, Action.QUEUE, row["id"])
    return row


def retry(run_id: str, actor: str):
    """Put an interrupted run back in the queue so a new execution can finish the same job."""
    with engine.begin() as connection:
        changed = connection.execute(runs.update().where(
            runs.c.id == run_id, runs.c.status.in_((Status.QUEUED, Status.RUNNING)),
        ).values(
            status=Status.QUEUED, claim=None, lease_at_ms=None, attempts=0,
            finished_at_ms=None, error=None,
        )).rowcount
        if changed != 1:
            return None
        record(connection, actor, Action.RETRY, run_id)
    return get_run(run_id)


def claim_next():
    with engine.begin() as connection:
        now = now_ms()
        claimable = or_(
            runs.c.status == Status.QUEUED,
            and_(runs.c.status == Status.RUNNING, runs.c.lease_at_ms <= now),
        )
        query = select(runs).where(claimable).order_by(runs.c.created_at_ms, runs.c.id)
        row = connection.execute(query.limit(1).with_for_update(skip_locked=True)).mappings().first()
        if row is None:
            return None
        if row["attempts"] >= MAX_ATTEMPTS:
            connection.execute(runs.update().where(runs.c.id == row["id"]).values(
                status=Status.FAILED, finished_at_ms=now, claim=None, lease_at_ms=None,
                error="Execution lease expired repeatedly",
            ))
            record(connection, row["actor"], Action.COMPLETE, row["id"])
            return None
        claim = new_id()
        connection.execute(runs.update().where(runs.c.id == row["id"]).values(
            status=Status.RUNNING, attempts=row["attempts"] + 1, claim=claim, lease_at_ms=now + LEASE_MS,
        ))
        payload = connection.execute(select(inputs.c.payload).where(inputs.c.id == row["input_id"])).scalar_one()
        return row["id"], claim, row["actor"], payload, row["attempts"] + 1


def load_plan(run_id: str):
    with engine.connect() as connection:
        row = connection.execute(select(plans).where(plans.c.run_id == run_id)).mappings().first()
    if row is None:
        return None
    return TrialPlan(
        prefix=row["prefix"], start=row["start"], receipt_count=row["receipt_count"],
        watermark=row["watermark"], write_ceiling=row["write_ceiling"],
    )


def save_plan(run_id: str, claim: str, trial: TrialPlan) -> bool:
    """Persist the frozen trial plan once; a later attempt reuses it verbatim."""
    with engine.begin() as connection:
        held = connection.execute(runs.update().where(
            runs.c.id == run_id, runs.c.claim == claim, runs.c.status == Status.RUNNING,
        ).values(lease_at_ms=now_ms() + LEASE_MS)).rowcount
        if held != 1:
            return False
        if connection.execute(select(plans.c.run_id).where(plans.c.run_id == run_id)).first():
            return True
        connection.execute(plans.insert().values(
            run_id=run_id, prefix=trial.prefix, start=trial.start,
            receipt_count=trial.receipt_count, watermark=trial.watermark,
            write_ceiling=trial.write_ceiling, created_at_ms=now_ms(),
        ))
        return True


def load_receipts(run_id: str, prefix: str | None = None) -> list[dict]:
    query = select(receipts.c.position, receipts.c.barcode, receipts.c.created_at_ms).where(
        receipts.c.run_id == run_id
    ).order_by(receipts.c.position)
    with engine.connect() as connection:
        rows = [dict(row) for row in connection.execute(query).mappings()]
    if prefix is not None:
        for row in rows:
            row["label"] = f"{prefix}-{row['barcode']:09d}"
    return rows


def record_receipt(run_id: str, claim: str, position: int, barcode: int) -> bool:
    """Keep one drawn number under the current claim.

    The lease/claim check and the receipt insert share a transaction, so a receipt arriving after
    another execution has taken over the run is rejected instead of being written to the run.
    Repeating a position already kept under the same claim is a no-op.
    """
    with engine.begin() as connection:
        held = connection.execute(runs.update().where(
            runs.c.id == run_id, runs.c.claim == claim, runs.c.status == Status.RUNNING,
        ).values(lease_at_ms=now_ms() + LEASE_MS)).rowcount
        if held != 1:
            return False
        existing = connection.execute(select(receipts.c.barcode).where(
            receipts.c.run_id == run_id, receipts.c.position == position,
        )).scalar_one_or_none()
        if existing is not None:
            return existing == barcode
        connection.execute(receipts.insert().values(
            run_id=run_id, position=position, barcode=barcode, claim=claim, created_at_ms=now_ms(),
        ))
        return True


def finish(run_id: str, claim: str, actor: str, evidence=None, error=None) -> bool:
    with engine.begin() as connection:
        statement = runs.update().where(
            runs.c.id == run_id, runs.c.claim == claim, runs.c.status == Status.RUNNING,
        ).values(
            status=Status.FAILED if error else Status.SUCCEEDED, finished_at_ms=now_ms(),
            claim=None, lease_at_ms=None, error=error,
        )
        if connection.execute(statement).rowcount != 1:
            return False
        if error is None:
            connection.execute(results.insert().values(
                run_id=run_id, checksum=checksum(evidence), evidence=evidence,
            ))
        record(connection, actor, Action.COMPLETE, run_id)
        return True


def progress(run_id: str) -> dict:
    plan = load_plan(run_id)
    kept = load_receipts(run_id, plan.prefix if plan else None)
    return {
        "plan": None if plan is None else {
            "prefix": plan.prefix, "start": plan.start, "receipt_count": plan.receipt_count,
            "write_ceiling": plan.write_ceiling,
        },
        "confirmed_receipts": kept,
        "confirmed_through": kept[-1]["barcode"] if kept else None,
    }


def get_run(run_id: str):
    query = select(*public, results.c.evidence, results.c.checksum).select_from(
        runs.outerjoin(results, runs.c.id == results.c.run_id)
    ).where(runs.c.id == run_id)
    with engine.connect() as connection:
        row = connection.execute(query).mappings().first()
        if row is None:
            return None
        value = dict(row)
        value.update(progress(run_id))
        return value


def list_runs(limit: int, offset: int):
    results_query = select(*public).order_by(runs.c.created_at_ms.desc(), runs.c.id.desc())
    with engine.connect() as connection:
        return [dict(row) for row in connection.execute(results_query.limit(limit).offset(offset)).mappings()]
