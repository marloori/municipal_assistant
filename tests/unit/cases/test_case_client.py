"""Backend client of the case service (D-025): error kinds, retries, writes, the contract."""

import json
from collections.abc import Callable

import httpx
import pytest
from dummy_cases.app import create_app as create_dummy
from dummy_cases.config import Settings as DummySettings
from fastapi.testclient import TestClient
from municipal_assistant.cases.client import (
    CaseClient,
    CaseNotFound,
    CaseRejected,
    CaseResponseInvalid,
    CaseServiceError,
    CaseTokenRefused,
    CaseUnavailable,
    WriteOutcomeUnknown,
)
from pydantic import SecretStr

TOKEN = "backend-token-0123456789abcdef"  # made up for the tests
CASE = {
    "case_reference": "LAT-4000",
    "title": "Kitchen tap leaking",
    "status": "repair_pending",
    "report": "The kitchen tap leaks.",
    "observations": ["Inspection visit: washer worn."],
    "appointment_date": None,
    "follow_ups": [],
}
FOLLOW_UP = {
    "follow_up_id": "5f0c6f3e-8f5e-4c1b-9a3e-2b7f1d9c4e21",
    "case_reference": "LAT-4000",
    "note": "Resident away 10-14 Dec.",
    "created_at": "2026-11-29T18:00:00Z",
}

Handler = Callable[[httpx.Request], httpx.Response]


class Recorder:
    """A transport handler that answers from a script and keeps every request."""

    def __init__(self, *answers: httpx.Response | Exception) -> None:
        self.answers = list(answers)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


def client_for(handler: Handler, token: str = TOKEN) -> CaseClient:
    return CaseClient(
        "http://cases.test", token, transport=httpx.MockTransport(handler), sleep=lambda _s: None
    )


def ok(body: object, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=body)


# ---------------------------------------------------------------- the token


def test_the_token_is_sent_only_as_a_bearer_header():
    recorder = Recorder(ok([]))
    client_for(recorder).list_cases()
    request = recorder.requests[0]
    assert request.headers["authorization"] == f"Bearer {TOKEN}"
    assert TOKEN not in str(request.url)
    others = [value for name, value in request.headers.items() if name != "authorization"]
    assert all(TOKEN not in value for value in others)


def test_an_empty_token_is_refused_at_start():
    with pytest.raises(ValueError):
        CaseClient("http://cases.test", "")


def test_redirects_are_not_followed():
    """A redirect could carry the token to another host."""
    recorder = Recorder(httpx.Response(307, headers={"location": "http://elsewhere.test/cases"}))
    with pytest.raises(CaseResponseInvalid):
        client_for(recorder).list_cases()
    assert len(recorder.requests) == 1


# ---------------------------------------------------------------- status codes


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, CaseTokenRefused),
        (403, CaseTokenRefused),
        (404, CaseNotFound),
        (422, CaseRejected),
        (503, CaseUnavailable),
        (500, CaseUnavailable),
        (418, CaseResponseInvalid),
    ],
)
def test_read_statuses_map_to_error_kinds(status, error):
    with pytest.raises(error) as raised:
        client_for(Recorder(httpx.Response(status))).get_case("LAT-4000")
    assert TOKEN not in str(raised.value)


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, CaseTokenRefused),
        (404, CaseNotFound),
        (422, CaseRejected),
        (503, CaseUnavailable),  # the service says it is down: nothing was stored
        (500, WriteOutcomeUnknown),  # anything else from the server: it may have been stored
        (502, WriteOutcomeUnknown),
    ],
)
def test_write_statuses_map_to_error_kinds(status, error):
    with pytest.raises(error):
        client_for(Recorder(httpx.Response(status))).add_follow_up("LAT-4000", "A note.")


