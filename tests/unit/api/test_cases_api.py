"""`GET /api/cases/{ref}`, the case panel (D-025): roles, error mapping, audit, no token leak."""

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from municipal_assistant.api.app import create_app
from municipal_assistant.api.services import Services
from municipal_assistant.cases.client import CaseClient
from municipal_assistant.config import Settings
from municipal_assistant.db.memory import InMemoryAuditLog, InMemoryNoticeStore, InMemoryUserStore
from municipal_assistant.ingestion.index import ChunkIndex
from pydantic import SecretStr
from qdrant_client import QdrantClient

PASSWORD = "correct horse"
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


class FakeEmbedder:
    def check(self) -> None:
        pass

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[1.0, 0.0, 0.5] for _ in texts]

    def embed_query(self, text: str) -> list[float]:
        return [1.0, 0.0, 0.5]


def make_services(tmp_path: Path, answer: httpx.Response | Exception | None) -> Services:
    """Services whose case service answers `answer` to every call (None: not configured)."""
    users = InMemoryUserStore()
    for username, role in (("helpdesk", "helpdesk"), ("admin", "admin"), ("100001", "citizen")):
        users.create(username, PASSWORD, role)

    def handler(request: httpx.Request) -> httpx.Response:
        if isinstance(answer, Exception):
            raise answer
        assert answer is not None
        return answer

    cases = None
    if answer is not None:
        cases = CaseClient(
            "http://cases.test",
            TOKEN,
            transport=httpx.MockTransport(handler),
            sleep=lambda _s: None,
        )
    return Services(
        ocr=None,
        embedder=FakeEmbedder(),
        index=ChunkIndex(QdrantClient(":memory:"), "chunks__test"),
        storage_dir=tmp_path / "documents",
        users=users,
        audit=InMemoryAuditLog(),
        notices=InMemoryNoticeStore(users),
        cases=cases,
    )


def client_for(services: Services) -> TestClient:
    settings = Settings(
        _env_file=None, frontend_dir=Path("frontend/src"), session_secret=SecretStr("s" * 40)
    )
    return TestClient(create_app(services=services, settings=settings))


def signed_in(client: TestClient, username: str = "helpdesk") -> TestClient:
    response = client.post("/api/auth/login", json={"username": username, "password": PASSWORD})
    assert response.status_code == 200
    notice = client.get("/api/notice").json()
    body = {"version": notice["version"], "sha256": notice["sha256"]}
    assert client.post("/api/notice/acknowledge", json=body).status_code == 204
    return client


def case_views(services: Services) -> list[tuple[str, str | None, str]]:
    assert services.audit is not None
    entries = services.audit.recent()
    return [(e.actor, e.target, e.outcome) for e in entries if e.action == "case_view"]


@pytest.mark.parametrize("username", ["helpdesk", "admin"])
def test_staff_read_the_full_case(tmp_path, username):
    services = make_services(tmp_path, httpx.Response(200, json=CASE))
    client = signed_in(client_for(services), username)
    response = client.get("/api/cases/LAT-4000")
    assert response.status_code == 200
    assert response.json() == CASE
    assert case_views(services) == [(username, "LAT-4000", "ok")]


def test_residents_cannot_read_cases(tmp_path):
    services = make_services(tmp_path, httpx.Response(200, json=CASE))
    client = signed_in(client_for(services), "100001")
    assert client.get("/api/cases/LAT-4000").status_code == 403


def test_without_signing_in_the_case_is_not_shown(tmp_path):
    client = client_for(make_services(tmp_path, httpx.Response(200, json=CASE)))
    assert client.get("/api/cases/LAT-4000").status_code == 401


@pytest.mark.parametrize(
    ("answer", "status", "outcome"),
    [
        (httpx.Response(404), 404, "not_found"),
        (httpx.Response(503), 503, "error:unavailable"),
        (httpx.ReadTimeout("no answer"), 503, "error:unavailable"),
        (httpx.ConnectError("refused"), 503, "error:unavailable"),
        (httpx.Response(401), 502, "error:token_refused"),
        (httpx.Response(200, json=CASE | {"status": "closed"}), 502, "error:unexpected"),
    ],
)
def test_case_service_failures_map_to_clear_answers(tmp_path, answer, status, outcome):
    services = make_services(tmp_path, answer)
    client = signed_in(client_for(services))
    response = client.get("/api/cases/LAT-4000")
    assert response.status_code == status
    assert TOKEN not in response.text
    assert case_views(services) == [("helpdesk", "LAT-4000", outcome)]


def test_unavailable_is_never_reported_as_missing(tmp_path):
    client = signed_in(client_for(make_services(tmp_path, httpx.Response(503))))
    detail = client.get("/api/cases/LAT-4000").json()["detail"]
    assert "unavailable" in detail and "does not mean the case is missing" in detail


def test_without_a_configured_case_service_the_panel_is_unavailable(tmp_path):
    services = make_services(tmp_path, None)
    client = signed_in(client_for(services))
    assert client.get("/api/cases/LAT-4000").status_code == 503
    assert case_views(services) == [("helpdesk", "LAT-4000", "error:not_configured")]


def test_an_overlong_reference_is_refused_before_any_call(tmp_path):
    services = make_services(tmp_path, httpx.Response(200, json=CASE))
    client = signed_in(client_for(services))
    assert client.get("/api/cases/" + "x" * 65).status_code == 422
    assert case_views(services) == []


def test_health_does_not_depend_on_the_case_service(tmp_path):
    """Its outage is a state the chat reports, not a reason to take the app down (D-025)."""
    problems = make_services(tmp_path, httpx.Response(503)).readiness_problems()
    assert not any("case" in problem for problem in problems)
