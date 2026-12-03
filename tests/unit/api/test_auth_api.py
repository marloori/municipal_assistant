"""Sign-in, roles, admin endpoints and audit records over HTTP (in-memory stores)."""

import logging
from pathlib import Path

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from municipal_assistant.api.app import create_app
from municipal_assistant.api.notice import Notice
from municipal_assistant.api.services import Services
from municipal_assistant.config import Settings
from municipal_assistant.db.memory import InMemoryAuditLog, InMemoryNoticeStore, InMemoryUserStore
from municipal_assistant.ingestion.index import ChunkIndex
from pydantic import SecretStr
from qdrant_client import QdrantClient

PASSWORD = "correct horse"
NOT_RECOGNISED = "Username or password not recognised."
# The notice is tested in test_notice_api.py; here every seeded user has already acknowledged it.
TEST_NOTICE = Notice("v1", "a" * 64, "legal/ai-notice-v1.md", "legal/ai-notice-v1-full.md")
ACKNOWLEDGED = {"version": "v1", "acknowledged": True}


def app_of(client: TestClient) -> FastAPI:
    """The app behind a test client. `TestClient.app` is typed as any ASGI app."""
    assert isinstance(client.app, FastAPI)
    return client.app


class FakeEmbedder:
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[1.0, 0.0] for _ in texts]

    def embed_query(self, text: str) -> list[float]:
        return [1.0, 0.0]


class DownDatabase:
    def check(self) -> None:
        raise psycopg.OperationalError("connection refused")


def settings(session_secret: str = "s" * 40) -> Settings:
    return Settings(
        _env_file=None,
        frontend_dir=Path("missing"),
        session_secret=SecretStr(session_secret),
        login_max_failures=3,
    )


@pytest.fixture
def stores() -> tuple[InMemoryUserStore, InMemoryAuditLog]:
    users = InMemoryUserStore()
    for username, role in (("admin", "admin"), ("helpdesk", "helpdesk"), ("100001", "citizen")):
        users.create(username, PASSWORD, role)
    return users, InMemoryAuditLog()


def acknowledged_by_everyone(users: InMemoryUserStore) -> InMemoryNoticeStore:
    """A notice store in which every existing user has acknowledged TEST_NOTICE."""
    notices = InMemoryNoticeStore(users)
    for user in users.list_users():
        notices.acknowledge(user.username, TEST_NOTICE.version, TEST_NOTICE.sha256)
    return notices


def make_client(tmp_path, stores, **service_changes) -> TestClient:
    users, audit = stores
    service_changes.setdefault("notices", acknowledged_by_everyone(users))
    services = Services(
        ocr=None,
        embedder=FakeEmbedder(),
        index=ChunkIndex(QdrantClient(":memory:"), "chunks__test"),
        storage_dir=tmp_path,
        users=users,
        audit=audit,
        **service_changes,
    )
    return TestClient(create_app(services=services, settings=settings(), notice=TEST_NOTICE))


@pytest.fixture
def client(tmp_path, stores) -> TestClient:
    return make_client(tmp_path, stores)


def login(client: TestClient, username: str, password: str = PASSWORD):
    return client.post("/api/auth/login", json={"username": username, "password": password})


def test_login_sets_a_strict_http_only_cookie_and_me_returns_the_user(client):
    response = login(client, "  HelpDesk ")
    assert response.status_code == 200
    expected = {"username": "helpdesk", "role": "helpdesk", "notice": ACKNOWLEDGED}
    assert response.json() == expected
    [cookie] = [c for c in response.headers.get_list("set-cookie") if c.startswith("session=")]
    for attribute in ("HttpOnly", "SameSite=strict", "Path=/", "Max-Age=28800"):
        assert attribute.lower() in cookie.lower(), attribute
    assert "secure" not in cookie.lower()  # plain HTTP in development (session_cookie_secure)
    assert client.get("/api/auth/me").json() == expected


def test_every_failed_login_gets_the_same_answer(client, stores):
    _, audit = stores
    wrong = login(client, "helpdesk", "wrong horse")
    unknown = login(client, "nobody", PASSWORD)
    assert (wrong.status_code, unknown.status_code) == (401, 401)
    assert wrong.json() == unknown.json() == {"detail": NOT_RECOGNISED}
    outcomes = [(e.outcome, e.target) for e in audit.recent() if e.action == "login"]
    # Newest first. The username of an unknown user is not stored: it may be a mistyped password.
    assert outcomes == [("denied:unknown_user", None), ("denied:wrong_password", "helpdesk")]


def test_repeated_failures_are_throttled_even_with_the_right_password(client):
    for _ in range(3):
        assert login(client, "helpdesk", "wrong horse").status_code == 401
    blocked = login(client, "helpdesk")
    assert blocked.status_code == 429 and int(blocked.headers["Retry-After"]) > 0
    assert login(client, "admin").status_code == 200  # other users are not affected


def test_a_deactivated_user_loses_access_at_once(client, stores):
    users, _ = stores
    login(client, "helpdesk")
    assert client.get("/api/auth/me").status_code == 200
    users.set_active("helpdesk", False)
    assert client.get("/api/auth/me").status_code == 401  # the cookie is still there
    assert login(client, "helpdesk").status_code == 401


