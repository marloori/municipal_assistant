"""Qdrant index (in-memory mode): documents, status filter, deletion; and the full ingest."""

import pymupdf
import pytest
from conftest import VISIBLE_TEXT, FakeOcr, add_text, new_page, seen_line, to_bytes
from municipal_assistant.ingestion.chunking import chunk_document
from municipal_assistant.ingestion.embeddings import sparse_document_vector, sparse_query_vector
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


def add_texts(index: ChunkIndex, texts: list[str], document_id: str = "doc-2") -> None:
    """One section per text, so each text becomes its own chunk."""
    elements = []
    for n, text in enumerate(texts):
        elements.append(Element("heading", 1, f"Section {n}", 10.0 + 40 * n, 2))
        elements.append(Element("paragraph", 1, text, 30.0 + 40 * n))
    content = DocumentContent("Guide", 1, {1: elements})
    chunks = chunk_document(document_id, content)
    embedder = FakeEmbedder()
    index.ensure_collection(DIMENSION)
    record = DocumentRecord(
        document_id, "Guide", 1, len(chunks), "2026-11-26T10:00:00+00:00", "admin", "cd" * 32
    )
    index.add_document(
        record,
        chunks,
        embedder.embed_documents([c.embed_text for c in chunks]),
        [sparse_document_vector(c.embed_text) for c in chunks],
    )


def test_sparse_search_ranks_by_terms_and_ignores_stopword_only_queries(index):
    add_texts(index, ["Bulky uplift bookings every four weeks.", "Recycling centre opening hours."])
    hits = index.search_sparse(sparse_query_vector("bulky uplift"), limit=5)
    assert hits and "Bulky uplift" in hits[0].payload["text"]
    assert index.search_sparse(sparse_query_vector("what is the"), limit=5) == []


def test_branches_return_both_rankings_and_skip_quarantined_chunks(index):
    add_texts(index, ["Bulky uplift bookings every four weeks.", "Recycling centre opening hours."])
    vector = FakeEmbedder().embed_query("bulky uplift")
    dense, sparse = index.search_branches(vector, sparse_query_vector("bulky uplift"), limit=5)
    assert [h.chunk_id for h in dense] == [h.chunk_id for h in index.search_dense(vector, 5)]
    assert "Bulky uplift" in sparse[0].payload["text"]
    index._client.set_payload(
        index.collection, {"status": "quarantined"}, points=[sparse[0].chunk_id]
    )
    dense, sparse = index.search_branches(vector, sparse_query_vector("bulky uplift"), limit=5)
    assert all("Bulky uplift" not in hit.payload["text"] for hit in dense + sparse)


def test_branches_have_no_bm25_ranking_for_a_stopword_only_query(index):
    add_texts(index, ["Bulky uplift bookings every four weeks."])
    dense, sparse = index.search_branches([1.0] * DIMENSION, sparse_query_vector("what is the"))
    assert dense and sparse == []


def test_dbsf_fuses_inside_qdrant_and_falls_back_to_dense(index):
    add_texts(index, ["Bulky uplift bookings every four weeks.", "Recycling centre opening hours."])
    vector = FakeEmbedder().embed_query("bulky uplift")
    hits = index.search_dbsf(vector, sparse_query_vector("bulky uplift"), limit=5)
    assert "Bulky uplift" in hits[0].payload["text"]
    only_dense = index.search_dbsf(vector, sparse_query_vector("what is the"), limit=5)
    assert [h.chunk_id for h in only_dense] == [h.chunk_id for h in index.search_dense(vector, 5)]


def test_stored_chunks_can_be_copied_with_new_vectors(index):
    add_sample(index)
    stored = index.stored_chunks()
    assert stored and all(chunk.payload["document_id"] == "doc-1" for chunk in stored)
    copy = ChunkIndex(index._client, "eval__copy")
    copy.ensure_collection(2)
    copy.put_chunks(
        stored,
        [[1.0, 0.0] for _ in stored],
        [sparse_document_vector(chunk.payload["text"]) for chunk in stored],
    )
    assert [c.chunk_id for c in copy.stored_chunks()] == [c.chunk_id for c in stored]
    assert copy.search_dense([1.0, 0.0])[0].payload in [chunk.payload for chunk in stored]
