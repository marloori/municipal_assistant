"""Request and response bodies of the case service.

Contract: Delivery Pack, page 2; docs/technical-documentation.md §2.2.
"""

from datetime import date, datetime
from typing import Annotated, Literal, get_args
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Status = Literal["reported", "repair_pending", "completed"]
STATUSES: tuple[Status, ...] = get_args(Status)

# Lengths are measured after trimming, as the contract says; the trimmed text is what gets
# stored, so a client should trim before it shows the proposal to the user.
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Report = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class _RequestBody(BaseModel):
    # Unknown fields and type coercion are rejected: the contract says "provide only title and
    # report", and a strict dummy surfaces client bugs before the hosted service does.
    model_config = ConfigDict(extra="forbid", strict=True)


class NewCase(_RequestBody):
    """Body of POST /cases."""

    title: Title
    report: Report


class NewFollowUp(_RequestBody):
    """Body of POST /cases/{case_reference}/follow-ups."""

    note: Note


class FollowUp(BaseModel):
    """A saved note. It changes nothing else on the case."""

    follow_up_id: UUID
    case_reference: str
    note: str
    created_at: datetime


class CaseSummary(BaseModel):
    """One item of GET /cases."""

    case_reference: str
    title: str
    status: Status


class Case(CaseSummary):
    """The full record of GET /cases/{case_reference} and of POST /cases."""

    report: str
    observations: list[str]
    appointment_date: date | None
    follow_ups: list[FollowUp]


FaultMode = Literal["none", "unavailable", "slow"]


class FaultSettings(_RequestBody):
    """Body of POST /_test/outage. An empty body means `unavailable`.

    - `unavailable`: every /cases endpoint answers 503 and nothing is read or written.
    - `slow`: requests are processed, writes included, then the reply waits `delay_s`
      seconds. A client with a shorter timeout sees a timed-out write that was stored,
      the case docs/technical-documentation.md §2.3 says to read back instead of retrying.
    - `none`: normal service.
    """

    model_config = ConfigDict(strict=False)  # accept 5 as well as 5.0 for delay_s

    mode: FaultMode = "unavailable"
    delay_s: float = Field(default=0.0, ge=0, le=120)

    @model_validator(mode="after")
    def _slow_needs_a_delay(self) -> "FaultSettings":
        if self.mode == "slow" and self.delay_s <= 0:
            raise ValueError("mode 'slow' needs delay_s > 0")
        return self