def test_a_forged_session_cookie_is_ignored(client):
    client.cookies.set("session", "eyJ1IjoiYWRtaW4iLCJleHAiOjk5OTk5OTk5OTl9.forged")
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/admin/users").status_code == 401


def deleted_cookies(response) -> set[str]:
    """Names of the cookies the response deletes (Max-Age=0)."""
    return {
        header.split("=", 1)[0]
        for header in response.headers.get_list("set-cookie")
        if "max-age=0" in header.lower()
    }


def test_login_starts_a_new_chat_and_logout_clears_both_cookies(client, stores):
    _, audit = stores
    client.cookies.set("chat_id", "previous-resident", domain="testserver.local")
    response = login(client, "helpdesk")
    assert deleted_cookies(response) == {"chat_id"}
    assert "chat_id" not in client.cookies
    client.cookies.set("chat_id", "current-chat", domain="testserver.local")
    response = client.post("/api/auth/logout")
    assert response.status_code == 204
    assert deleted_cookies(response) == {"session", "chat_id"}
    assert "session" not in client.cookies and "chat_id" not in client.cookies
    assert client.get("/api/auth/me").status_code == 401
    assert client.post("/api/auth/logout").status_code == 204  # idempotent
    assert [e.action for e in audit.recent()][:2] == ["logout", "login"]


@pytest.mark.parametrize(
    ("username", "expected"), [(None, 401), ("helpdesk", 403), ("100001", 403), ("admin", 200)]
)
def test_admin_endpoints_need_the_admin_role(client, username, expected):
    if username:
        login(client, username)
    assert client.get("/api/admin/users").status_code == expected
    assert client.get("/api/admin/audit").status_code == expected
    new_user = {"username": "someone", "password": PASSWORD, "role": "admin"}
    assert client.post("/api/admin/users", json=new_user).status_code == (
        201 if expected == 200 else expected
    )


def test_admin_creates_users_and_never_sees_password_hashes(client, stores):
    _, audit = stores
    login(client, "admin")
    created = client.post(
        "/api/admin/users", json={"username": "New.Staff", "password": PASSWORD, "role": "helpdesk"}
    )
    assert created.status_code == 201
    assert created.json()["username"] == "new.staff" and created.json()["active"] is True
    duplicate = client.post(
        "/api/admin/users", json={"username": "new.staff", "password": PASSWORD, "role": "admin"}
    )
    assert duplicate.status_code == 409
    invalid = client.post(
        "/api/admin/users", json={"username": "x", "password": "short", "role": "admin"}
    )
    assert invalid.status_code == 422 and invalid.json()["detail"].startswith("Username")
    listed = client.get("/api/admin/users").json()
    assert {"admin", "helpdesk", "100001", "new.staff"} <= {u["username"] for u in listed}
    assert all(set(u) == {"username", "role", "active", "created_at"} for u in listed)
    assert [(e.action, e.outcome) for e in audit.recent()][:3] == [
        ("user_create", "denied:invalid"),
        ("user_create", "denied:exists"),
        ("user_create", "ok"),
    ]


def test_audit_endpoint_returns_newest_first_within_its_limit(client):
    login(client, "admin")
    login(client, "admin")
    newest = client.get("/api/admin/audit", params={"limit": 1}).json()
    assert len(newest) == 1 and newest[0]["action"] == "login" and newest[0]["actor"] == "admin"
    assert set(newest[0]) == {"ts", "actor", "role", "action", "target", "outcome", "latency_ms"}
    assert client.get("/api/admin/audit", params={"limit": 0}).status_code == 422
    assert client.get("/api/admin/audit", params={"limit": 1001}).status_code == 422


def test_every_response_carries_a_request_id_shared_with_its_audit_record(client, stores):
    _, audit = stores
    response = login(client, "helpdesk")
    request_id = response.headers["X-Request-ID"]
    assert len(request_id) == 32
    assert audit.recent()[0].request_id == request_id
    assert client.get("/api/auth/me").headers["X-Request-ID"] != request_id


def test_a_database_outage_is_503_for_sign_in_but_logout_still_works(client, stores):
    users, _ = stores
    login(client, "helpdesk")
    users.fail_with = psycopg.OperationalError("connection refused")
    assert login(client, "admin").status_code == 503
    assert client.get("/api/auth/me").status_code == 503  # not a misleading "please sign in"
    assert client.post("/api/auth/logout").status_code == 204


def test_a_failing_audit_log_never_fails_the_request(client, stores, caplog):
    _, audit = stores
    audit.fail_with = psycopg.OperationalError("disk full")
    with caplog.at_level(logging.ERROR):
        assert login(client, "helpdesk").status_code == 200
    assert "Audit write failed (OperationalError): login ok" in caplog.text


def test_without_a_user_store_sign_in_is_unavailable(tmp_path, stores):
    client = make_client(tmp_path, stores)
    app_of(client).state.services.users = None
    assert login(client, "helpdesk").status_code == 503
    assert client.get("/api/auth/me").status_code == 401


def test_health_reports_the_database(tmp_path, stores):
    client = make_client(tmp_path, stores, database=DownDatabase())
    response = client.get("/health")
    assert response.status_code == 503
    assert "database unavailable" in response.json()["problems"]


def test_the_app_refuses_to_start_without_a_strong_session_secret(tmp_path, stores):
    with pytest.raises(ValueError, match="SESSION_SECRET"):
        create_app(services=None, settings=settings(session_secret="short"))
