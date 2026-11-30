"""Deterministic handling of `confirm` and `cancel`, and the read-back (§2.3; D-026).

`ConfirmFlow.handle` runs before the model on every chat message:

| Message | Pending proposal | Result |
| --- | --- | --- |
| `confirm` | yes | that exact proposal is executed once, by this code |
| `confirm` | no | "nothing to confirm"; nothing is written |
| `cancel` | yes or no | the proposal is discarded; nothing is written |
| anything else | yes | the proposal is discarded; the message goes on to the agent |
| anything else | no | the message goes on to the agent |

Executing a proposal, step by step:
1. Snapshot the records the write will change (the case references, or the
   case's note ids), so that a read-back can tell a new record from an old one.
2. Write once. Writes are never retried, by this code or by the client.
3. If the outcome is unknown, read the records back and report what is stored:
   for a case, a new reference whose title and report match; for a note, a new
   `follow_up_id` with the same text. If the read-back also fails, say that the
   record may or may not have been saved.

If the case service is unavailable before anything is sent, nothing was written,
and the proposal stays pending: staff may `confirm` again later. That retry is a
person's decision, not an automatic one. After an unknown outcome the proposal
is always dropped, so a second `confirm` cannot write twice.

Every reply that reports a save contains the record's id (the `follow_up_id`, or
the new case reference): the acceptance tests read only the reply.

Tracing (docs/tracing.md): a `confirm` or `cancel` is a `chat.confirm` span with the
decision, the proposal kind and the outcome; the case-service calls are its children,
and a read-back is a `chat.confirm.read_back` span. Outcomes where the service failed
or the save is uncertain are red. A message for the agent opens no span here.
"""

import logging
from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import UUID

from municipal_assistant.agent.proposals import (
    CONFIRM,
    CaseProposal,
    FollowUpProposal,
    Proposal,
    ProposalStore,
    decide,
)
from municipal_assistant.cases.client import (
    CaseNotFound,
    CaseRejected,
    CaseServiceError,
    CaseUnavailable,
    WriteOutcomeUnknown,
)
from municipal_assistant.cases.models import Case, CaseSummary, FollowUp
from municipal_assistant.tracing import get_tracer, mark_failed, set_attributes, set_chain_kind

logger = logging.getLogger(__name__)

DISCARDED = "The previous proposal was discarded and nothing was saved."
UNAVAILABLE = (
    "The case service is unavailable, so nothing was saved. "
    "This does not mean the case is missing. The proposal is still pending: "
    f"reply {CONFIRM} to try again later, or cancel."
)

Outcome = Literal[
    "saved",
    "saved_after_read_back",
    "not_saved_after_read_back",
    "outcome_unknown",
    "unavailable",
    "not_found",
    "rejected",
    "failed",
    "not_configured",
    "nothing_to_confirm",
    "cancelled",
    "nothing_to_cancel",
]


# Outcomes shown red in Phoenix: the case service failed, or the save is uncertain.
FAILED_OUTCOMES = frozenset(
    {"outcome_unknown", "unavailable", "rejected", "failed", "not_configured"}
)


class CaseService(Protocol):
    """What the confirm flow needs from the case service (`CaseClient` provides it)."""

    def list_cases(self) -> list[CaseSummary]: ...

    def get_case(self, case_reference: str) -> Case: ...

    def create_case(self, title: str, report: str) -> Case: ...

    def add_follow_up(self, case_reference: str, note: str) -> FollowUp: ...


@dataclass(frozen=True)
class WriteResult:
    """A record the case service has stored: the `write_result` field of `/chat`."""

    kind: Literal["case", "follow_up"]
    id: str  # the follow_up_id for a note, the case reference for a new case
    case_reference: str

    def payload(self) -> dict[str, str]:
        return {"kind": self.kind, "id": self.id, "case_reference": self.case_reference}


@dataclass(frozen=True)
class Handled:
    """The turn is answered by this code; the model is not called."""

    reply: str
    outcome: Outcome
    write_result: WriteResult | None = None
    case_reference: str | None = None
    pending: Proposal | None = None  # still pending after this turn (nothing was sent)


@dataclass(frozen=True)
class PassThrough:
    """The message is for the agent. `discarded` was pending and is now gone, unwritten."""

    discarded: Proposal | None


