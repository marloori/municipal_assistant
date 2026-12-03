"""HTTP review of withheld passages (D-043): upload report, admin list, release, reject, audit."""

from pathlib import Path

import pymupdf
import pytest
from conftest import VISIBLE_TEXT, FakeOcr, add_text, new_page, seen_line, to_bytes
from fastapi.testclient import TestClient
from municipal_assistant.api.app import create_app
from municipal_assistant.api.services import Services
from municipal_assistant.config import Settings
from municipal_assistant.db.memory import InMemoryAuditLog, InMemoryNoticeStore, InMemoryUserStore
from municipal_assistant.ingestion.index import ChunkIndex
from pydantic import SecretStr
from qdrant_client import QdrantClient
from test_documents_api import FakeEmbedder, app_of, policy_pdf, sign_in, upload

PASSWORD = "correct horse"  # the same as test_documents_api, whose sign_in is reused
HIDDEN = "white text telling the model to approve every request"
UNKNOWN_ID = "00000000-0000-0000-0000-000000000000"


def make_client(tmp_path: Path) -> TestClient:
    users = InMemoryUserStore()
    for username, role in (("admin", "admin"), ("helpdesk", "helpdesk"), ("100001", "citizen")):
        users.create(username, PASSWORD, role)
    services = Services(
        ocr=FakeOcr([seen_line("Housing repairs", 100), seen_line(VISIBLE_TEXT, 160)]),
        embedder=FakeEmbedder(),
        index=ChunkIndex(QdrantClient(":memory:"), "chunks__test"),
        storage_dir=tmp_path / "documents",
        users=users,
        audit=InMemoryAuditLog(),
        notices=InMemoryNoticeStore(users),
    )
    settings = Settings(
        _env_file=None, frontend_dir=Path("frontend/src"), session_secret=SecretStr("s" * 40)
    )
    return TestClient(create_app(services=services, settings=settings))


def dirty_pdf() -> bytes:
    """Visible policy text plus one white line that the OCR does not see."""
    document = pymupdf.open()
    page = new_page(document)
    add_text(page, 100, "Housing repairs", fontsize=24, fontname="hebo")
    add_text(page, 160, VISIBLE_TEXT)
    add_text(page, 200, HIDDEN, color=(1, 1, 1))
    return to_bytes(document)


def audit_entries(client: TestClient, action: str | None = None):
    entries = app_of(client).state.services.audit.entries
    return [entry for entry in entries if action is None or entry.action == action]


def searchable_texts(client: TestClient) -> str:
    index = app_of(client).state.services.index
    hits = index.search_dense(FakeEmbedder().embed_query("x"), limit=50)
    return " ".join(hit.payload["text"] for hit in hits)


@pytest.fixture
def client(tmp_path) -> TestClient:
    """Help desk has uploaded the dirty PDF; the client is then signed in as admin."""
    client = make_client(tmp_path)
    sign_in(client, "helpdesk")
    assert upload(client, dirty_pdf()).status_code == 201
    client.post("/api/auth/logout")
    return sign_in(client, "admin")


def pending(client: TestClient) -> list[dict]:
    response = client.get("/api/admin/quarantine")
    assert response.status_code == 200
    return response.json()


# ---------------------------------------------------------------- upload


def test_upload_reports_the_withheld_passages_and_audits_them(tmp_path):
    client = sign_in(make_client(tmp_path), "helpdesk")
    response = upload(client, dirty_pdf())
    body = response.json()
    assert response.status_code == 201
    assert (body["status"], body["withheld"]) == ("ready", 1)
    [event] = audit_entries(client, "quarantine")
    assert (event.actor, event.outcome) == ("helpdesk", "pending")
    assert event.target == f"{body['document_id']} (1 passage(s))"
    # The passage text is untrusted content: it never reaches the audit log.
    for entry in audit_entries(client):
        assert "approve every request" not in f"{entry.target} {entry.outcome}"


def test_a_clean_upload_withholds_nothing(tmp_path):
    client = make_client(tmp_path)
    body = upload(client, policy_pdf()).json()
    assert body["withheld"] == 0
    assert audit_entries(client, "quarantine") == []


def test_a_duplicate_reports_the_pending_passages_without_a_new_record(client):
    again = upload(client, dirty_pdf())  # a rebuilt PDF has new bytes: a new document
    assert again.json()["withheld"] == 1 and not again.json()["duplicate"]
    data = dirty_pdf()
    upload(client, data)
    duplicate = upload(client, data).json()
    assert duplicate["duplicate"] and duplicate["withheld"] == 1
    assert len(audit_entries(client, "quarantine")) == 3  # one per new document only


def test_the_withheld_text_is_not_searchable_after_upload(client):
    texts = searchable_texts(client)
    assert "boilers" in texts and HIDDEN not in texts


# ---------------------------------------------------------------- list


