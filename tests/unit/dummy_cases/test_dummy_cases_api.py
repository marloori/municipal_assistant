"""Contract tests of the dummy case service.

Contract: Delivery Pack, page 2; docs/technical-documentation.md §2.2.
"""

from collections.abc import Callable
from datetime import datetime
from uuid import UUID

import pytest
from dummy_cases.app import create_app
from dummy_cases.config import Settings
from dummy_cases.models import STATUSES
from fastapi.testclient import TestClient
from pydantic import SecretStr

TOKEN = "test-token-0123456789abcdef"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
SUMMARY_KEYS = {"case_reference", "title", "status"}
CASE_KEYS = SUMMARY_KEYS | {"report", "observations", "appointment_date", "follow_ups"}
FOLLOW_UP_KEYS = {"follow_up_id", "case_reference", "note", "created_at"}


def make_client(
    *, test_controls: bool = True, sleep: Callable[[float], None] | None = None
) -> TestClient:
    settings = Settings(
        case_service_token=SecretStr(TOKEN),
        dummy_cases_reference_start=4000,
        dummy_cases_test_controls=test_controls,
    )
    return TestClient(create_app(settings, sleep=sleep or (lambda _seconds: None)))


@pytest.fixture
def client() -> TestClient:
    return make_client()


def references(client: TestClient) -> list[str]:
    response = client.get("/cases", headers=AUTH)
    assert response.status_code == 200
    return [item["case_reference"] for item in response.json()]


def all_details(client: TestClient) -> list[dict]:
    return [client.get(f"/cases/{ref}", headers=AUTH).json() for ref in references(client)]


def first_reference(client: TestClient) -> str:
    return references(client)[0]


# --- Authentication -------------------------------------------------------------------------

CASE_ENDPOINTS = [
    ("GET", "/cases", None),
    ("GET", "/cases/LAT-4000", None),
    ("POST", "/cases", {"title": "t", "report": "r"}),
    ("POST", "/cases/LAT-4000/follow-ups", {"note": "n"}),
    ("POST", "/_test/reset", None),
    ("POST", "/_test/outage", None),
]
BAD_HEADERS = {
    "missing": {},
    "wrong token": {"Authorization": "Bearer not-the-token-at-all"},
    "wrong scheme": {"Authorization": f"Basic {TOKEN}"},
    "empty bearer": {"Authorization": "Bearer "},
    "token without scheme": {"Authorization": TOKEN},
}


@pytest.mark.parametrize(("method", "path", "body"), CASE_ENDPOINTS)
@pytest.mark.parametrize("headers", BAD_HEADERS.values(), ids=BAD_HEADERS.keys())
def test_every_endpoint_but_health_requires_the_bearer_token(
    client: TestClient, method: str, path: str, body: dict | None, headers: dict
) -> None:
    before = all_details(client)

    response = client.request(method, path, json=body, headers=headers)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert all_details(client) == before  # nothing written, nothing reset


def test_health_needs_no_token(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


# --- Reading ------------------------------------------------------------------------------


def test_list_returns_summaries_only(client: TestClient) -> None:
    response = client.get("/cases", headers=AUTH)

    assert response.status_code == 200
    assert response.json()
    for item in response.json():
        assert set(item) == SUMMARY_KEYS


def test_get_returns_the_full_record(client: TestClient) -> None:
    for case in all_details(client):
        assert set(case) == CASE_KEYS
        assert isinstance(case["observations"], list)
        for follow_up in case["follow_ups"]:
            assert set(follow_up) == FOLLOW_UP_KEYS


def test_seed_covers_the_scenarios_the_delivery_pack_asks_for(client: TestClient) -> None:
    cases = all_details(client)

    assert {case["status"] for case in cases} == set(STATUSES)
    inspected_not_repaired = [
        case
        for case in cases
        if case["status"] != "completed"
        and any("Inspection" in text for text in case["observations"])
    ]
    assert inspected_not_repaired
    assert any(case["follow_ups"] for case in cases)


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/cases/LAT-0001", None),
        ("POST", "/cases/LAT-0001/follow-ups", {"note": "Hello"}),
        ("GET", "/cases/lat-4000", None),  # references are exact, not case-insensitive
    ],
)
def test_unknown_reference_is_404(
    client: TestClient, method: str, path: str, body: dict | None
) -> None:
    response = client.request(method, path, json=body, headers=AUTH)

    assert response.status_code == 404