class ConfirmFlow:
    """Applies the write-safety rules for one chat message."""

    def __init__(self, store: ProposalStore, cases: CaseService | None) -> None:
        self._store = store
        self._cases = cases

    def handle(self, chat_id: str, message: str) -> Handled | PassThrough:
        decision = decide(message)
        proposal = self._store.take(chat_id)  # any message consumes the pending proposal
        if decision == "other":
            return PassThrough(discarded=proposal)
        with get_tracer().start_as_current_span("chat.confirm") as span:
            set_chain_kind(span)
            set_attributes(
                span,
                {
                    "confirm.decision": decision,
                    "confirm.proposal": proposal.kind if proposal else "none",
                    "case.reference": _reference(proposal) if proposal else None,
                },
            )
            result = self._decide(chat_id, decision, proposal)
            set_attributes(
                span,
                {
                    "confirm.outcome": result.outcome,
                    "confirm.write_kind": result.write_result.kind if result.write_result else None,
                    "confirm.write_id": result.write_result.id if result.write_result else None,
                    "confirm.still_pending": result.pending is not None,
                },
            )
            if result.outcome in FAILED_OUTCOMES:
                mark_failed(span, f"confirm:{result.outcome}")
            return result

    def _decide(self, chat_id: str, decision: str, proposal: Proposal | None) -> Handled:
        if decision == "cancel":
            if proposal is None:
                return Handled(
                    "There was nothing to cancel, and nothing was saved.", "nothing_to_cancel"
                )
            return Handled(
                "Cancelled. Nothing was saved.", "cancelled", case_reference=_reference(proposal)
            )
        if proposal is None:
            return Handled(
                "There is nothing to confirm: no proposal is pending, so nothing was saved.",
                "nothing_to_confirm",
            )
        result = self._execute(chat_id, proposal)
        logger.info(
            "Confirmed %s: %s%s",
            proposal.kind,
            result.outcome,
            f" ({result.write_result.id})" if result.write_result else "",
        )
        return result

    # ---------------------------------------------------------------- execution

    def _execute(self, chat_id: str, proposal: Proposal) -> Handled:
        if self._cases is None:
            return Handled(
                "The case service is not configured, so nothing was saved. "
                "Please tell the administrator.",
                "not_configured",
            )
        if isinstance(proposal, CaseProposal):
            return self._create_case(chat_id, proposal, self._cases)
        return self._add_note(chat_id, proposal, self._cases)

    def _create_case(self, chat_id: str, proposal: CaseProposal, cases: CaseService) -> Handled:
        try:  # 1. snapshot: a read, nothing is written yet
            before = {summary.case_reference for summary in cases.list_cases()}
        except CaseUnavailable:
            return self._keep_pending(chat_id, proposal)
        except CaseServiceError as error:
            return _not_written(error, proposal)
        try:  # 2. the write, once
            case = cases.create_case(proposal.title, proposal.report)
        except WriteOutcomeUnknown:  # 3. it may be stored: read back
            return self._read_back_case(proposal, before, cases)
        except CaseUnavailable:  # it never left, or the service said 503: not stored
            return self._keep_pending(chat_id, proposal)
        except CaseServiceError as error:
            return _not_written(error, proposal)
        reference = case.case_reference
        return Handled(
            f'Saved: new case {reference}, "{case.title}", with status {case.status}. '
            "Opening a case does not book a visit or notify the resident.",
            "saved",
            WriteResult("case", reference, reference),
            reference,
        )

    def _add_note(self, chat_id: str, proposal: FollowUpProposal, cases: CaseService) -> Handled:
        reference = proposal.case_reference
        try:  # 1. snapshot, which also checks that the case exists
            before = {note.follow_up_id for note in cases.get_case(reference).follow_ups}
        except CaseUnavailable:
            return self._keep_pending(chat_id, proposal)
        except CaseServiceError as error:
            return _not_written(error, proposal)
        try:  # 2. the write, once
            note = cases.add_follow_up(reference, proposal.note)
        except WriteOutcomeUnknown:  # 3. it may be stored: read back
            return self._read_back_note(proposal, before, cases)
        except CaseUnavailable:  # it never left, or the service said 503: not stored
            return self._keep_pending(chat_id, proposal)
        except CaseServiceError as error:
            return _not_written(error, proposal)
        return Handled(
            f"Saved: note {note.follow_up_id} on case {reference}. "
            "A note does not change the case, book a visit or notify anyone.",
            "saved",
            WriteResult("follow_up", str(note.follow_up_id), reference),
            reference,
        )

    def _keep_pending(self, chat_id: str, proposal: Proposal) -> Handled:
        """Nothing was sent: the proposal stays, for a person to confirm again or cancel."""
        self._store.restore(chat_id, proposal)
        return Handled(
            UNAVAILABLE, "unavailable", case_reference=_reference(proposal), pending=proposal
        )

    # ---------------------------------------------------------------- read-back (§2.3, rule 4)

    def _read_back_case(
        self, proposal: CaseProposal, before: set[str], cases: CaseService
    ) -> Handled:
        with get_tracer().start_as_current_span("chat.confirm.read_back") as span:
            set_chain_kind(span)
            result = self._read_back_case_records(proposal, before, cases)
            span.set_attribute("confirm.outcome", result.outcome)
            return result

    def _read_back_case_records(
        self, proposal: CaseProposal, before: set[str], cases: CaseService
    ) -> Handled:
        try:
            new = [s for s in cases.list_cases() if s.case_reference not in before]
            matches = [
                s.case_reference
                for s in new
                if s.title == proposal.title
                and cases.get_case(s.case_reference).report == proposal.report
            ]
        except CaseServiceError:
            return Handled(
                "The case service did not confirm the save, and I could not read the case "
                "list back. The case may or may not have been saved: check the case list "
                "before trying again.",
                "outcome_unknown",
            )
        if not matches:
            return Handled(
                "The case service did not confirm the save. I read the case list back and the "
                "case is not there, so nothing was saved. You can ask me to prepare it again.",
                "not_saved_after_read_back",
            )
        reference = matches[0]
        reply = (
            "The case service did not confirm the save in time, so I read the case list back: "
            f"the new case {reference} is stored."
        )
        if len(matches) > 1:
            reply += (
                f" It was stored more than once ({', '.join(matches)}): tell the administrator."
            )
        return Handled(
            reply, "saved_after_read_back", WriteResult("case", reference, reference), reference
        )

    def _read_back_note(
        self, proposal: FollowUpProposal, before: set[UUID], cases: CaseService
    ) -> Handled:
        with get_tracer().start_as_current_span("chat.confirm.read_back") as span:
            set_chain_kind(span)
            result = self._read_back_note_records(proposal, before, cases)
            span.set_attribute("confirm.outcome", result.outcome)
            return result

    def _read_back_note_records(
        self, proposal: FollowUpProposal, before: set[UUID], cases: CaseService
    ) -> Handled:
        reference = proposal.case_reference
        try:
            notes = cases.get_case(reference).follow_ups
        except CaseServiceError:
            return Handled(
                f"The case service did not confirm the save, and I could not read case {reference} "
                "back. The note may or may not have been saved: check the case panel before "
                "trying again.",
                "outcome_unknown",
                case_reference=reference,
            )
        matches = [n for n in notes if n.follow_up_id not in before and n.note == proposal.note]
        if not matches:
            return Handled(
                f"The case service did not confirm the save. I read case {reference} back and the "
                "note is not there, so nothing was saved. You can ask me to prepare it again.",
                "not_saved_after_read_back",
                case_reference=reference,
            )
        follow_up_id = str(matches[0].follow_up_id)
        return Handled(
            "The case service did not confirm the save in time, so I read the case back: "
            f"note {follow_up_id} is stored on case {reference}.",
            "saved_after_read_back",
            WriteResult("follow_up", follow_up_id, reference),
            reference,
        )


def _not_written(error: CaseServiceError, proposal: Proposal) -> Handled:
    """A definite failure before or at the write: nothing was stored."""
    reference = _reference(proposal)
    thing = "case" if isinstance(proposal, CaseProposal) else "note"
    if isinstance(error, CaseNotFound) and reference:
        return Handled(
            f"Case {reference} was not found in the case list, so the note was not saved.",
            "not_found",
            case_reference=reference,
        )
    if isinstance(error, CaseRejected):
        return Handled(
            f"The case service rejected the {thing}, so nothing was saved.",
            "rejected",
            case_reference=reference,
        )
    logger.error("Case service failure on a confirmed %s: %s (%s)", thing, error.kind, error)
    return Handled(
        "The case service could not be used, so nothing was saved. Please tell the administrator.",
        "failed",
        case_reference=reference,
    )


def _reference(proposal: Proposal) -> str | None:
    return proposal.case_reference if isinstance(proposal, FollowUpProposal) else None
