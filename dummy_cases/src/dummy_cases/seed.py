"""Synthetic records loaded at start-up and by every reset.

They cover what the Delivery Pack asks for (an inspection with no completed repair, a case
with a saved note) and every status, so the agent and the acceptance tests can practise the
distinctions that matter: an inspection, an appointment or a note is not a completed repair.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime

from dummy_cases.models import Status

# Fixed so that seeded notes have the same timestamp after every reset.
SEED_NOTE_TIME = datetime(2026, 11, 24, 9, 30, tzinfo=UTC)


@dataclass(frozen=True)
class SeedCase:
    title: str
    status: Status
    report: str
    observations: tuple[str, ...] = ()
    appointment_date: date | None = None
    notes: tuple[str, ...] = ()


SEED_CASES: tuple[SeedCase, ...] = (
    SeedCase(
        # The core scenario: inspected, not repaired.
        title="No hot water in flat",
        status="repair_pending",
        report="No hot water from any tap since 16 November. Cold water works normally.",
        observations=(
            "Inspection visit on 20 November 2026: boiler diverter valve faulty. "
            "Replacement part ordered. Repair not yet carried out.",
        ),
    ),
    SeedCase(
        title="Leaking kitchen tap",
        status="repair_pending",
        report="The kitchen tap drips constantly and water collects under the sink.",
        observations=("Inspection visit on 18 November 2026: tap washer worn.",),
        appointment_date=date(2026, 12, 7),
        notes=(
            "Resident called on 24 November asking for a target date. Passed to the repairs team.",
        ),
    ),
    SeedCase(
        # Booked but not inspected: an appointment is not a repair either.
        title="Cracked bedroom window pane",
        status="repair_pending",
        report="A pane in the bedroom window is cracked from corner to corner.",
        appointment_date=date(2026, 12, 3),
    ),
    SeedCase(
        title="Damp patch on bathroom ceiling",
        status="reported",
        report="A damp patch about 30 cm wide has appeared on the bathroom ceiling.",
    ),
    SeedCase(
        title="Broken front door lock",
        status="completed",
        report="The front door lock is stiff and the key no longer turns.",
        observations=("Repair completed on 12 November 2026: lock cylinder replaced.",),
    ),
)
