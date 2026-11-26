"""Qdrant index (in-memory mode): documents, status filter, deletion; and the full ingest."""

import pymupdf
import pytest
from conftest import VISIBLE_TEXT, FakeOcr, add_text, new_page, seen_line, to_bytes
from municipal_assistant.ingestion.chunking import chunk_document
from municipal_assistant.ingestion.embeddings import sparse_document_vector
from municipal_assistant.ingestion.extraction import DocumentContent, Element
from municipal_assistant.ingestion.index import ChunkIndex, DocumentRecord, collection_name
from municipal_assistant.ingestion.pipeline import ingest_pdf
from qdrant_client import QdrantClient

DIMENSION = 4


class FakeEmbedder:
    """Deterministic 4-d vectors: enough to exercise the index."""

    @staticmethod
    def _vector(text: str) -> list[float]:
        return [1.0, float(len(text) % 5), float(text.count("water")), 0.5]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vector(text)


@pytest.fixture
def index() -> ChunkIndex:
    return ChunkIndex(QdrantClient(":memory:"), collection_name("Qwen3-Embedding:0.6B"))


def add_sample(index: ChunkIndex, document_id: str = "doc-1") -> None:
    content = DocumentContent(
        "Repairs",
        1,
        {1: [Element("paragraph", 1, "The Directorate repairs the water supply.", 0.0)]},
    )
    chunks = chunk_document(document_id, content)
    embedder = FakeEmbedder()
    index.ensure_collection(DIMENSION)
    record = DocumentRecord(
        document_id, "Repairs", 1, len(chunks), "2026-11-26T10:00:00+00:00", "admin", "ab" * 32
    )
    index.add_document(
        record,
        chunks,
        embedder.embed_documents([c.embed_text for c in chunks]),
        [sparse_document_vector(c.embed_text) for c in chunks],
    )


def test_collection_name_is_per_model():
    assert collection_name("Qwen3-Embedding:0.6B") == "chunks__qwen3-embedding-0-6b"


def test_documents_are_listed_found_and_deleted(index):
    assert not index.document_exists("doc-1")
    add_sample(index)
    assert index.document_exists("doc-1")
    [record] = index.list_documents()
    assert (record.document_id, record.title, record.uploaded_by) == ("doc-1", "Repairs", "admin")
    index.delete_document("doc-1")
    assert not index.document_exists("doc-1")


def test_search_only_returns_active_chunks(index):
    add_sample(index)
    hits = index.search_dense(FakeEmbedder().embed_query("water supply"))
    assert hits and hits[0].payload["page"] == 1
    index._client.set_payload(
        index.collection, {"status": "quarantined"}, points=[hits[0].chunk_id]
    )
    assert index.search_dense(FakeEmbedder().embed_query("water supply")) == []


def test_ingest_is_searchable_idempotent_and_keeps_quarantined_text_out(index):
    document = pymupdf.open()
    page = new_page(document)
    add_text(page, 100, "Housing repairs", fontsize=24, fontname="hebo")
    add_text(page, 160, VISIBLE_TEXT)
    add_text(page, 200, "white text for the model only", color=(1, 1, 1))
    data = to_bytes(document)
    ocr = FakeOcr([seen_line("Housing repairs", 100), seen_line(VISIBLE_TEXT, 160)])

    first = ingest_pdf(
        data, "repairs.pdf", ocr=ocr, embedder=FakeEmbedder(), index=index, uploaded_by="helpdesk"
    )
    assert first.status == "ready" and first.chunks >= 1 and not first.duplicate
    assert first.document_id.startswith("doc-")
    texts = " ".join(
        hit.payload["text"] for hit in index.search_dense(FakeEmbedder().embed_query("x"), limit=20)
    )
    assert "boilers" in texts and "white text" not in texts

    again = ingest_pdf(data, "renamed.pdf", ocr=ocr, embedder=FakeEmbedder(), index=index)
    assert (again.status, again.duplicate, again.document_id) == ("ready", True, first.document_id)


def test_unusable_file_is_rejected_and_nothing_is_indexed(index):
    result = ingest_pdf(b"not a pdf", "fake.pdf", ocr=None, embedder=FakeEmbedder(), index=index)
    assert result.status == "rejected"
    assert "not a PDF" in result.message
    assert index.list_documents() == []
