"""Resumable trial-drawing tests. Requires a reachable database (see README env)."""
from uuid import uuid4

import pytest
from sqlalchemy import text

from src.constants import Status
from src.database import engine
from src.domain.inputs import Payload
from src.domain.trial import TrialPlan
from src.domain.windows import plan as make_plan
from src.models import plans, receipts, results, runs
from src.repositories.runs import (
    claim_next, finish, get_run, load_plan, load_receipts, record_receipt, save_plan,
)
from src.services.execution import TrialRejected, draw

SAMPLE = {
    "prefix": "YLPS",
    "issued": [81204, 81223, 81226, 81227, 81231],
    "leases": [
        {"handheld": "YL-FOREST-02", "first": 81238, "last": 81244, "state": "active"},
        {"handheld": "YL-RIDGE-07", "first": 81234, "last": 81237, "state": "active"},
        {"handheld": "YL-VALLEY-03", "first": 81251, "last": 81257, "state": "closed"},
    ],
    "requested_start": 81232,
    "last_allowed": 81300,
    "receipt_count": 5,
}


@pytest.fixture()
def batch():
    batch_id, run_id = str(uuid4()), str(uuid4())
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO input_batches (id, label, owner, checksum, payload, is_demo, created_at_ms) "
            "VALUES (:id, 'test', 'operator@demo.local', 'x', :payload, 0, 1)"
        ), {"id": batch_id, "payload": __import__("json").dumps(SAMPLE)})
        connection.execute(text(
            "INSERT INTO runs (id, input_id, actor, status, created_at_ms, attempts) "
            "VALUES (:id, :input_id, 'operator@demo.local', 'queued', 1, 0)"
        ), {"id": run_id, "input_id": batch_id})
    yield batch_id, run_id
    with engine.begin() as connection:
        connection.execute(receipts.delete().where(receipts.c.run_id == run_id))
        connection.execute(plans.delete().where(plans.c.run_id == run_id))
        connection.execute(results.delete().where(results.c.run_id == run_id))
        connection.execute(runs.delete().where(runs.c.id == run_id))
        connection.execute(text("DELETE FROM input_batches WHERE id = :id"), {"id": batch_id})


def claim(run_id):
    while True:
        found = claim_next()
        assert found is not None
        if found[0] == run_id:
            return found


def test_resumes_remaining_barcodes_without_duplicates(batch):
    _, run_id = batch
    payload = Payload.model_validate(SAMPLE)

    first_run = claim(run_id)
    first = draw(run_id, first_run[1], payload, 1)
    assert first["decision"] == "verified"
    kept = load_receipts(run_id)
    start = make_plan(payload).start
    assert start == 81245
    expected = list(range(start, start + 5))
    assert [row["barcode"] for row in kept] == expected

    # Simulate a dropped connection: put the run back to a re-claimable state with only a prefix
    # of its receipts kept.
    with engine.begin() as connection:
        connection.execute(runs.update().where(runs.c.id == run_id).values(
            status=Status.QUEUED, claim=None, lease_at_ms=None, attempts=0))
        connection.execute(receipts.delete().where(
            receipts.c.run_id == run_id, receipts.c.position >= 2))

    second_run = claim(run_id)
    plan_before = load_plan(run_id)
    resumed = draw(run_id, second_run[1], payload, 2)
    assert resumed["decision"] == "verified"
    assert load_plan(run_id) == plan_before
    kept = load_receipts(run_id)
    start = make_plan(payload).start
    assert start == 81245
    expected = list(range(start, start + 5))
    assert [row["barcode"] for row in kept] == expected
    assert [row["position"] for row in kept] == list(range(5))
    assert resumed["draw_progress"]["confirmed_count"] == 5
    assert resumed["draw_progress"]["attempts"] == 2
    assert finish(run_id, second_run[1], second_run[2], evidence=resumed)


def test_repeated_receipt_under_same_claim_is_idempotent(batch):
    _, run_id = batch
    payload = Payload.model_validate(SAMPLE)
    run = claim(run_id)
    draw(run_id, run[1], payload, 1)
    before = load_receipts(run_id)
    start = make_plan(payload).start
    assert record_receipt(run_id, run[1], 0, start)
    assert not record_receipt(run_id, run[1], 0, start + 100)
    assert load_receipts(run_id) == before


def test_late_receipt_from_superseded_claim_is_rejected(batch):
    _, run_id = batch
    payload = Payload.model_validate(SAMPLE)

    original = claim(run_id)
    draw(run_id, original[1], payload, 1)
    # Force a takeover of the same run by a new claim.
    with engine.begin() as connection:
        connection.execute(runs.update().where(runs.c.id == run_id).values(
            status=Status.RUNNING, lease_at_ms=0))
    successor = claim(run_id)
    assert successor[1] != original[1]

    kept = [row["barcode"] for row in load_receipts(run_id)]
    assert not record_receipt(run_id, original[1], len(kept), 81999)
    assert [row["barcode"] for row in load_receipts(run_id)] == kept
    assert not finish(run_id, original[1], original[2], error="late")
    assert get_run(run_id)["status"] == Status.RUNNING


def test_off_plan_barcode_fails_and_keeps_drawn_number(batch):
    _, run_id = batch
    payload = Payload.model_validate(SAMPLE)
    run = claim(run_id)

    # Pin a plan whose expected numbers do not match the generator's real start.
    wrong = TrialPlan(prefix="YLPS", start=1, receipt_count=5, watermark=81231, write_ceiling=81300)
    assert save_plan(run_id, run[1], wrong)
    with pytest.raises(TrialRejected) as caught:
        draw(run_id, run[1], payload, 1)
    assert caught.value.reason == "received_barcode_off_plan"
    kept = load_receipts(run_id)
    # Seeding the issued list pushed the generator past the legacy watermark, so the real draw
    # is 81232 while the pinned plan expects 1..5: the mismatch is judged and the number is kept.
    assert [row["barcode"] for row in kept] == [81232]
    assert finish(run_id, run[1], run[2], error=caught.value.reason)
    assert get_run(run_id)["status"] == Status.FAILED
    assert get_run(run_id)["confirmed_through"] == 81232
