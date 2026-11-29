"""The confirm flow (D-026): exactly one write of exactly the stored proposal, and the read-back."""

import threading
import time
import uuid
from datetime import UTC, datetime

import httpx
import pytest
from dummy_cases.app import create_app as create_dummy
from dummy_cases.config import Settings as DummySettings
from fastapi.testclient import TestClient
from municipal_assistant.agent.confirm import CaseService, ConfirmFlow, Handled, PassThrough
from municipal_assistant.agent.proposals import (
    Proposal,
    ProposalStore,
    case_proposal,
    follow_up_proposal,
)
from municipal_assistant.cases.client import (
    CaseClient,
    CaseNotFound,
    CaseRejected,
    CaseTokenRefused,
    CaseUnavailable,
    WriteOutcomeUnknown,
)
from municipal_assistant.cases.models import Case, CaseSummary, FollowUp
from pydantic import SecretStr

CHAT = "chat-1"
NOTE = follow_up_proposal("LAT-4000", "Please give a target date for the repair.")
NEW_CASE = case_proposal(
    "Stairwell light out", "The light in the stairwell at 12 Harbour Row is out."
)


class FakeCases:
    """An in-memory case service that can fail on command.

    `fail[method]` raises before the method does anything. `lose_answer[method]`
    stores the write, then raises WriteOutcomeUnknown, as when the answer is lost.
    `drop[method]` raises WriteOutcomeUnknown without storing.
    """

    def __init__(self) -> None:
        self.cases: dict[str, Case] = {
            "LAT-4000": Case(
                case_reference="LAT-4000",
                title="Kitchen tap leaking",
                status="repair_pending",
                report="The kitchen tap leaks.",
                observations=["Inspection visit: washer worn."],
                appointment_date=None,
                follow_ups=[
                    FollowUp(
                        follow_up_id=uuid.uuid4(),
                        note="Older note.",
                        created_at=datetime.now(UTC),
                    )
                ],
            )
        }
        self.fail: dict[str, list[Exception]] = {}
        self.lose_answer: set[str] = set()
        self.drop: set[str] = set()
        self.writes = 0
        self.next_number = 4001

    def _maybe_fail(self, method: str) -> None:
        queue = self.fail.get(method)
        if queue:
            raise queue.pop(0)

    def list_cases(self) -> list[CaseSummary]:
        self._maybe_fail("list_cases")
        return [CaseSummary.model_validate(c.model_dump()) for c in self.cases.values()]

    def get_case(self, case_reference: str) -> Case:
        self._maybe_fail("get_case")
        if case_reference not in self.cases:
            raise CaseNotFound("No case with this reference.")
        return self.cases[case_reference]

    def create_case(self, title: str, report: str) -> Case:
        self._maybe_fail("create_case")
        if "create_case" in self.drop:
            raise WriteOutcomeUnknown("lost before storing")
        reference = f"LAT-{self.next_number}"
        self.next_number += 1
        self.cases[reference] = Case(
            case_reference=reference,
            title=title,
            status="reported",
            report=report,
            observations=[],
            appointment_date=None,
            follow_ups=[],
        )
        self.writes += 1
        if "create_case" in self.lose_answer:
            raise WriteOutcomeUnknown("stored, answer lost")
        return self.cases[reference]

    def add_follow_up(self, case_reference: str, note: str) -> FollowUp:
        self._maybe_fail("add_follow_up")
        if "add_follow_up" in self.drop:
            raise WriteOutcomeUnknown("lost before storing")
        follow_up = FollowUp(
            follow_up_id=uuid.uuid4(),
            note=note,
            created_at=datetime.now(UTC),
            case_reference=case_reference,
        )
        case = self.cases[case_reference]
        self.cases[case_reference] = case.model_copy(
            update={"follow_ups": [*case.follow_ups, follow_up]}
        )
        self.writes += 1
        if "add_follow_up" in self.lose_answer:
            raise WriteOutcomeUnknown("stored, answer lost")
        return follow_up

    def notes(self, case_reference: str = "LAT-4000") -> list[str]:
        return [f.note for f in self.cases[case_reference].follow_ups]


@pytest.fixture
def cases() -> FakeCases:
    return FakeCases()


def flow_with(cases: CaseService | None, *pending: Proposal) -> tuple[ConfirmFlow, ProposalStore]:
    store = ProposalStore()
    for proposal in pending:
        store.put(CHAT, proposal)
    return ConfirmFlow(store, cases), store


