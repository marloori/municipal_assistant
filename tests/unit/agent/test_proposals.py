"""Write proposals (D-026): validation, the exact text shown, the confirm word, the store."""

import pytest
from municipal_assistant.agent.proposals import (
    CaseProposal,
    FollowUpProposal,
    ProposalInvalid,
    ProposalStore,
    case_proposal,
    decide,
    follow_up_proposal,
    proposal_payload,
    proposal_text,
)

# ---------------------------------------------------------------- validation


def test_a_case_proposal_is_trimmed():
    proposal = case_proposal("  Broken gate hinge ", "\nThe hinge at 4 Mill Lane is broken.\n")
    assert proposal == CaseProposal("Broken gate hinge", "The hinge at 4 Mill Lane is broken.")


@pytest.mark.parametrize(
    ("title", "report"),
    [
        ("", "report"),
        ("   ", "report"),
        ("t" * 121, "report"),
        ("title", ""),
        ("title", "r" * 2001),
        ("two\nlines", "report"),  # a title is one line
        ("title", "bell\x07"),  # control characters are refused
    ],
)
def test_invalid_case_proposals_are_refused(title, report):
    with pytest.raises(ProposalInvalid):
        case_proposal(title, report)


def test_the_limits_themselves_are_accepted():
    assert case_proposal("t" * 120, "r" * 2000).title == "t" * 120
    assert follow_up_proposal("LAT-4000", "n" * 1000).note == "n" * 1000
    assert "\n" in case_proposal("title", "line one\nline two").report  # reports may have lines


@pytest.mark.parametrize(
    ("reference", "note"),
    [("", "note"), ("x" * 65, "note"), ("LAT-4000", ""), ("LAT-4000", "n" * 1001)],
)
def test_invalid_note_proposals_are_refused(reference, note):
    with pytest.raises(ProposalInvalid):
        follow_up_proposal(reference, note)


# ---------------------------------------------------------------- what staff see


def test_the_text_shows_the_exact_record_and_how_to_answer():
    note = follow_up_proposal("LAT-4000", "Please give a target date for the repair.")
    text = proposal_text(note)
    assert "LAT-4000" in text and "Please give a target date for the repair." in text
    assert "confirm" in text and "cancel" in text
    assert "does not change the case, book a visit or notify anyone" in text
    case = case_proposal("Stairwell light out", "The light at 12 Harbour Row is out.")
    assert "Title: Stairwell light out" in proposal_text(case)
    assert "Report: The light at 12 Harbour Row is out." in proposal_text(case)


def test_the_payload_follows_the_ui_contract():
    assert proposal_payload(follow_up_proposal("LAT-4000", "A note.")) == {
        "kind": "follow_up",
        "case_reference": "LAT-4000",
        "note": "A note.",
    }
    assert proposal_payload(case_proposal("Title", "Report.")) == {
        "kind": "case",
        "title": "Title",
        "report": "Report.",
    }


# ---------------------------------------------------------------- the words


@pytest.mark.parametrize(
    ("message", "decision"),
    [
        ("confirm", "confirm"),
        ("  confirm\n", "confirm"),  # whitespace a text box adds
        ("cancel", "cancel"),
        ("Confirm", "other"),  # exactly the word, nothing else
        ("confirm.", "other"),
        ("yes, confirm", "other"),
        ("confirm it please", "other"),
        ("CANCEL", "other"),
        ("", "other"),
    ],
)
def test_only_the_exact_words_confirm_or_cancel(message, decision):
    assert decide(message) == decision


# ---------------------------------------------------------------- the store


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


NOTE = FollowUpProposal("LAT-4000", "A note.")
CASE = CaseProposal("Title", "Report.")


def test_take_returns_the_proposal_once():
    store = ProposalStore()
    store.put("chat-1", NOTE)
    assert store.peek("chat-1") == NOTE
    assert store.take("chat-1") == NOTE
    assert store.take("chat-1") is None


def test_a_new_proposal_replaces_the_pending_one():
    store = ProposalStore()
    store.put("chat-1", NOTE)
    store.put("chat-1", CASE)
    assert store.take("chat-1") == CASE


def test_chats_are_independent():
    store = ProposalStore()
    store.put("chat-1", NOTE)
    assert store.take("chat-2") is None
    assert store.take("chat-1") == NOTE


def test_an_old_proposal_can_no_longer_be_confirmed():
    clock = Clock()
    store = ProposalStore(max_age_s=60, clock=clock)
    store.put("chat-1", NOTE)
    clock.now = 61
    assert store.peek("chat-1") is None
    assert store.take("chat-1") is None


def test_restore_never_overwrites_a_newer_proposal():
    store = ProposalStore()
    store.restore("chat-1", NOTE)
    assert store.peek("chat-1") == NOTE
    store.put("chat-1", CASE)
    store.restore("chat-1", NOTE)
    assert store.take("chat-1") == CASE


def test_memory_is_bounded_and_the_oldest_go_first():
    store = ProposalStore(max_chats=2)
    for chat in ("a", "b", "c"):
        store.put(chat, NOTE)
    assert store.peek("a") is None
    assert store.peek("b") == NOTE and store.peek("c") == NOTE


def test_clear_forgets_the_chat():
    store = ProposalStore()
    store.put("chat-1", NOTE)
    store.clear("chat-1")
    assert store.take("chat-1") is None
