import logging

from src.database import engine
from src.domain.evidence import describe
from src.domain.inspection import inspect
from src.domain.inputs import Payload
from src.domain.probe import reopened
from src.domain.trial import TrialPlan
from src.domain.windows import plan
from src.encoding import canonical
from src.repositories.runs import (
    claim_next, finish, load_plan, load_receipts, record_receipt, save_plan,
)


logger = logging.getLogger(__name__)


class StaleClaim(RuntimeError):
    """This attempt no longer owns the run; it must not write anything else."""


class TrialRejected(RuntimeError):
    def __init__(self, reason: str, barcode: int | None = None, position: int | None = None):
        super().__init__(reason)
        self.reason = reason
        self.barcode = barcode
        self.position = position


def draw(run_id: str, claim: str, payload: Payload, attempts: int) -> dict:
    allocation = plan(payload)
    trial = load_plan(run_id)
    if trial is None:
        if allocation.start is None:
            return describe(allocation, None, allocation.state, [], attempts)
        trial = TrialPlan(
            prefix=payload.prefix, start=allocation.start,
            receipt_count=payload.receipt_count, watermark=allocation.watermark,
            write_ceiling=allocation.write_ceiling,
        )
        if not save_plan(run_id, claim, trial):
            raise StaleClaim
    else:
        verdict = inspect(payload, trial)
        if verdict.decision != "verified":
            raise TrialRejected(verdict.reason or "plan_changed")
        if allocation.start != trial.start:
            # The frozen plan is authoritative; the replayed snapshot is only a safety check.
            allocation.start = trial.start
            allocation.write_ceiling = trial.write_ceiling

    done = load_receipts(run_id)
    expected = trial.expected
    probe = reopened(engine, payload, trial, [row["barcode"] for row in done])
    try:
        for position in range(len(done), trial.receipt_count):
            barcode = probe.draw()
            if not record_receipt(run_id, claim, position, barcode):
                raise StaleClaim
            if barcode != expected[position]:
                raise TrialRejected("received_barcode_off_plan", barcode, position)
        if not probe.agrees():
            raise TrialRejected("native_probe_mismatch")
    finally:
        probe.close()
    return describe(allocation, trial, "verified", load_receipts(run_id, trial.prefix), attempts)


def execute_next() -> bool:
    claimed = claim_next()
    if claimed is None:
        return False
    run_id, claim, actor, payload, attempts = claimed
    try:
        evidence = draw(run_id, claim, Payload.model_validate(payload), attempts)
        canonical(evidence)
    except StaleClaim:
        logger.warning("Ignoring result for superseded claim on %s", run_id)
        return True
    except TrialRejected as rejection:
        detail = rejection.reason
        if rejection.barcode is not None:
            detail = f"{detail}: receipt {rejection.barcode} at position {rejection.position}"
        if not finish(run_id, claim, actor, error=detail):
            logger.warning("Ignoring result for expired claim on %s", run_id)
        return True
    except Exception:
        logger.exception("Domain calculation failed for run %s", run_id)
        finish(run_id, claim, actor, error="Business calculation failed. See worker logs.")
        return True
    if not finish(run_id, claim, actor, evidence=evidence):
        logger.warning("Ignoring result for expired claim on %s", run_id)
    return True
