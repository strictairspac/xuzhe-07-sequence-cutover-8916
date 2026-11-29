from .trial import TrialPlan
from .windows import Allocation


def describe(allocation: Allocation, trial: TrialPlan | None, decision: str,
             receipts: list[dict], attempts: int, reason: str | None = None) -> dict:
    plan = trial
    findings = {
        "verified": "可按试领起号及写入上限准备新库配置，并在停写后核对最新领用清册。",
        "failed": "暂停新库配发，按已留存的实领号码与新库值班员核对后重新申请试领。",
        "overlapping_leases": "向手持机负责人核对重叠号段，冻结二次配发。",
        "insufficient_contiguous_space": "暂停新库中央配发，申请扩充上限或结清离线号段。",
    }
    return {
        "decision": decision,
        "failure_reason": reason,
        "handoff": findings[decision],
        "legacy_high_watermark": allocation.watermark,
        "requested_start": allocation.requested_start,
        "last_allowed": allocation.last_allowed,
        "active_lease_count": allocation.active_lease_count,
        "closed_lease_count": allocation.closed_lease_count,
        "retained_windows": allocation.holds,
        "lease_conflicts": allocation.conflicts,
        "recommended_start": plan.start if plan else None,
        "central_write_ceiling": plan.write_ceiling if plan else None,
        "planned_labels": [plan.label(barcode) for barcode in plan.expected] if plan else [],
        "draw_progress": {
            "planned_count": plan.receipt_count,
            "confirmed_count": len(receipts),
            "confirmed_through": receipts[-1]["barcode"] if receipts else None,
            "attempts": attempts,
        } if plan else None,
        "confirmed_receipts": receipts,
    }