# --- Creating a case ------------------------------------------------------------------------


def test_create_assigns_a_new_reference_and_the_contract_defaults(client: TestClient) -> None:
    before = references(client)

    response = client.post(
        "/cases",
        json={"title": "Damaged gate hinge", "report": "The gate does not close."},
        headers=AUTH,
    )

    assert response.status_code == 201
    case = response.json()
    assert set(case) == CASE_KEYS
    assert case["case_reference"] not in before
    assert case["status"] == "reported"
    assert case["observations"] == []
    assert case["follow_ups"] == []
    assert case["appointment_date"] is None
    assert references(client) == [*before, case["case_reference"]]
    assert client.get(f"/cases/{case['case_reference']}", headers=AUTH).json() == case


def test_create_stores_the_trimmed_text(client: TestClient) -> None:
    response = client.post(
        "/cases",
        json={"title": "  Gate  ", "report": "\n The gate does not close. \t"},
        headers=AUTH,
    )

    assert response.status_code == 201
    assert response.json()["title"] == "Gate"
    assert response.json()["report"] == "The gate does not close."


@pytest.mark.parametrize(
    "body",
    [
        {"title": "a" * 120, "report": "r"},
        {"title": " " + "a" * 120 + " ", "report": "r"},  # length is measured after trimming
        {"title": "t", "report": "a" * 2000},
    ],
    ids=["title 120", "title 120 plus spaces", "report 2000"],
)
def test_create_accepts_the_maximum_lengths(client: TestClient, body: dict) -> None:
    assert client.post("/cases", json=body, headers=AUTH).status_code == 201


INVALID_CASE_BODIES = {
    "empty title": {"title": "", "report": "r"},
    "blank title": {"title": "   ", "report": "r"},
    "title 121": {"title": "a" * 121, "report": "r"},
    "blank report": {"title": "t", "report": " \n "},
    "report 2001": {"title": "t", "report": "a" * 2001},
    "missing report": {"title": "t"},
    "missing title": {"report": "r"},
    "extra field": {"title": "t", "report": "r", "status": "completed"},
    "number title": {"title": 5, "report": "r"},
    "null report": {"title": "t", "report": None},
    "not an object": ["t", "r"],
}


@pytest.mark.parametrize("body", INVALID_CASE_BODIES.values(), ids=INVALID_CASE_BODIES.keys())
def test_invalid_case_body_is_422_and_writes_nothing(client: TestClient, body: object) -> None:
    before = references(client)

    response = client.post("/cases", json=body, headers=AUTH)

    assert response.status_code == 422
    assert references(client) == before


def test_body_that_is_not_json_is_422(client: TestClient) -> None:
    before = references(client)

    response = client.post(
        "/cases",
        content=b"title=Gate&report=Broken",
        headers={**AUTH, "Content-Type": "application/x-www-form-urlencoded"},
    )

    assert response.status_code == 422
    assert references(client) == before


# --- Saving a note --------------------------------------------------------------------------


def test_follow_up_is_saved_and_changes_nothing_else(client: TestClient) -> None:
    reference = first_reference(client)
    before = client.get(f"/cases/{reference}", headers=AUTH).json()

    response = client.post(
        f"/cases/{reference}/follow-ups",
        json={"note": "  Ask the repairs team for a target date. "},
        headers=AUTH,
    )

    assert response.status_code == 201
    note = response.json()
    assert set(note) == FOLLOW_UP_KEYS
    assert UUID(note["follow_up_id"]).version == 4
    assert note["case_reference"] == reference
    assert note["note"] == "Ask the repairs team for a target date."
    assert datetime.fromisoformat(note["created_at"]).tzinfo is not None
    after = client.get(f"/cases/{reference}", headers=AUTH).json()
    assert after["follow_ups"] == [*before["follow_ups"], note]
    assert {k: v for k, v in after.items() if k != "follow_ups"} == {
        k: v for k, v in before.items() if k != "follow_ups"
    }