def test_every_error_has_a_stable_kind():
    kinds = {
        cls.kind
        for cls in (CaseUnavailable, CaseNotFound, CaseRejected, CaseTokenRefused)
        + (CaseResponseInvalid, WriteOutcomeUnknown)
    }
    assert kinds == {
        "unavailable",
        "not_found",
        "rejected",
        "token_refused",
        "unexpected",
        "write_outcome_unknown",
    }
    assert all(issubclass(cls, CaseServiceError) for cls in (CaseUnavailable, WriteOutcomeUnknown))


# ---------------------------------------------------------------- retries


def test_a_read_is_retried_once_then_reports_unavailable():
    recorder = Recorder(httpx.Response(503))
    with pytest.raises(CaseUnavailable):
        client_for(recorder).list_cases()
    assert len(recorder.requests) == 2


def test_a_read_that_recovers_on_the_retry_succeeds():
    recorder = Recorder(httpx.ReadTimeout("slow"), ok([CASE | {}]))
    cases = client_for(recorder).list_cases()
    assert [c.case_reference for c in cases] == ["LAT-4000"]
    assert len(recorder.requests) == 2


@pytest.mark.parametrize("status", [404, 422, 401])
def test_answers_that_are_not_outages_are_not_retried(status):
    recorder = Recorder(httpx.Response(status))
    with pytest.raises(CaseServiceError):
        client_for(recorder).get_case("LAT-4000")
    assert len(recorder.requests) == 1


@pytest.mark.parametrize(
    "failure",
    [httpx.Response(503), httpx.ReadTimeout("no answer"), httpx.ConnectError("refused")],
)
def test_a_write_is_never_retried(failure):
    recorder = Recorder(failure)
    with pytest.raises(CaseServiceError):
        client_for(recorder).create_case("Broken gate", "The garden gate hinge is broken.")
    assert len(recorder.requests) == 1


# ---------------------------------------------------------------- writes: unavailable or unknown


@pytest.mark.parametrize(
    "failure", [httpx.ConnectError("refused"), httpx.ConnectTimeout("no route")]
)
def test_a_write_that_never_left_is_unavailable(failure):
    with pytest.raises(CaseUnavailable) as raised:
        client_for(Recorder(failure)).add_follow_up("LAT-4000", "A note.")
    assert type(raised.value) is CaseUnavailable  # not "outcome unknown": nothing was sent


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ReadTimeout("no answer"),
        httpx.WriteTimeout("body half sent"),
        httpx.RemoteProtocolError("connection dropped"),
    ],
)
def test_a_write_whose_answer_was_lost_has_an_unknown_outcome(failure):
    with pytest.raises(WriteOutcomeUnknown):
        client_for(Recorder(failure)).add_follow_up("LAT-4000", "A note.")


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(201, content=b"not json"),
        ok({"follow_up_id": "not-a-uuid", "note": "x"}, status=201),
    ],
)
def test_a_201_without_a_usable_record_has_an_unknown_outcome(answer):
    with pytest.raises(WriteOutcomeUnknown):
        client_for(Recorder(answer)).add_follow_up("LAT-4000", "A note.")


def test_written_values_are_trimmed_and_checked_before_sending():
    recorder = Recorder(ok(FOLLOW_UP, status=201))
    client = client_for(recorder)
    client.add_follow_up("LAT-4000", "  Resident away 10-14 Dec.  ")
    assert json.loads(recorder.requests[0].content) == {"note": "Resident away 10-14 Dec."}
    for title, report in (("   ", "report"), ("t" * 121, "report"), ("title", "r" * 2001)):
        with pytest.raises(ValueError):
            client.create_case(title, report)
    with pytest.raises(ValueError):
        client.add_follow_up("LAT-4000", "n" * 1001)
    assert len(recorder.requests) == 1  # the invalid ones were never sent


# ---------------------------------------------------------------- answers and references


def test_a_case_that_breaks_the_contract_is_unexpected():
    with pytest.raises(CaseResponseInvalid):
        client_for(Recorder(ok(CASE | {"status": "closed"}))).get_case("LAT-4000")