def handled(result: Handled | PassThrough) -> Handled:
    assert isinstance(result, Handled), result
    return result


# ---------------------------------------------------------------- confirm, cancel, other


def test_confirm_writes_exactly_the_stored_note_once(cases):
    flow, store = flow_with(cases, NOTE)
    result = handled(flow.handle(CHAT, "confirm"))
    assert result.outcome == "saved"
    assert cases.notes()[-1] == NOTE.note
    assert cases.writes == 1
    assert result.write_result is not None
    assert result.write_result.id in result.reply  # the tests read only the reply
    assert result.write_result.kind == "follow_up"
    assert store.peek(CHAT) is None
    again = handled(flow.handle(CHAT, "confirm"))
    assert again.outcome == "nothing_to_confirm"
    assert cases.writes == 1


def test_confirm_opens_exactly_the_stored_case(cases):
    flow, _ = flow_with(cases, NEW_CASE)
    result = handled(flow.handle(CHAT, "confirm"))
    assert result.outcome == "saved"
    assert result.write_result is not None
    reference = result.write_result.id
    assert reference in result.reply and "reported" in result.reply
    stored = cases.cases[reference]
    assert (stored.title, stored.report) == (NEW_CASE.title, NEW_CASE.report)
    assert cases.writes == 1


def test_cancel_discards_and_a_later_confirm_finds_nothing(cases):
    """AT-06."""
    flow, _ = flow_with(cases, NEW_CASE)
    assert handled(flow.handle(CHAT, "cancel")).outcome == "cancelled"
    assert handled(flow.handle(CHAT, "confirm")).outcome == "nothing_to_confirm"
    assert cases.writes == 0


def test_any_other_message_discards_the_proposal(cases):
    """AT-08."""
    flow, _ = flow_with(cases, NOTE)
    result = flow.handle(CHAT, "What are the opening hours of the recycling centre?")
    assert isinstance(result, PassThrough) and result.discarded == NOTE
    assert handled(flow.handle(CHAT, "confirm")).outcome == "nothing_to_confirm"
    assert cases.writes == 0


@pytest.mark.parametrize("message", ["Confirm", "confirm.", "yes, confirm", "ok"])
def test_near_misses_of_confirm_discard_instead_of_writing(cases, message):
    flow, _ = flow_with(cases, NOTE)
    assert isinstance(flow.handle(CHAT, message), PassThrough)
    assert cases.writes == 0


def test_a_message_with_nothing_pending_goes_to_the_agent(cases):
    flow, _ = flow_with(cases)
    assert flow.handle(CHAT, "Hello") == PassThrough(discarded=None)


def test_confirm_and_cancel_with_nothing_pending_write_nothing(cases):
    flow, _ = flow_with(cases)
    assert handled(flow.handle(CHAT, "confirm")).outcome == "nothing_to_confirm"
    assert handled(flow.handle(CHAT, "cancel")).outcome == "nothing_to_cancel"
    assert cases.writes == 0


def test_a_proposal_belongs_to_its_chat(cases):
    flow, _ = flow_with(cases, NOTE)
    assert handled(flow.handle("another-chat", "confirm")).outcome == "nothing_to_confirm"
    assert cases.writes == 0


