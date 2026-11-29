from .inputs import Payload
from .windows import Allocation


def describe(payload: Payload, allocation: Allocation, probe: dict | None) -> dict:
    if allocation.start is None:
        proposed = []
    else:
        proposed = list(range(allocation.start, allocation.start + payload.receipt_count))
    findings = {
        "overlapping_leases": "向手持机负责人核对重叠号段，冻结二次配发。",
        "insufficient_contiguous_space": "暂停新库中央配发，申请扩充上限或结清离线号段。",
        "verified": "可按试领起号及写入上限准备新库配置，并在停写后核对最新领用清册。",
        "native_mismatch": "暂停新库配发，核对数据库会话的自增步长和起点配置。",
    }
    status = allocation.state
    if probe is not None:
        status = "verified" if probe["matches_plan"] else "native_mismatch"
    return {
        "decision": status,
        "handoff": findings[status],
        "legacy_high_watermark": allocation.watermark,
        "requested_start": payload.requested_start,
        "last_allowed": payload.last_allowed,
        "active_lease_count": sum(lease.state == "active" for lease in payload.leases),
        "closed_lease_count": sum(lease.state == "closed" for lease in payload.leases),
        "retained_windows": allocation.holds,
        "lease_conflicts": allocation.conflicts,
        "recommended_start": allocation.start,
        "central_write_ceiling": allocation.write_ceiling,
        "planned_labels": [f"{payload.prefix}-{number:09d}" for number in proposed],
        "native_probe": probe,
    }
