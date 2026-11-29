from sqlalchemy import Engine, text

from .inputs import Payload

DROP = text("DROP TEMPORARY TABLE IF EXISTS specimen_barcode_probe")


def native_probe(db: Engine, payload: Payload, start: int) -> dict:
    with db.connect() as connection:
        try:
            connection.execute(text(
                "CREATE TEMPORARY TABLE specimen_barcode_probe ("
                "barcode BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY, "
                "imported BOOLEAN NOT NULL) ENGINE=InnoDB AUTO_INCREMENT=:start"
            ), {"start": start})
            if payload.issued:
                connection.execute(text(
                    "INSERT INTO specimen_barcode_probe (barcode, imported) VALUES (:barcode, TRUE)"
                ), [{"barcode": barcode} for barcode in sorted(payload.issued)])
            receipts = []
            for _ in range(payload.receipt_count):
                entry = connection.execute(text(
                    "INSERT INTO specimen_barcode_probe (imported) VALUES (FALSE)"
                ))
                receipts.append(int(entry.lastrowid))
            stored = connection.execute(text(
                "SELECT barcode FROM specimen_barcode_probe WHERE imported = FALSE ORDER BY barcode"
            )).scalars().all()
            imported = connection.execute(text(
                "SELECT COUNT(*) FROM specimen_barcode_probe WHERE imported = TRUE"
            )).scalar_one()
            expected = list(range(start, start + payload.receipt_count))
            return {
                "generator": "MySQL AUTO_INCREMENT",
                "session_increment": connection.execute(text(
                    "SELECT @@auto_increment_increment"
                )).scalar_one(),
                "received": receipts,
                "stored": list(stored),
                "imported_count": imported,
                "matches_plan": receipts == stored == expected and imported == len(payload.issued),
            }
        finally:
            connection.rollback()
            connection.execute(DROP)
            connection.commit()