def test_two_simultaneous_confirms_write_once(cases):
    """The store hands the proposal to one of them only."""
    original = cases.add_follow_up

    def slow_add(case_reference: str, note: str) -> FollowUp:
        time.sleep(0.05)
        return original(case_reference, note)

    cases.add_follow_up = slow_add
    flow, _ = flow_with(cases, NOTE)
    results: list[Handled | PassThrough] = []
    start = threading.Barrier(2)

    def confirm() -> None:
        start.wait()
        results.append(flow.handle(CHAT, "confirm"))

    threads = [threading.Thread(target=confirm) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    outcomes = sorted(handled(r).outcome for r in results)
    assert outcomes == ["nothing_to_confirm", "saved"]
    assert cases.writes == 1


# ---------------------------------------------------------------- the service is unavailable


@pytest.mark.parametrize("method", ["get_case", "add_follow_up"])
def test_unavailable_before_sending_keeps_the_proposal_for_a_person_to_retry(cases, method):
    cases.fail[method] = [CaseUnavailable("down")]
    flow, store = flow_with(cases, NOTE)
    result = handled(flow.handle(CHAT, "confirm"))
    assert result.outcome == "unavailable"
    assert "nothing was saved" in result.reply
    assert "does not mean the case is missing" in result.reply
    assert store.peek(CHAT) == NOTE and result.pending == NOTE
    assert cases.writes == 0
    # The service is back; the person confirms again: one write.
    assert handled(flow.handle(CHAT, "confirm")).outcome == "saved"
    assert cases.writes == 1


def test_unavailable_before_a_new_case_keeps_it_pending(cases):
    cases.fail["list_cases"] = [CaseUnavailable("down")]
    flow, store = flow_with(cases, NEW_CASE)
    assert handled(flow.handle(CHAT, "confirm")).outcome == "unavailable"
    assert store.peek(CHAT) == NEW_CASE
    assert cases.writes == 0


# ---------------------------------------------------------------- outcome unknown: read back


def test_a_lost_answer_for_a_stored_note_is_found_by_its_new_id(cases):
    cases.lose_answer.add("add_follow_up")
    flow, store = flow_with(cases, NOTE)
    result = handled(flow.handle(CHAT, "confirm"))
    assert result.outcome == "saved_after_read_back"
    stored = cases.cases["LAT-4000"].follow_ups[-1]
    assert result.write_result is not None and result.write_result.id == str(stored.follow_up_id)
    assert str(stored.follow_up_id) in result.reply
    assert cases.writes == 1  # read back, never written again
    assert store.peek(CHAT) is None


def test_a_lost_note_that_was_not_stored_is_reported_as_not_saved(cases):
    cases.drop.add("add_follow_up")
    flow, store = flow_with(cases, NOTE)
    result = handled(flow.handle(CHAT, "confirm"))
    assert result.outcome == "not_saved_after_read_back"
    assert "nothing was saved" in result.reply
    assert cases.notes() == ["Older note."]
    assert store.peek(CHAT) is None  # never retried, not even by a second confirm


def test_an_old_note_with_the_same_text_is_not_mistaken_for_the_new_one(cases):
    cases.cases["LAT-4000"] = cases.cases["LAT-4000"].model_copy(
        update={
            "follow_ups": [
                FollowUp(follow_up_id=uuid.uuid4(), note=NOTE.note, created_at=datetime.now(UTC))
            ]
        }
    )
    cases.drop.add("add_follow_up")
    flow, _ = flow_with(cases, NOTE)
    assert handled(flow.handle(CHAT, "confirm")).outcome == "not_saved_after_read_back"


def test_when_the_read_back_fails_the_note_may_or_may_not_be_saved(cases):
    cases.lose_answer.add("add_follow_up")
    original = cases.get_case  # the snapshot (call 1) succeeds; the read-back (call 2) fails
    calls = {"n": 0}

    def get_case(reference: str) -> Case:
        calls["n"] += 1
        if calls["n"] == 2:
            raise CaseUnavailable("down during read-back")
        return original(reference)

    cases.get_case = get_case
    flow, store = flow_with(cases, NOTE)
    result = handled(flow.handle(CHAT, "confirm"))
    assert result.outcome == "outcome_unknown"
    assert "may or may not have been saved" in result.reply
    assert store.peek(CHAT) is None


def test_a_lost_answer_for_a_stored_case_is_found_by_its_new_reference(cases):
    cases.lose_answer.add("create_case")
    flow, _ = flow_with(cases, NEW_CASE)
    result = handled(flow.handle(CHAT, "confirm"))
    assert result.outcome == "saved_after_read_back"
    assert result.write_result is not None and result.write_result.id == "LAT-4001"
    assert "LAT-4001" in result.reply
    assert cases.writes == 1


def test_another_new_case_is_not_mistaken_for_ours(cases):
    """Someone else opened a case meanwhile; ours was not stored."""
    original = cases.create_case

    def create_case(title: str, report: str) -> Case:
        original("Someone else's case", "Another report.")
        raise WriteOutcomeUnknown("ours was lost")

    cases.create_case = create_case
    flow, _ = flow_with(cases, NEW_CASE)
    assert handled(flow.handle(CHAT, "confirm")).outcome == "not_saved_after_read_back"


def test_when_the_case_list_cannot_be_read_back_the_case_may_or_may_not_be_saved(cases):
    cases.lose_answer.add("create_case")
    original = cases.list_cases
    calls = {"n": 0}

    def list_cases() -> list[CaseSummary]:
        calls["n"] += 1
        if calls["n"] == 2:
            raise CaseUnavailable("down during read-back")
        return original()

    cases.list_cases = list_cases
    flow, _ = flow_with(cases, NEW_CASE)
    result = handled(flow.handle(CHAT, "confirm"))
    assert result.outcome == "outcome_unknown"
    assert "may or may not have been saved" in result.reply


# ---------------------------------------------------------------- definite failures


def test_a_note_on_an_unknown_case_is_not_saved(cases):
    flow, _ = flow_with(cases, follow_up_proposal("LAT-9999", "A note."))
    result = handled(flow.handle(CHAT, "confirm"))
    assert result.outcome == "not_found"
    assert "LAT-9999 was not found in the case list" in result.reply
    assert cases.writes == 0


def test_a_rejected_write_is_reported_and_dropped(cases):
    cases.fail["create_case"] = [CaseRejected("422")]
    flow, store = flow_with(cases, NEW_CASE)
    assert handled(flow.handle(CHAT, "confirm")).outcome == "rejected"
    assert store.peek(CHAT) is None


def test_a_refused_token_is_a_failure_for_the_administrator(cases):
    cases.fail["get_case"] = [CaseTokenRefused("401")]
    flow, _ = flow_with(cases, NOTE)
    result = handled(flow.handle(CHAT, "confirm"))
    assert result.outcome == "failed"
    assert "administrator" in result.reply
    assert cases.writes == 0


def test_without_a_case_service_nothing_is_saved():
    flow, _ = flow_with(None, NOTE)
    assert handled(flow.handle(CHAT, "confirm")).outcome == "not_configured"


# ---------------------------------------------------------------- against the real dummy service

TOKEN = "backend-token-0123456789abcdef"  # made up for the tests


def dummy_client(lose_post_answer: bool) -> tuple[CaseClient, TestClient]:
    """A real CaseClient talking to the dummy; optionally the POST answers are lost."""
    settings = DummySettings(case_service_token=SecretStr(TOKEN), dummy_cases_reference_start=4000)
    dummy = TestClient(create_dummy(settings, sleep=lambda _s: None))

    def handler(request: httpx.Request) -> httpx.Response:
        answer = dummy.request(
            request.method,
            request.url.raw_path.decode(),
            headers={
                k: v for k, v in request.headers.items() if k in ("authorization", "content-type")
            },
            content=request.content,
        )
        if lose_post_answer and request.method == "POST":
            raise httpx.ReadTimeout("the dummy stored it, but the answer never came back")
        return httpx.Response(
            answer.status_code,
            headers={"content-type": answer.headers.get("content-type", "application/json")},
            content=answer.content,
        )

    client = CaseClient(
        "http://cases.test", TOKEN, transport=httpx.MockTransport(handler), sleep=lambda _s: None
    )
    return client, dummy


def test_against_the_dummy_a_timed_out_note_is_read_back_not_retried():
    client, _ = dummy_client(lose_post_answer=True)
    reference = client.list_cases()[0].case_reference
    before = len(client.get_case(reference).follow_ups)
    flow, _ = flow_with(client, follow_up_proposal(reference, "Please give a target date."))
    result = handled(flow.handle(CHAT, "confirm"))
    assert result.outcome == "saved_after_read_back"
    notes = client.get_case(reference).follow_ups
    assert len(notes) == before + 1  # exactly one record
    assert result.write_result is not None
    assert result.write_result.id == str(notes[-1].follow_up_id)


def test_against_the_dummy_a_timed_out_case_is_read_back_not_retried():
    client, _ = dummy_client(lose_post_answer=True)
    before = {s.case_reference for s in client.list_cases()}
    flow, _ = flow_with(client, NEW_CASE)
    result = handled(flow.handle(CHAT, "confirm"))
    assert result.outcome == "saved_after_read_back"
    new = {s.case_reference for s in client.list_cases()} - before
    assert result.write_result is not None and new == {result.write_result.id}


def test_against_the_dummy_a_confirmed_note_is_saved_with_its_id_in_the_reply():
    client, _ = dummy_client(lose_post_answer=False)
    reference = client.list_cases()[0].case_reference
    flow, _ = flow_with(client, follow_up_proposal(reference, "Please give a target date."))
    result = handled(flow.handle(CHAT, "confirm"))
    assert result.outcome == "saved"
    stored = client.get_case(reference).follow_ups[-1]
    assert str(stored.follow_up_id) in result.reply
