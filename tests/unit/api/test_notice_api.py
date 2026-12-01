"""The information notice: loading, acknowledgement and the gate on the UI-only endpoints (D-023)."""

import hashlib
import re
from pathlib import Path

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from municipal_assistant.api.app import create_app
from municipal_assistant.api.notice import NOTICE_VERSION, Notice, load_notice, notice_digest
from municipal_assistant.api.services import Services
from municipal_assistant.config import Settings
from municipal_assistant.db.memory import InMemoryAuditLog, InMemoryNoticeStore, InMemoryUserStore
from municipal_assistant.db.notices import InvalidNotice, UnknownUser
from municipal_assistant.ingestion.index import ChunkIndex
from pydantic import SecretStr
from qdrant_client import QdrantClient

PASSWORD = "correct horse"
FRONTEND = Path(__file__).resolve().parents[3] / "frontend/src"
NOTICE_V1 = Notice("v1", "1" * 64, "legal/ai-notice-v1.md", "legal/ai-notice-v1-full.md")
NOTICE_V2 = Notice("v2", "2" * 64, "legal/ai-notice-v2.md", "legal/ai-notice-v2-full.md")

# The SHA-256 of each published notice version. A failure here means the text of a
# published version changed: restore it, and publish the new text as a new version.
PUBLISHED = {"v1": "b6c43131fedf1d11cf6389292d3dc7f481bed8649d9cb8b2cad9fbc9746ad942"}

# UI-only endpoints a user needs before acknowledging the notice, or without a
# session at all. Every other /api/* route must depend on `require_user`.
EXEMPT_FROM_NOTICE = {
    "/api/auth/login",
    "/api/auth/logout",
    "/api/auth/me",
    "/api/notice",
    "/api/notice/acknowledge",
    "/api/chat/reset",  # "anyone" in docs/ui-api.md: no session to check
}
CONTRACT_PATHS = {"/health", "/documents", "/chat"}


def app_of(client: TestClient) -> FastAPI:
    """The app behind a test client. `TestClient.app` is typed as any ASGI app."""
    assert isinstance(client.app, FastAPI)
    return client.app


class FakeEmbedder:
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[1.0, 0.0] for _ in texts]

    def embed_query(self, text: str) -> list[float]:
        return [1.0, 0.0]


def settings(frontend_dir: Path = Path("missing")) -> Settings:
    return Settings(_env_file=None, frontend_dir=frontend_dir, session_secret=SecretStr("s" * 40))


@pytest.fixture
def users() -> InMemoryUserStore:
    store = InMemoryUserStore()
    for username, role in (("admin", "admin"), ("helpdesk", "helpdesk"), ("100001", "citizen")):
        store.create(username, PASSWORD, role)
    return store


def make_client(
    tmp_path: Path,
    users: InMemoryUserStore,
    notice: Notice | None = NOTICE_V1,
    notices: InMemoryNoticeStore | None = None,
    frontend_dir: Path = Path("missing"),
) -> TestClient:
    services = Services(
        ocr=None,
        embedder=FakeEmbedder(),
        index=ChunkIndex(QdrantClient(":memory:"), "chunks__test"),
        storage_dir=tmp_path,
        users=users,
        audit=InMemoryAuditLog(),
        notices=notices if notices is not None else InMemoryNoticeStore(users),
    )
    return TestClient(create_app(services=services, settings=settings(frontend_dir), notice=notice))


@pytest.fixture
def client(tmp_path, users) -> TestClient:
    return make_client(tmp_path, users)


def login(client: TestClient, username: str):
    return client.post("/api/auth/login", json={"username": username, "password": PASSWORD})


def acknowledge(client: TestClient, notice: Notice = NOTICE_V1, **extra):
    body = {"version": notice.version, "sha256": notice.sha256, **extra}
    return client.post("/api/notice/acknowledge", json=body)


def audit_of(client: TestClient) -> list[tuple[str, str, str | None]]:
    """(action, outcome, target) of the notice events, newest first."""
    entries = app_of(client).state.services.audit.recent()
    return [(e.action, e.outcome, e.target) for e in entries if e.action == "notice_acknowledge"]


# ---------- Loading the notice ----------


def test_the_published_notice_loads_from_the_frontend():
    notice = load_notice(FRONTEND)
    assert notice is not None and notice.version == NOTICE_VERSION
    for url in (notice.summary_url, notice.full_url):
        text = (FRONTEND / url).read_text(encoding="utf-8")
        assert "Draft for illustration, not legal advice" in text
    assert "artificial-intelligence system" in (FRONTEND / notice.summary_url).read_text("utf-8")


