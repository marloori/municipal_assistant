"""Write proposals: what the model may suggest, and all a `confirm` can execute (D-026).

Write safety (technical documentation §2.3):
1. The model can only *propose* a write. The proposal is validated here, shown to
   staff word for word (`proposal_text`) and stored server-side for the chat.
2. Only a following message of exactly `confirm` executes **that** proposal,
   through deterministic code (`agent/confirm.py`). No model call ever writes.
3. `cancel` or any other message discards it.

"Exactly `confirm`" means the whole message, after removing the surrounding
whitespace a text box may add. `Confirm`, `confirm.` or `yes, confirm` are other
messages: they discard the proposal instead of executing it. A strict rule may
cost staff one retyped request; a loose one could write something unexpected.

The store is in memory, one proposal per chat: a single-instance pilot
(technical documentation §14). Proposals expire, so that a `confirm` typed long
after cannot execute a forgotten one.
"""

import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from municipal_assistant.cases.client import REFERENCE_MAX
from municipal_assistant.cases.models import NOTE_MAX, REPORT_MAX, TITLE_MAX

CONFIRM = "confirm"
CANCEL = "cancel"

Decision = Literal["confirm", "cancel", "other"]


class ProposalInvalid(ValueError):
    """A proposed write breaks the case service's limits; nothing is stored."""


@dataclass(frozen=True)
class CaseProposal:
    """A new repair case. The service assigns the reference and `status=reported`."""

    title: str
    report: str
    kind: Literal["case"] = "case"


@dataclass(frozen=True)
class FollowUpProposal:
    """A note on an existing case. It changes nothing else, books nothing, notifies no one."""

    case_reference: str
    note: str
    kind: Literal["follow_up"] = "follow_up"


Proposal = CaseProposal | FollowUpProposal


def case_proposal(title: str, report: str) -> CaseProposal:
    """A validated new-case proposal: trimmed, within the Delivery Pack's lengths."""
    title, report = title.strip(), report.strip()
    _check("title", title, TITLE_MAX, multiline=False)
    _check("report", report, REPORT_MAX, multiline=True)
    return CaseProposal(title=title, report=report)


def follow_up_proposal(case_reference: str, note: str) -> FollowUpProposal:
    """A validated note proposal on a case reference discovered through the case service."""
    case_reference, note = case_reference.strip(), note.strip()
    _check("case_reference", case_reference, REFERENCE_MAX, multiline=False)
    _check("note", note, NOTE_MAX, multiline=True)
    return FollowUpProposal(case_reference=case_reference, note=note)


def _check(field: str, value: str, maximum: int, *, multiline: bool) -> None:
    if not 1 <= len(value) <= maximum:
        raise ProposalInvalid(f"{field} must be 1-{maximum} characters after trimming.")
    allowed = "\n\t" if multiline else ""
    if any(not (ch.isprintable() or ch in allowed) for ch in value):
        raise ProposalInvalid(f"{field} contains control characters.")


def proposal_text(proposal: Proposal) -> str:
    """The exact record staff are asked to check, followed by how to confirm or cancel."""
    if isinstance(proposal, CaseProposal):
        body = (
            "I can open this new repair case. Check it before saving.\n"
            f"Title: {proposal.title}\n"
            f"Report: {proposal.report}"
        )
    else:
        body = (
            f"I can leave this note on case {proposal.case_reference} for the repairs team. "
            "Check it before saving.\n"
            f"Note: {proposal.note}\n"
            "A note does not change the case, book a visit or notify anyone."
        )
    return f"{body}\nReply {CONFIRM} to save exactly this, or {CANCEL} to discard it."


def proposal_payload(proposal: Proposal) -> dict[str, str]:
    """The `proposal` field of the `/chat` response (docs/ui-api.md)."""
    if isinstance(proposal, CaseProposal):
        return {"kind": "case", "title": proposal.title, "report": proposal.report}
    return {
        "kind": "follow_up",
        "case_reference": proposal.case_reference,
        "note": proposal.note,
    }


def decide(message: str) -> Decision:
    """`confirm` or `cancel` when the whole message is exactly that word, otherwise `other`."""
    text = message.strip()
    if text == CONFIRM:
        return "confirm"
    if text == CANCEL:
        return "cancel"
    return "other"


@dataclass
class _Entry:
    proposal: Proposal
    stored_at: float


class ProposalStore:
    """At most one pending proposal per chat, held in memory.

    Args:
        max_age_s: A proposal older than this is gone: it cannot be confirmed.
        max_chats: Bound on memory, since `/chat` is open to anyone (the contract
            requires it); the oldest proposals are dropped first.
        clock: Monotonic clock in seconds; tests pass a fake one.
    """

    def __init__(
        self,
        max_age_s: float = 30 * 60,
        max_chats: int = 10_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_age_s = max_age_s
        self._max_chats = max_chats
        self._clock = clock
        self._entries: OrderedDict[str, _Entry] = OrderedDict()
        self._lock = threading.Lock()

    def put(self, chat_id: str, proposal: Proposal) -> None:
        """Store `proposal` for the chat, replacing any pending one."""
        with self._lock:
            self._entries.pop(chat_id, None)
            self._entries[chat_id] = _Entry(proposal, self._clock())
            while len(self._entries) > self._max_chats:
                self._entries.popitem(last=False)

    def peek(self, chat_id: str) -> Proposal | None:
        """The pending proposal, without removing it."""
        with self._lock:
            entry = self._fresh(chat_id)
            return entry.proposal if entry else None

    def take(self, chat_id: str) -> Proposal | None:
        """Remove and return the pending proposal. Atomic: two `confirm`s get it once."""
        with self._lock:
            entry = self._fresh(chat_id)
            if entry is None:
                return None
            del self._entries[chat_id]
            return entry.proposal

    def restore(self, chat_id: str, proposal: Proposal) -> None:
        """Put back a proposal that was taken but certainly not written, unless a newer one exists."""
        with self._lock:
            if chat_id not in self._entries:
                self._entries[chat_id] = _Entry(proposal, self._clock())

    def clear(self, chat_id: str) -> None:
        """Forget the chat's proposal (new chat, sign-out)."""
        with self._lock:
            self._entries.pop(chat_id, None)

    def _fresh(self, chat_id: str) -> _Entry | None:
        entry = self._entries.get(chat_id)
        if entry is not None and self._clock() - entry.stored_at > self._max_age_s:
            del self._entries[chat_id]
            return None
        return entry
