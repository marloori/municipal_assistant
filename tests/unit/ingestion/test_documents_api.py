"""HTTP contract of /health, /documents and the document endpoints (fake services)."""

from pathlib import Path

import pymupdf
import pytest
from conftest import VISIBLE_TEXT, FakeOcr, add_text, new_page, seen_line, to_bytes
from fastapi import FastAPI
from fastapi.testclient import TestClient
from municipal_assistant.api.app import create_app
from municipal_assistant.api.services import Services
from municipal_assistant.config import Settings
from municipal_assistant.db.memory import InMemoryAuditLog, InMemoryNoticeStore, InMemoryUserStore
from municipal_assistant.ingestion.index import ChunkIndex
from municipal_assistant.ingestion.pdf_checks import UploadLimits
from pydantic import SecretStr, ValidationError
from qdrant_client import QdrantClient

PASSWORD = "correct horse"


def app_of(client: TestClient) -> FastAPI:
    """The app behind a test client. `TestClient.app` is typed as any ASGI app."""
    assert isinstance(client.app, FastAPI)
    return client.app


class FakeEmbedder:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    def check(self) -> None:
        if self.fail:
            raise ConnectionError("embedding endpoint down")

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if self.fail:
            raise ConnectionError("embedding endpoint down")
        return [[1.0, float(len(text) % 7), 0.5] for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return [1.0, 0.0, 0.5]


def make_client(
    tmp_path: Path,
    embedder: FakeEmbedder | None = None,
    max_bytes: int = 25 * 1024 * 1024,
    ingest_max_s: float = 180.0,
) -> TestClient:
    users = InMemoryUserStore()
    for username, role in (("helpdesk", "helpdesk"), ("100001", "citizen")):
        users.create(username, PASSWORD, role)
    services = Services(
        ocr=FakeOcr([seen_line("Housing repairs", 100), seen_line(VISIBLE_TEXT, 160)]),
        embedder=embedder or FakeEmbedder(),
        index=ChunkIndex(QdrantClient(":memory:"), "chunks__test"),
        storage_dir=tmp_path / "documents",
        limits=UploadLimits(max_bytes=max_bytes),
        ingest_max_s=ingest_max_s,
        users=users,
        audit=InMemoryAuditLog(),
        notices=InMemoryNoticeStore(users),
    )
    settings = Settings(
        _env_file=None, frontend_dir=Path("frontend/src"), session_secret=SecretStr("s" * 40)
    )
    return TestClient(create_app(services=services, settings=settings))


def sign_in(client: TestClient, username: str = "helpdesk", acknowledge: bool = True) -> TestClient:
    """Sign in and, by default, acknowledge the real notice served from frontend/src."""
    response = client.post("/api/auth/login", json={"username": username, "password": PASSWORD})
    assert response.status_code == 200
    if acknowledge:
        notice = client.get("/api/notice").json()
        body = {"version": notice["version"], "sha256": notice["sha256"]}
        assert client.post("/api/notice/acknowledge", json=body).status_code == 204
    return client


def policy_pdf() -> bytes:
    document = pymupdf.open()
    page = new_page(document)
    add_text(page, 100, "Housing repairs", fontsize=24, fontname="hebo")
    add_text(page, 160, VISIBLE_TEXT)
    return to_bytes(document)


def upload(client: TestClient, data: bytes, name: str = "repairs.pdf"):
    return client.post("/documents", files={"file": (name, data, "application/pdf")})


def test_health_is_200_when_services_answer(tmp_path):
    response = make_client(tmp_path).get("/health")
    assert (response.status_code, response.json()) == (200, {"status": "ok"})


def test_health_is_503_with_reasons_when_a_service_is_down(tmp_path):
    response = make_client(tmp_path, FakeEmbedder(fail=True)).get("/health")
    assert response.status_code == 503
    assert response.json()["problems"] == ["embedding service unavailable"]


def test_upload_returns_201_ready_with_the_document_id(tmp_path):
    client = make_client(tmp_path)
    response = upload(client, policy_pdf())
    body = response.json()
    assert response.status_code == 201
    assert body["status"] == "ready" and body["document_id"].startswith("doc-")
    assert body["chunks"] >= 1 and not body["duplicate"]


def test_same_file_twice_gives_the_same_id(tmp_path):
    client = make_client(tmp_path)
    data = policy_pdf()  # one file: a rebuilt PDF has a new creation date, so different bytes
    first = upload(client, data).json()
    second = upload(client, data, "another-name.pdf").json()
    assert second["document_id"] == first["document_id"] and second["duplicate"]


@pytest.mark.parametrize(
    ("data", "status", "detail"),
    [(b"hello", 422, "not a PDF"), (b"%PDF-1.7 broken", 422, "cannot be parsed")],
)
def test_unusable_files_are_refused_with_a_reason(tmp_path, data, status, detail):
    response = upload(make_client(tmp_path), data)
    assert response.status_code == status
    assert detail in response.json()["detail"]


def test_oversized_upload_is_413(tmp_path):
    response = upload(make_client(tmp_path, max_bytes=100), policy_pdf())
    assert response.status_code == 413


def test_missing_file_field_is_422(tmp_path):
    assert make_client(tmp_path).post("/documents", data={"other": "x"}).status_code == 422


def test_embedding_outage_is_503_and_nothing_is_indexed(tmp_path):
    client = sign_in(make_client(tmp_path, FakeEmbedder(fail=True)))
    response = upload(client, policy_pdf())
    assert response.status_code == 503
    assert "not indexed" in response.json()["detail"]
    assert client.get("/api/documents").json() == []


def test_document_list_is_503_not_500_when_the_index_is_down(tmp_path, monkeypatch):
    client = sign_in(make_client(tmp_path))

    def unreachable():
        raise ConnectionError("qdrant down")

    monkeypatch.setattr(app_of(client).state.services.index, "list_documents", unreachable)
    response = client.get("/api/documents")
    assert response.status_code == 503
    assert "unavailable" in response.json()["detail"]


def test_document_list_and_original_pdf(tmp_path):
    client = sign_in(make_client(tmp_path))
    data = policy_pdf()
    document_id = upload(client, data).json()["document_id"]
    [summary] = client.get("/api/documents").json()
    assert (summary["document_id"], summary["title"]) == (document_id, "Housing repairs")
    assert summary["uploaded_by"] == "helpdesk"  # the signed-in uploader, not "api"
    pdf = client.get(f"/api/documents/{document_id}/pdf")
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    assert pdf.content == data


@pytest.mark.parametrize("document_id", ["doc-0000000000000000", "..%2F..%2Fsecrets", "doc-zz"])
def test_unknown_or_malformed_document_ids_are_404(tmp_path, document_id):
    client = sign_in(make_client(tmp_path))
    assert client.get(f"/api/documents/{document_id}/pdf").status_code == 404


def test_document_endpoints_check_the_role(tmp_path):
    client = make_client(tmp_path)
    document_id = upload(client, policy_pdf()).json()["document_id"]  # contract: no sign-in
    assert client.get("/api/documents").status_code == 401
    assert client.get(f"/api/documents/{document_id}/pdf").status_code == 401
    sign_in(client, "100001")  # a resident may list policies, not open staff PDFs
    assert client.get("/api/documents").status_code == 200
    assert client.get(f"/api/documents/{document_id}/pdf").status_code == 403


def test_frontend_is_served_from_the_same_origin(tmp_path):
    response = make_client(tmp_path).get("/login.html")
    assert response.status_code == 200 and "Sign in" in response.text


def test_uploads_are_audited_with_their_actor(tmp_path):
    client = make_client(tmp_path)
    audit = app_of(client).state.services.audit
    data = policy_pdf()
    document_id = upload(client, data).json()["document_id"]
    sign_in(client)
    upload(client, data)  # the same file again: a duplicate
    upload(client, b"hello")  # not a PDF
    records = [
        (e.actor, e.outcome, e.target) for e in audit.recent() if e.action == "upload_document"
    ]
    assert records == [
        ("helpdesk", "rejected", records[0][2]),
        ("helpdesk", "duplicate", document_id),
        ("api", "ready", document_id),
    ]


def test_an_upload_over_the_time_limit_is_422_audited_and_not_indexed(tmp_path):
    # A limit far below the time one page takes: the first page check already fails.
    client = make_client(tmp_path, ingest_max_s=1e-9)
    services = app_of(client).state.services
    response = upload(client, policy_pdf())
    assert response.status_code == 422
    assert "longer than" in response.json()["detail"]
    assert "Nothing was indexed" in response.json()["detail"]
    assert services.index.list_documents() == []
    assert not any((tmp_path / "documents").glob("*"))  # the original PDF is not stored
    outcomes = [e.outcome for e in services.audit.recent() if e.action == "upload_document"]
    assert outcomes == ["rejected:timeout"]


def test_the_time_limit_setting_defaults_to_180_s_and_must_be_positive(monkeypatch):
    assert Settings(_env_file=None).ingest_max_s == 180.0
    monkeypatch.setenv("INGEST_MAX_S", "42")
    assert Settings(_env_file=None).ingest_max_s == 42.0
    monkeypatch.setenv("INGEST_MAX_S", "0")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_contract_endpoints_never_ask_for_the_notice(tmp_path):
    """The acceptance tests call /health and /documents without the UI's notice (D-023)."""
    client = sign_in(make_client(tmp_path), acknowledge=False)
    assert client.get("/api/documents").json() == {"detail": "notice_required"}
    assert client.get("/health").status_code == 200
    assert upload(client, policy_pdf()).status_code == 201
