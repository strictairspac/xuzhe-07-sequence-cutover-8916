from dataclasses import dataclass


@dataclass(frozen=True)
class TrialPlan:
    """The part of the cutover plan that must survive an interrupted attempt unchanged."""

    prefix: str
    start: int
    receipt_count: int
    watermark: int
    write_ceiling: int

    @property
    def expected(self) -> list[int]:
        return list(range(self.start, self.start + self.receipt_count))

    def label(self, barcode: int) -> str:
        return f"{self.prefix}-{barcode:09d}"
