from dataclasses import dataclass, field

from .inputs import Payload


@dataclass
class Allocation:
    watermark: int
    start: int | None = None
    write_ceiling: int | None = None
    state: str = "ready"
    holds: list[dict] = field(default_factory=list)
    conflicts: list[dict] = field(default_factory=list)
    requested_start: int | None = None
    last_allowed: int | None = None
    active_lease_count: int = 0
    closed_lease_count: int = 0


def plan(payload: Payload) -> Allocation:
    watermark = max(payload.issued, default=0)
    result = Allocation(
        watermark, requested_start=payload.requested_start, last_allowed=payload.last_allowed,
        active_lease_count=sum(lease.state == "active" for lease in payload.leases),
        closed_lease_count=sum(lease.state == "closed" for lease in payload.leases),
    )
    active = sorted(
        (lease for lease in payload.leases if lease.state == "active"),
        key=lambda lease: (lease.first, lease.last, lease.handheld),
    )
    for index, left in enumerate(active):
        for right in active[index + 1:]:
            if right.first > left.last:
                break
            result.conflicts.append({
                "handhelds": [left.handheld, right.handheld],
                "first": right.first,
                "last": min(left.last, right.last),
            })
    if result.conflicts:
        result.state = "overlapping_leases"
        return result

    candidate = max(payload.requested_start, watermark + 1)
    ceiling = payload.last_allowed
    for lease in active:
        candidate_last = candidate + payload.receipt_count - 1
        if lease.last < candidate:
            continue
        if lease.first > candidate_last:
            ceiling = min(ceiling, lease.first - 1)
            break
        result.holds.append({
            "handheld": lease.handheld,
            "lease": [lease.first, lease.last],
            "rejected_start": candidate,
            "free_prefix_length": max(0, lease.first - candidate),
        })
        candidate = lease.last + 1
    if candidate + payload.receipt_count - 1 > ceiling:
        result.state = "insufficient_contiguous_space"
        return result
    result.start = candidate
    result.write_ceiling = ceiling
    return result
