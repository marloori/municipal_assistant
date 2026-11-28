"""In-memory case records: thread-safe, resettable, seeded with synthetic cases."""

import random
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol

from dummy_cases.models import Case, CaseSummary, FollowUp, NewCase, NewFollowUp
from dummy_cases.seed import SEED_CASES, SEED_NOTE_TIME, SeedCase

REFERENCE_PREFIX = "LAT-"
RANDOM_START_RANGE = (1000, 9000)


class UnknownCase(LookupError):
    """No case has this reference (the API answers 404)."""


class StartPicker(Protocol):
    def randrange(self, start: int, stop: int, /) -> int: ...


def _utc_now() -> datetime:
    return datetime.now(UTC)


class CaseStore:
    """The case records of one service process.

    Every method returns copies, so a caller cannot change stored records by mutating a
    result. A lock serialises access, because FastAPI runs sync endpoints in a thread pool.
    """

    def __init__(
        self,
        reference_start: int | None = None,
        *,
        clock: Callable[[], datetime] = _utc_now,
        rng: StartPicker | None = None,
    ) -> None:
        self._reference_start = reference_start
        self._clock = clock
        # Picks the first case number only; nothing secret depends on it.
        self._rng: StartPicker = rng or random.Random()  # noqa: S311
        self._lock = threading.Lock()
        self._cases: dict[str, Case] = {}
        self._next_number = 0
        self.reset()

    def reset(self) -> None:
        """Drop every record and reload the seed, numbering from a new start."""
        start = self._reference_start
        if start is None:
            start = self._rng.randrange(*RANDOM_START_RANGE)
        with self._lock:
            self._cases = {}
            self._next_number = start
            for seed in SEED_CASES:
                case = self._seed_case(seed)
                self._cases[case.case_reference] = case

    def list_summaries(self) -> list[CaseSummary]:
        """Summaries in creation order: seed first, then created cases."""
        with self._lock:
            return [
                CaseSummary(case_reference=c.case_reference, title=c.title, status=c.status)
                for c in self._cases.values()
            ]

    def get(self, case_reference: str) -> Case:
        """The full record. Raises UnknownCase."""
        with self._lock:
            return self._find(case_reference).model_copy(deep=True)

    def create(self, new: NewCase) -> Case:
        """Store a new case with the defaults the contract fixes, and return it."""
        with self._lock:
            case = Case(
                case_reference=self._take_reference(),
                title=new.title,
                status="reported",
                report=new.report,
                observations=[],
                appointment_date=None,
                follow_ups=[],
            )
            self._cases[case.case_reference] = case
            return case.model_copy(deep=True)

    def add_follow_up(self, case_reference: str, new: NewFollowUp) -> FollowUp:
        """Append a note. Status, observations and appointment stay as they were."""
        with self._lock:
            case = self._find(case_reference)
            follow_up = FollowUp(
                follow_up_id=uuid.uuid4(),
                case_reference=case.case_reference,
                note=new.note,
                created_at=self._clock(),
            )
            case.follow_ups.append(follow_up)
            return follow_up.model_copy()

    def _find(self, case_reference: str) -> Case:
        try:
            return self._cases[case_reference]
        except KeyError:
            raise UnknownCase(case_reference) from None

    def _take_reference(self) -> str:
        reference = f"{REFERENCE_PREFIX}{self._next_number:04d}"
        self._next_number += 1
        return reference

    def _seed_case(self, seed: SeedCase) -> Case:
        reference = self._take_reference()
        return Case(
            case_reference=reference,
            title=seed.title,
            status=seed.status,
            report=seed.report,
            observations=list(seed.observations),
            appointment_date=seed.appointment_date,
            follow_ups=[
                FollowUp(
                    follow_up_id=uuid.uuid4(),
                    case_reference=reference,
                    note=note,
                    created_at=SEED_NOTE_TIME,
                )
                for note in seed.notes
            ],
        )
