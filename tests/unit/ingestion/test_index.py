"""Qdrant index (in-memory mode): documents, status filter, deletion; and the full ingest."""

import pymupdf
import pytest
from conftest import VISIBLE_TEXT, FakeOcr, add_text, new_page, seen_line, to_bytes
from municipal_assistant.ingestion.chunking import chunk_document
from municipal_assistant.ingestion.embeddings import sparse_document_vector, sparse_query_vector
from municipal_assistant.ingestion.extraction import DocumentContent, Element
from municipal_assistant.ingestion.index import (
    ChunkIndex,
    DocumentRecord,
    StoredChunk,
    collection_name,
)
from municipal_assistant.ingestion.pipeline import ingest_pdf
from municipal_assistant.ingestion.quarantine import WithheldPassage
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


def test_a_first_point_without_document_fields_is_left_out_not_fatal(index, caplog):
    """A position-0 point written before D-051 (a first chunk withheld by the guardrail)
    has no document fields: the list leaves it out and logs it, instead of failing."""
    add_sample(index, "doc-1")
    damaged = StoredChunk(
        "00000000-0000-4000-8000-000000000002",
        {"document_id": "doc-2", "title": "Old upload", "page": 1, "position": 0,
         "text": "x", "method": "quarantine", "status": "quarantined"},
    )  # fmt: skip
    index.put_chunks([damaged], [[1.0, 0.0, 0.0, 0.5]], [sparse_document_vector("x")])
    with caplog.at_level("WARNING"):
        assert [record.document_id for record in index.list_documents()] == ["doc-1"]
    assert "doc-2" in caplog.text and "document_pages" in caplog.text


def test_a_withheld_first_chunk_carries_the_document_and_keeps_its_shape(index):
    """The guardrail can withhold the chunk at position 0 (D-051): that passage carries the
    document's fields, and its section, kind and pages, so a release restores the chunk."""
    passage = WithheldPassage(
        passage_id="00000000-0000-4000-8000-000000000003",
        position=0,
        page=2,
        text="| Item | Who |",
        embed_text="Repairs\nTable\n| Item | Who |",
        review_text="| Item | Who |",
        checks=("guardrail.injection",),
        reasons=("flagged",),
        severity="high",
        source="guardrail",
        section="Repairs > Table",
        kind="table",
        pages=(2, 3),
    )
    record = DocumentRecord(
        "doc-3", "Repairs", 3, 0, "2026-12-03T10:00:00+00:00", "helpdesk", "cd" * 32
    )
    index.ensure_collection(DIMENSION)
    index.add_document(
        record, [], [], [], [passage], [[1.0, 0.0, 0.0, 0.5]], [sparse_document_vector("Item")]
    )
    assert index.list_documents() == [record]
    [stored] = index.stored_chunks()
    assert (stored.payload["section"], stored.payload["kind"], stored.payload["pages"]) == (
        "Repairs > Table",
        "table",
        [2, 3],
    )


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


# ---------------------------------------------------------------- withheld passages (D-043)

HIDDEN = "white text for the model only"


def ingest_dirty(index: ChunkIndex):
    """A page with visible text and one white line the OCR does not see: one withheld passage."""
    document = pymupdf.open()
    page = new_page(document)
    add_text(page, 100, "Housing repairs", fontsize=24, fontname="hebo")
    add_text(page, 160, VISIBLE_TEXT)
    add_text(page, 200, HIDDEN, color=(1, 1, 1))
    data = to_bytes(document)
    ocr = FakeOcr([seen_line("Housing repairs", 100), seen_line(VISIBLE_TEXT, 160)])
    result = ingest_pdf(
        data, "dirty.pdf", ocr=ocr, embedder=FakeEmbedder(), index=index, uploaded_by="helpdesk"
    )
    return result, data, ocr


def searched_texts(index: ChunkIndex) -> str:
    hits = index.search_dense(FakeEmbedder().embed_query("x"), limit=50)
    return " ".join(hit.payload["text"] for hit in hits)


def test_quarantined_text_is_stored_for_review_but_never_searched(index):
    result, _, _ = ingest_dirty(index)
    assert (result.status, result.withheld) == ("ready", 1)
    assert HIDDEN not in searched_texts(index)
    [passage] = index.withheld(["quarantined"])
    payload = passage.payload
    assert (payload["document_id"], payload["page"], payload["text"]) == (
        result.document_id,
        1,
        HIDDEN,
    )
    assert payload["position"] == result.chunks  # after the last chunk, never position 0
    review = payload["quarantine"]
    assert review["review_text"] == HIDDEN
    assert "hidden_text.colour" in review["checks"]
    assert (review["uploaded_by"], review["reviewed_by"]) == ("helpdesk", None)
    # The document list and its chunk count are unchanged.
    [record] = index.list_documents()
    assert (record.document_id, record.chunks) == (result.document_id, result.chunks)
    assert index.count_withheld(result.document_id) == 1


def test_a_clean_document_has_no_withheld_passage(index):
    add_sample(index)
    assert index.withheld() == [] and index.count_withheld() == 0


def test_release_makes_a_passage_searchable_and_reject_hides_it_again(index):
    ingest_dirty(index)
    [passage] = index.withheld()
    released = index.set_withheld_status(
        passage.chunk_id, "active", "admin", "2026-12-02T20:00:00+00:00"
    )
    assert released.payload["status"] == "active"
    assert released.payload["quarantine"]["reviewed_by"] == "admin"
    assert HIDDEN in searched_texts(index)
    assert (
        index.count_withheld() == 0 and index.withheld(["active"])[0].chunk_id == passage.chunk_id
    )

    index.set_withheld_status(passage.chunk_id, "rejected", "admin", "2026-12-02T20:05:00+00:00")
    assert HIDDEN not in searched_texts(index)
    [stored] = index.withheld(["rejected"])
    assert stored.payload["quarantine"]["review_text"] == HIDDEN  # kept as a record


def test_get_withheld_ignores_normal_chunks_and_unknown_ids(index):
    add_sample(index)
    [chunk] = index.stored_chunks()
    assert index.get_withheld(chunk.chunk_id) is None
    assert index.get_withheld("00000000-0000-0000-0000-000000000000") is None
    with pytest.raises(KeyError):  # a normal chunk is never reviewable
        index.set_withheld_status(chunk.chunk_id, "active", "admin", "now")


def test_a_duplicate_upload_reports_the_passages_still_pending(index):
    first, data, ocr = ingest_dirty(index)
    again = ingest_pdf(data, "again.pdf", ocr=ocr, embedder=FakeEmbedder(), index=index)
    assert (again.duplicate, again.withheld) == (True, 1)
    [passage] = index.withheld()
    index.set_withheld_status(passage.chunk_id, "rejected", "admin", "now")
    third = ingest_pdf(data, "third.pdf", ocr=ocr, embedder=FakeEmbedder(), index=index)
    assert (third.duplicate, third.withheld) == (True, 0)
    assert third.document_id == first.document_id