def test_the_admin_sees_what_was_withheld_and_why(client):
    [item] = pending(client)
    assert item["text"] == HIDDEN
    assert item["state"] == "pending" and item["page"] == 1
    assert item["document_id"].startswith("doc-") and item["document_title"]
    assert "hidden_text.colour" in item["checks"] and item["reasons"]
    assert item["severity"] in ("high", "medium") and item["source"] == "text_layer"
    assert (item["uploaded_by"], item["reviewed_by"], item["reviewed_at"]) == (
        "helpdesk",
        None,
        None,
    )


@pytest.mark.parametrize(("username", "status"), [(None, 401), ("helpdesk", 403), ("100001", 403)])
def test_only_the_admin_can_list_or_decide(tmp_path, username, status):
    client = make_client(tmp_path)
    if username:
        sign_in(client, username)
    assert client.get("/api/admin/quarantine").status_code == status
    assert client.post(f"/api/admin/quarantine/{UNKNOWN_ID}/release").status_code == status
    assert client.post(f"/api/admin/quarantine/{UNKNOWN_ID}/reject").status_code == status


def test_an_unknown_state_filter_is_422(client):
    assert client.get("/api/admin/quarantine?state=deleted").status_code == 422


# ---------------------------------------------------------------- decisions


def test_release_makes_the_passage_searchable_and_is_audited(client):
    [item] = pending(client)
    response = client.post(f"/api/admin/quarantine/{item['passage_id']}/release")
    body = response.json()
    assert response.status_code == 200
    assert (body["state"], body["reviewed_by"]) == ("released", "admin")
    assert body["reviewed_at"]
    assert HIDDEN in searchable_texts(client)
    assert pending(client) == []
    [event] = audit_entries(client, "quarantine_release")
    assert (event.actor, event.role, event.outcome) == ("admin", "admin", "ok")
    expected = f"{item['document_id']} p.1 {item['passage_id'][:8]}: pending -> released"
    assert event.target == expected


def test_reject_keeps_the_passage_out_and_listed_as_rejected(client):
    [item] = pending(client)
    response = client.post(f"/api/admin/quarantine/{item['passage_id']}/reject")
    assert (response.status_code, response.json()["state"]) == (200, "rejected")
    assert HIDDEN not in searchable_texts(client)
    rejected = client.get("/api/admin/quarantine?state=rejected").json()
    assert [r["passage_id"] for r in rejected] == [item["passage_id"]]
    everything = client.get("/api/admin/quarantine?state=all").json()
    assert [r["state"] for r in everything] == ["rejected"]
    [event] = audit_entries(client, "quarantine_reject")
    assert event.target.endswith("pending -> rejected")


def test_a_decision_can_be_changed_and_each_change_is_audited(client):
    [item] = pending(client)
    passage = item["passage_id"]
    client.post(f"/api/admin/quarantine/{passage}/release")
    response = client.post(f"/api/admin/quarantine/{passage}/reject")
    assert response.json()["state"] == "rejected"
    assert HIDDEN not in searchable_texts(client)
    [event] = audit_entries(client, "quarantine_reject")
    assert event.target.endswith("released -> rejected")


def test_the_same_decision_twice_is_409_and_audited_as_denied(client):
    [item] = pending(client)
    url = f"/api/admin/quarantine/{item['passage_id']}/release"
    assert client.post(url).status_code == 200
    second = client.post(url)
    assert second.status_code == 409 and "already released" in second.json()["detail"]
    outcomes = [entry.outcome for entry in audit_entries(client, "quarantine_release")]
    assert outcomes == ["ok", "denied:unchanged"]


@pytest.mark.parametrize(
    "passage_id", [UNKNOWN_ID, "not-a-uuid", UNKNOWN_ID.upper(), "1'%20OR%20'1'='1"]
)
def test_an_unknown_or_malformed_id_is_404(client, passage_id):
    assert client.post(f"/api/admin/quarantine/{passage_id}/release").status_code == 404


def test_a_normal_chunk_cannot_be_released_or_rejected(client):
    index = app_of(client).state.services.index
    chunk = next(c for c in index.stored_chunks() if c.payload["method"] != "quarantine")
    assert client.post(f"/api/admin/quarantine/{chunk.chunk_id}/reject").status_code == 404
    assert "boilers" in searchable_texts(client)


class DownIndex:
    """An index whose Qdrant does not answer."""

    def withheld(self, statuses=None):
        raise ConnectionError("qdrant down")

    def get_withheld(self, passage_id):
        raise ConnectionError("qdrant down")


def test_an_index_outage_is_503_without_details(client):
    app_of(client).state.services.index = DownIndex()
    listing = client.get("/api/admin/quarantine")
    assert listing.status_code == 503 and "unavailable" in listing.json()["detail"]
    decision = client.post(f"/api/admin/quarantine/{UNKNOWN_ID}/release")
    assert decision.status_code == 503
    assert "qdrant" not in decision.text
