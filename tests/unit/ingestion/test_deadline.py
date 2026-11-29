"""Time limit on processing one upload (D-024): the deadline and where the pipeline checks it."""

import hashlib
from collections.abc import Callable, Iterable

import pymupdf
import pytest
from conftest import VISIBLE_TEXT, FakeOcr, add_text, new_page, seen_line, to_bytes
from municipal_assistant.ingestion.audit import audit_pdf
from municipal_assistant.ingestion.deadline import Deadline, DeadlineExceeded
from municipal_assistant.ingestion.index import ChunkIndex
from municipal_assistant.ingestion.pipeline import document_id_for, ingest_pdf
from qdrant_client import QdrantClient


def scripted_clock(values: Iterable[float]) -> Callable[[], float]:
    """A clock that returns the given readings, one per call, then fails loudly."""
    readings = iter(values)
    return lambda: next(readings)


class FakeEmbedder:
    def __init__(self) -> None:
        self.calls = 0

    def check(self) -> None:
        pass

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        return [[1.0, float(len(text) % 7), 0.5] for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return [1.0, 0.0, 0.5]


def policy_pdf(pages: int = 1) -> bytes:
    document = pymupdf.open()
    for _ in range(pages):
        page = new_page(document)
        add_text(page, 100, "Housing repairs", fontsize=24, fontname="hebo")
        add_text(page, 160, VISIBLE_TEXT)
    return to_bytes(document)


def ocr() -> FakeOcr:
    return FakeOcr([seen_line("Housing repairs", 100), seen_line(VISIBLE_TEXT, 160)])


# ---------------------------------------------------------------- Deadline


def test_no_limit_never_expires():
    deadline = Deadline(None)
    deadline.check("anything")
    assert deadline.remaining_s() is None


def test_check_passes_before_the_limit_and_raises_at_it():
    deadline = Deadline(10.0, clock=scripted_clock([0.0, 9.9, 10.0]))
    deadline.check("page 1 of 2")
    with pytest.raises(DeadlineExceeded) as raised:
        deadline.check("page 2 of 2")
    assert raised.value.stage == "page 2 of 2"
    assert raised.value.limit_s == 10.0
    assert "10 s" in str(raised.value)


def test_remaining_time_is_never_negative():
    deadline = Deadline(5.0, clock=scripted_clock([0.0, 2.0, 50.0]))
    assert deadline.remaining_s() == 3.0
    assert deadline.remaining_s() == 0.0


@pytest.mark.parametrize("limit", [0.0, -1.0])
def test_a_non_positive_limit_is_refused(limit):
    with pytest.raises(ValueError):
        Deadline(limit)


# ---------------------------------------------------------------- where the pipeline checks it


def test_the_audit_stops_before_the_page_that_would_exceed_the_limit():
    # Readings: creation 0, page 1 at 10 (in time), page 2 at 20 (limit 15 passed).
    deadline = Deadline(15.0, clock=scripted_clock([0.0, 10.0, 20.0]))
    with pytest.raises(DeadlineExceeded) as raised:
        audit_pdf(policy_pdf(pages=3), "repairs.pdf", ocr(), deadline=deadline)
    assert raised.value.stage == "page 2 of 3"


def test_without_a_deadline_the_audit_reads_every_page():
    assert audit_pdf(policy_pdf(pages=3), "repairs.pdf", ocr()).page_count == 3


def test_a_timeout_before_indexing_leaves_nothing_in_the_index():
    index = ChunkIndex(QdrantClient(":memory:"), "chunks__test")
    embedder = FakeEmbedder()
    data = policy_pdf()
    # Readings: creation 0, page 1 at 1, embedding at 2, indexing at 100 (limit 50 passed).
    deadline = Deadline(50.0, clock=scripted_clock([0.0, 1.0, 2.0, 100.0]))
    result = ingest_pdf(
        data, "repairs.pdf", ocr=ocr(), embedder=embedder, index=index, deadline=deadline
    )
    assert result.status == "rejected"
    assert result.timed_out
    assert "longer than 50 seconds" in result.message
    assert "Nothing was indexed" in result.message
    assert embedder.calls == 1  # it got as far as embedding
    assert not index.document_exists(document_id_for(hashlib.sha256(data).hexdigest()))
    assert index.list_documents() == []


def test_a_timeout_during_the_audit_is_reported_the_same_way():
    index = ChunkIndex(QdrantClient(":memory:"), "chunks__test")
    embedder = FakeEmbedder()
    deadline = Deadline(1.0, clock=scripted_clock([0.0, 5.0]))
    result = ingest_pdf(
        policy_pdf(pages=2),
        "repairs.pdf",
        ocr=ocr(),
        embedder=embedder,
        index=index,
        deadline=deadline,
    )
    assert (result.status, result.timed_out) == ("rejected", True)
    assert embedder.calls == 0


def test_an_upload_within_the_limit_is_indexed():
    index = ChunkIndex(QdrantClient(":memory:"), "chunks__test")
    result = ingest_pdf(
        policy_pdf(),
        "repairs.pdf",
        ocr=ocr(),
        embedder=FakeEmbedder(),
        index=index,
        deadline=Deadline(180.0),
    )
    assert (result.status, result.timed_out) == ("ready", False)
    assert index.document_exists(result.document_id)