@pytest.mark.parametrize(
    ("note", "expected"),
    [("a" * 1000, 201), ("a" * 1001, 422), ("   ", 422), ("", 422)],
    ids=["1000", "1001", "blank", "empty"],
)
def test_note_length_is_checked_after_trimming(
    client: TestClient, note: str, expected: int
) -> None:
    reference = first_reference(client)

    response = client.post(f"/cases/{reference}/follow-ups", json={"note": note}, headers=AUTH)

    assert response.status_code == expected


# --- Simulated faults and reset ---------------------------------------------------------------


def test_outage_answers_503_on_every_case_endpoint_and_writes_nothing(client: TestClient) -> None:
    reference = first_reference(client)
    before = all_details(client)
    assert client.post("/_test/outage", headers=AUTH).json()["mode"] == "unavailable"

    for method, path, body in [
        ("GET", "/cases", None),
        ("GET", f"/cases/{reference}", None),
        ("GET", "/cases/LAT-0001", None),  # unavailable, not missing: 503 rather than 404
        ("POST", "/cases", {"title": "t", "report": "r"}),
        ("POST", f"/cases/{reference}/follow-ups", {"note": "n"}),
    ]:
        assert client.request(method, path, json=body, headers=AUTH).status_code == 503

    assert client.get("/health").status_code == 200
    assert client.get("/cases", headers={}).status_code == 401  # the token is checked first
    client.post("/_test/outage", json={"mode": "none"}, headers=AUTH)
    assert all_details(client) == before


def test_slow_mode_stores_the_write_before_the_late_reply() -> None:
    slept: list[float] = []
    client = make_client(sleep=slept.append)
    before = references(client)
    client.post("/_test/outage", json={"mode": "slow", "delay_s": 30}, headers=AUTH)

    response = client.post("/cases", json={"title": "t", "report": "r"}, headers=AUTH)

    assert response.status_code == 201
    assert slept == [30.0]
    client.post("/_test/outage", json={"mode": "none"}, headers=AUTH)
    # A client that timed out after 10 s would find the case when it reads the list back.
    assert references(client) == [*before, response.json()["case_reference"]]


@pytest.mark.parametrize(
    "body",
    [{"mode": "slow"}, {"mode": "slow", "delay_s": 0}, {"mode": "broken"}, {"delay_s": -1}],
    ids=["slow without delay", "slow with zero delay", "unknown mode", "negative delay"],
)
def test_invalid_fault_settings_are_422(client: TestClient, body: dict) -> None:
    assert client.post("/_test/outage", json=body, headers=AUTH).status_code == 422


def test_reset_restores_the_seed_and_ends_the_fault(client: TestClient) -> None:
    seed = all_details(client)
    client.post("/cases", json={"title": "t", "report": "r"}, headers=AUTH)
    client.post(f"/cases/{first_reference(client)}/follow-ups", json={"note": "n"}, headers=AUTH)
    client.post("/_test/outage", headers=AUTH)

    response = client.post("/_test/reset", headers=AUTH)

    assert response.status_code == 204
    after = all_details(client)  # would be 503 if the outage were still on
    assert len(after) == len(seed)
    # Seeded notes get fresh UUIDs on every reset; everything else is identical.
    for case in [*seed, *after]:
        for follow_up in case["follow_ups"]:
            follow_up.pop("follow_up_id")
    assert after == seed


def test_test_controls_can_be_switched_off() -> None:
    client = make_client(test_controls=False)

    assert client.post("/_test/reset", headers=AUTH).status_code == 404
    assert client.post("/_test/outage", headers=AUTH).status_code == 404
    assert client.get("/cases", headers=AUTH).status_code == 200
