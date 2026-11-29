from src.encoding import canonical


def make_export(profile: dict, run: dict) -> str:
    return canonical({
        "project": profile["project"], "direction": profile["direction"],
        "run_id": run["id"], "input_id": run["input_id"], "checksum": run["checksum"],
        "status": run["status"], "confirmed_through": run["confirmed_through"],
        "confirmed_receipts": run["confirmed_receipts"], "evidence": run["evidence"],
    })