def test_published_notice_texts_never_change():
    for version, expected in PUBLISHED.items():
        notice = load_notice(FRONTEND, version)
        assert notice is not None
        assert notice.sha256 == expected, (
            f"The text of notice {version} changed. Restore it, and publish the new text "
            "as a new version (NOTICE_VERSION and new files): stored acknowledgements refer to it."
        )


def test_the_digest_covers_both_texts_and_ignores_line_endings():
    digest = notice_digest(b"short\nnotice\n", b"full\n")
    assert digest == hashlib.sha256(b"short\nnotice\n\x00full\n").hexdigest()
    assert notice_digest(b"short\r\nnotice\r\n", b"full\r\n") == digest
    assert notice_digest(b"short\nnotice\n", b"full!\n") != digest
    # The separator keeps "ab" + "c" and "a" + "bc" apart.
    assert notice_digest(b"ab", b"c") != notice_digest(b"a", b"bc")


def test_no_frontend_means_no_notice_but_a_missing_file_stops_the_app(tmp_path):
    assert load_notice(tmp_path / "absent") is None
    (tmp_path / "legal").mkdir()
    (tmp_path / "legal/ai-notice-v1.md").write_text("short", encoding="utf-8")
    with pytest.raises(FileNotFoundError):
        load_notice(tmp_path)
    with pytest.raises(FileNotFoundError):
        create_app(services=None, settings=settings(tmp_path))


def test_get_notice_is_public(client):
    assert client.get("/api/notice").json() == {
        "version": "v1",
        "sha256": "1" * 64,
        "summary_url": "legal/ai-notice-v1.md",
        "full_url": "legal/ai-notice-v1-full.md",
    }


# ---------- Acknowledgement ----------


def test_login_and_me_report_the_notice_state(client):
    assert login(client, "helpdesk").json()["notice"] == {"version": "v1", "acknowledged": False}
    assert client.get("/api/auth/me").json()["notice"]["acknowledged"] is False
    assert acknowledge(client).status_code == 204
    assert client.get("/api/auth/me").json()["notice"] == {"version": "v1", "acknowledged": True}


def test_ui_endpoints_are_closed_until_the_notice_is_acknowledged(client):
    login(client, "admin")
    for path in ("/api/documents", "/api/admin/users", "/api/admin/audit"):
        response = client.get(path)
        assert (response.status_code, response.json()) == (403, {"detail": "notice_required"}), path
    assert acknowledge(client).status_code == 204
    for path in ("/api/documents", "/api/admin/users", "/api/admin/audit"):
        assert client.get(path).status_code == 200, path


def test_the_role_is_still_checked_after_the_acknowledgement(client):
    login(client, "100001")
    acknowledge(client)
    assert client.get("/api/documents").status_code == 200
    assert client.get("/api/admin/users").status_code == 403


def test_acknowledging_is_recorded_once_and_audited(client):
    login(client, "helpdesk")
    assert acknowledge(client).status_code == 204
    assert acknowledge(client).status_code == 204  # idempotent
    rows = app_of(client).state.services.notices.rows
    assert list(rows) == [("helpdesk", "v1")] and rows[("helpdesk", "v1")][0] == "1" * 64
    assert audit_of(client) == [
        ("notice_acknowledge", "duplicate", "v1"),
        ("notice_acknowledge", "ok", "v1"),
    ]


@pytest.mark.parametrize(
    "notice",
    [
        Notice("v0", "1" * 64, "", ""),  # an old version
        Notice("v1", "0" * 64, "", ""),  # the right version, but another text
    ],
)
def test_an_outdated_notice_is_409_and_nothing_is_recorded(client, notice):
    login(client, "helpdesk")
    response = acknowledge(client, notice)
    assert (response.status_code, response.json()) == (409, {"detail": "notice_outdated"})
    assert app_of(client).state.services.notices.rows == {}
    assert audit_of(client) == [("notice_acknowledge", "denied:outdated", notice.version)]


def test_acknowledging_needs_a_session(client):
    assert acknowledge(client).status_code == 401


@pytest.mark.parametrize(
    "body",
    [
        {"version": "v1", "sha256": "1" * 64, "user": "admin"},  # extra field
        {"version": "v1"},  # missing field
        {"version": "v1", "sha256": "1" * 65},  # too long
    ],
)
def test_a_malformed_acknowledgement_is_422(client, body):
    login(client, "helpdesk")
    assert client.post("/api/notice/acknowledge", json=body).status_code == 422


