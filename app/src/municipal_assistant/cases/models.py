"""Records of the case service, as the Delivery Pack describes them (technical documentation §2.2).

The models are the backend's view of a service it does not own: the hosted service
may add fields, so unknown fields are ignored. The documented ones are checked, and
a record that breaks them is treated as an unexpected answer, never guessed at.

`observations` is documented only as a list, so its items are kept as they come
(text or JSON values) and rendered as text with `observation_text`.
"""

import json
from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

Status = Literal["reported", "repair_pending", "completed"]

# Lengths after trimming whitespace, from the Delivery Pack (POST bodies).
TITLE_MAX = 120
REPORT_MAX = 2000
NOTE_MAX = 1000


class _Record(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class FollowUp(_Record):
    """A note left on a case. It changes nothing else, books nothing, notifies no one."""

    follow_up_id: UUID
    note: str
    created_at: datetime
    case_reference: str | None = None  # in the POST answer; may be absent inside a case


class CaseSummary(_Record):
    case_reference: str
    title: str
    status: Status


class Case(CaseSummary):
    """A case with its history. An inspection among the observations is not a completed repair."""

    report: str
    observations: list[Any]
    appointment_date: date | None
    follow_ups: list[FollowUp]


def observation_text(observation: Any) -> str:
    """An observation as text: as is when it is a string, as compact JSON otherwise."""
    if isinstance(observation, str):
        return observation
    return json.dumps(observation, ensure_ascii=False, sort_keys=True, default=str)
