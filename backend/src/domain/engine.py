from sqlalchemy import Engine

from .evidence import describe
from .inputs import Payload
from .inspection import native_probe
from .windows import plan


def compute(payload: Payload, db: Engine) -> dict:
    allocation = plan(payload)
    probe = None
    if allocation.start is not None:
        probe = native_probe(db, payload, allocation.start)
    return describe(payload, allocation, probe)