def test_a_new_notice_version_asks_again(tmp_path, users):
    notices = InMemoryNoticeStore(users)
    notices.acknowledge("helpdesk", "v1", "1" * 64)
    old = make_client(tmp_path, users, NOTICE_V1, notices)
    login(old, "helpdesk")
    assert old.get("/api/documents").status_code == 200

    new = make_client(tmp_path, users, NOTICE_V2, notices)  # the app restarted with v2
    assert login(new, "helpdesk").json()["notice"] == {"version": "v2", "acknowledged": False}
    assert new.get("/api/documents").json() == {"detail": "notice_required"}
    assert acknowledge(new, NOTICE_V1).status_code == 409  # the page showed the old text
    assert acknowledge(new, NOTICE_V2).status_code == 204
    assert new.get("/api/documents").status_code == 200


# ---------- Failures: fail closed ----------


def test_without_a_notice_the_ui_endpoints_are_unavailable(tmp_path, users):
    client = make_client(tmp_path, users, notice=None)  # no frontend folder: no notice
    assert client.get("/api/notice").status_code == 503
    assert login(client, "admin").json()["notice"] is None
    assert client.get("/api/documents").status_code == 503
    assert acknowledge(client).status_code == 503


def test_a_store_outage_is_503_and_login_sets_no_cookie(tmp_path, users):
    notices = InMemoryNoticeStore(users)
    client = make_client(tmp_path, users, notices=notices)
    login(client, "helpdesk")
    notices.fail_with = psycopg.OperationalError("connection refused")
    assert client.get("/api/auth/me").status_code == 503
    assert client.get("/api/documents").status_code == 503
    assert acknowledge(client).status_code == 503

    fresh = make_client(tmp_path, users, notices=notices)
    response = login(fresh, "admin")
    assert response.status_code == 503 and "session" not in fresh.cookies


def test_without_a_notice_store_the_ui_endpoints_are_unavailable(client):
    login(client, "helpdesk")
    app_of(client).state.services.notices = None
    assert client.get("/api/auth/me").status_code == 503
    assert client.get("/api/documents").status_code == 503


# ---------- Which endpoints the gate covers ----------


def api_operations(client: TestClient) -> list[tuple[str, str]]:
    """(method, path) of every route in the OpenAPI schema, path parameters filled in."""
    operations = []
    for path, methods in app_of(client).openapi()["paths"].items():
        concrete = re.sub(r"\{[^}]+\}", "doc-0000000000000000", path)
        operations.extend((method.upper(), concrete) for method in methods)
    return operations


def test_every_other_ui_endpoint_requires_the_acknowledgement(client):
    """A new /api/* route is gated unless it is added, on purpose, to EXEMPT_FROM_NOTICE."""
    login(client, "admin")  # signed in, every role allowed, notice not acknowledged
    gated = [
        (method, path)
        for method, path in api_operations(client)
        if path.startswith("/api/") and path not in EXEMPT_FROM_NOTICE
    ]
    assert ("GET", "/api/documents") in gated and ("POST", "/api/admin/users") in gated
    for method, path in gated:
        response = client.request(method, path, json={})
        assert (response.status_code, response.json()) == (403, {"detail": "notice_required"}), (
            method,
            path,
        )


def test_contract_endpoints_need_no_session_and_no_notice(client):
    login(client, "helpdesk")  # signed in, notice not acknowledged
    contract = [(m, p) for m, p in api_operations(client) if p in CONTRACT_PATHS]
    assert ("GET", "/health") in contract and ("POST", "/documents") in contract
    for method, path in contract:
        response = client.request(method, path)
        assert response.status_code not in (401, 403), (method, path, response.status_code)


# ---------- The in-memory store keeps the PostgreSQL rules ----------


def test_the_store_rejects_bad_values_and_unknown_users(users):
    notices = InMemoryNoticeStore(users)
    with pytest.raises(InvalidNotice):
        notices.acknowledge("helpdesk", "1", "1" * 64)
    with pytest.raises(InvalidNotice):
        notices.acknowledge("helpdesk", "v1", "ABC")
    with pytest.raises(UnknownUser):
        notices.acknowledge("nobody", "v1", "1" * 64)
    assert notices.acknowledge(" HelpDesk ", "v1", "1" * 64) is True
    assert notices.has_acknowledged("helpdesk", "v1") and not notices.has_acknowledged(
        "admin", "v1"
    )
