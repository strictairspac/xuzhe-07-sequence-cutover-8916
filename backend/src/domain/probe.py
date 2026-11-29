from sqlalchemy import Engine, text

from .inputs import Payload
from .trial import TrialPlan

DROP = text("DROP TEMPORARY TABLE IF EXISTS specimen_barcode_probe")


class Probe:
    """A session-private MySQL AUTO_INCREMENT table used for one execution attempt.

    Each attempt spends a fresh connection, so the session generator is re-armed at the pinned
    start. Numbers confirmed on earlier attempts are seeded as imported rows and never drawn
    again; the next real draw must land exactly on the plan's first missing barcode.
    """

    def __init__(self, connection, payload: Payload, trial: TrialPlan, done: list[int]):
        self.connection = connection
        self.trial = trial
        self.done = list(done)
        self.received: list[int] = []
        connection.execute(text(
            "CREATE TEMPORARY TABLE specimen_barcode_probe ("
            "barcode BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY, "
            "imported BOOLEAN NOT NULL) ENGINE=InnoDB AUTO_INCREMENT=:start"
        ), {"start": trial.start})
        seeded = sorted(set(payload.issued) | set(done))
        self.seeded_count = len(seeded)
        connection.execute(text(
            "INSERT INTO specimen_barcode_probe (barcode, imported) VALUES (:barcode, TRUE)"
        ), [{"barcode": barcode} for barcode in seeded])
        self.connection.commit()

    def draw(self) -> int:
        cursor = self.connection.execute(text(
            "INSERT INTO specimen_barcode_probe (imported) VALUES (FALSE)"
        ))
        barcode = int(cursor.lastrowid)
        self.connection.commit()
        self.received.append(barcode)
        self.done.append(barcode)
        return barcode

    def agrees(self) -> bool:
        drawn = self.connection.execute(text(
            "SELECT barcode FROM specimen_barcode_probe WHERE imported = FALSE ORDER BY barcode"
        )).scalars().all()
        imported = self.connection.execute(text(
            "SELECT COUNT(*) FROM specimen_barcode_probe WHERE imported = TRUE"
        )).scalar_one()
        return (
            list(drawn) == sorted(self.received)
            and imported == self.seeded_count
            and self.done == self.trial.expected[: len(self.done)]
        )

    def close(self) -> None:
        try:
            self.connection.execute(DROP)
            self.connection.commit()
        except Exception:
            self.connection.rollback()
        finally:
            self.connection.close()


def reopened(engine: Engine, payload: Payload, trial: TrialPlan, done: list[int]) -> Probe:
    connection = engine.connect()
    try:
        return Probe(connection, payload, trial, done)
    except Exception:
        connection.close()
        raise
