from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Barcode = Annotated[int, Field(ge=1, le=999_999_999)]
Code = Annotated[str, Field(min_length=1, max_length=24, pattern=r"^[A-Z0-9][A-Z0-9-]*$")]


class Lease(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    handheld: Code
    first: Barcode
    last: Barcode
    state: Literal["active", "closed"]

    @model_validator(mode="after")
    def interval(self):
        if self.first > self.last:
            raise ValueError("lease endpoints must be ordered")
        return self


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    prefix: Annotated[str, Field(min_length=2, max_length=6, pattern=r"^[A-Z]+$")]
    issued: Annotated[list[Barcode], Field(max_length=600)]
    leases: Annotated[list[Lease], Field(max_length=60)]
    requested_start: Barcode
    last_allowed: Barcode
    receipt_count: Annotated[int, Field(ge=1, le=40)]

    @model_validator(mode="after")
    def unique_snapshot(self):
        if len(set(self.issued)) != len(self.issued):
            raise ValueError("import contains duplicate barcode numbers")
        sites = [lease.handheld for lease in self.leases if lease.state == "active"]
        if len(set(sites)) != len(sites):
            raise ValueError("each handheld may have one active lease")
        if self.requested_start > self.last_allowed:
            raise ValueError("requested start exceeds the cutover ceiling")
        return self