def test_unknown_fields_of_the_hosted_service_are_ignored():
    case = client_for(Recorder(ok(CASE | {"priority": "high"}))).get_case("LAT-4000")
    assert case.status == "repair_pending"


def test_observations_may_be_text_or_json_values():
    body = CASE | {"observations": ["Inspection visit.", {"date": "2026-11-12", "kind": "visit"}]}
    case = client_for(Recorder(ok(body))).get_case("LAT-4000")
    assert len(case.observations) == 2


def test_references_are_percent_encoded_and_cannot_change_the_path():
    recorder = Recorder(ok(CASE))
    client_for(recorder).get_case("../cases?x=1")
    assert recorder.requests[0].url.raw_path == b"/cases/..%2Fcases%3Fx%3D1"


@pytest.mark.parametrize("reference", ["", "   ", "x" * 65, "LAT\n4000"])
def test_invalid_references_are_not_sent(reference):
    recorder = Recorder(ok(CASE))
    with pytest.raises(CaseNotFound):
        client_for(recorder).get_case(reference)
    assert recorder.requests == []


# ---------------------------------------------------------------- against the real dummy service


@pytest.fixture
def dummy() -> TestClient:
    settings = DummySettings(case_service_token=SecretStr(TOKEN), dummy_cases_reference_start=4000)
    return TestClient(create_dummy(settings, sleep=lambda _s: None))


def through(dummy: TestClient) -> Handler:
    """Forward the client's requests to the dummy app, as if over the network."""

    def handler(request: httpx.Request) -> httpx.Response:
        answer = dummy.request(
            request.method,
            request.url.raw_path.decode(),
            headers={
                k: v for k, v in request.headers.items() if k in ("authorization", "content-type")
            },
            content=request.content,
        )
        return httpx.Response(
            answer.status_code,
            headers={"content-type": answer.headers.get("content-type", "application/json")},
            content=answer.content,
        )

    return handler


def test_against_the_dummy_reads_and_writes_follow_the_contract(dummy):
    client = client_for(through(dummy))
    summaries = client.list_cases()
    assert summaries and {s.status for s in summaries} <= {
        "reported",
        "repair_pending",
        "completed",
    }
    for summary in summaries:
        assert client.get_case(summary.case_reference).case_reference == summary.case_reference

    created = client.create_case(
        "Broken gate hinge", "The garden gate hinge at 4 Mill Lane is broken."
    )
    assert created.status == "reported"
    assert (created.observations, created.follow_ups, created.appointment_date) == ([], [], None)
    assert created.case_reference in {s.case_reference for s in client.list_cases()}

    note = client.add_follow_up(created.case_reference, "Resident away 10-14 Dec.")
    stored = client.get_case(created.case_reference).follow_ups
    assert [f.follow_up_id for f in stored] == [note.follow_up_id]


def test_against_the_dummy_an_outage_is_unavailable_and_writes_nothing(dummy):
    client = client_for(through(dummy))
    before = [s.case_reference for s in client.list_cases()]
    auth = {"Authorization": f"Bearer {TOKEN}"}
    assert dummy.post("/_test/outage", json={"mode": "unavailable"}, headers=auth).status_code < 300
    with pytest.raises(CaseUnavailable):
        client.list_cases()
    with pytest.raises(CaseUnavailable):
        client.create_case("Broken gate hinge", "The hinge is broken.")
    assert dummy.post("/_test/outage", json={"mode": "none"}, headers=auth).status_code < 300
    assert [s.case_reference for s in client.list_cases()] == before


def test_against_the_dummy_a_wrong_token_is_refused(dummy):
    with pytest.raises(CaseTokenRefused):
        client_for(through(dummy), token="wrong-token-0123456789").list_cases()


def test_against_the_dummy_an_unknown_reference_is_not_found(dummy):
    with pytest.raises(CaseNotFound):
        client_for(through(dummy)).get_case("LAT-0001")
