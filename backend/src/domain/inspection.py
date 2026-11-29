from dataclasses import dataclass

from .inputs import Payload
from .trial import TrialPlan


@dataclass(frozen=True)
class Outcome:
    decision: str
    reason: str | None = None


def inspect(payload: Payload, trial: TrialPlan) -> Outcome:
    """Re-read the frozen snapshot before resuming; the pinned plan must still be safe."""
    if max(payload.issued, default=0) != trial.watermark:
        return Outcome("failed", "snapshot_watermark_changed")
    issued = set(payload.issued)
    first, last = trial.start, trial.start + trial.receipt_count - 1
    for lease in payload.leases:
        if lease.state == "active" and lease.first <= last and lease.last >= first:
            return Outcome("failed", "plan_collides_with_active_lease")
    if any(number in issued for number in trial.expected):
        return Outcome("failed", "plan_collides_with_issued_barcode")
    return Outcome("verified")
