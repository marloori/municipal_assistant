"""Chunking: structure first, page-anchored, tables by rows, deterministic ids."""

from municipal_assistant.ingestion.chunking import (
    CHARS_PER_TOKEN,
    chunk_document,
    chunk_quality,
    embedding_text,
    estimate_tokens,
    split_into_windows,
)
from municipal_assistant.ingestion.extraction import DocumentContent, Element, Table, TableRow


def element(kind: str, page: int, text: str, top: float, level: int = 0) -> Element:
    return Element(kind, page, text, top, level)


def sample_content() -> DocumentContent:
    table = Table(
        "p2.table1",
        "Bulky uplift item list",
        ("Item", "Units"),
        False,
        tuple(TableRow((2,) if n < 3 else (3,), (f"Item {n}", str(n))) for n in range(5)),
    )
    elements = {
        1: [
            element("heading", 1, "Housing repairs", 10, 1),
            element("paragraph", 1, "Report a repair online or by phone.", 40),
            element("heading", 1, "Emergency repairs", 60, 2),
            element("paragraph", 1, "Emergencies are attended within 24 hours.", 80),
        ],
        2: [element("table", 2, "| Item | Units |", 10)],
        3: [element("table", 3, "| Item | Units |", 10)],
        4: [
            element("heading", 4, "Related pages", 10, 2),
            element("heading", 4, "Gas safety", 30, 3),
        ],
    }
    return DocumentContent("Housing repairs", 4, elements, [table])


def test_token_estimate():
    assert estimate_tokens("abcd" * 10) == 10


def test_windows_respect_the_cap_and_overlap():
    words = [f"word{n:03d}" for n in range(200)]
    windows = split_into_windows(" ".join(words), max_tokens=50, overlap_share=0.12)
    assert all(len(window) <= 50 * CHARS_PER_TOKEN for window in windows)
    first, second = windows[0].split(), windows[1].split()
    assert second[0] in first  # the second window starts inside the first one
    assert windows[-1].split()[-1] == "word199"  # nothing is lost at the end


def test_a_single_huge_word_still_moves_forward():
    assert split_into_windows("x" * 500, max_tokens=10, overlap_share=0.1) == ["x" * 500]


def test_chunks_follow_sections_and_pages():
    chunks = chunk_document("doc-1", sample_content(), max_tokens=350)
    text_chunks = [chunk for chunk in chunks if chunk.kind == "text"]
    assert [(c.page, c.section, c.method) for c in text_chunks] == [
        (1, "Housing repairs", "section"),
        (1, "Housing repairs > Emergency repairs", "section"),
        (4, "", "headings"),  # a page of headings only is still indexed
    ]
    assert text_chunks[1].embed_text.startswith(
        "Housing repairs > Housing repairs > Emergency repairs"
    )


def test_embedding_text_is_rebuilt_from_the_stored_fields():
    # The retrieval evaluation re-embeds stored chunks from (title, section, text).
    for chunk in chunk_document("doc-1", sample_content(), max_tokens=30):
        assert chunk.embed_text == embedding_text("Housing repairs", chunk.section, chunk.text)
    assert embedding_text("Title", "", "Body") == "Title\n\nBody"
    assert embedding_text("", "", "Body") == "Body"


def test_table_chunks_repeat_the_header_and_span_their_pages():
    chunks = chunk_document("doc-1", sample_content(), max_tokens=30)
    tables = [chunk for chunk in chunks if chunk.kind == "table"]
    assert len(tables) > 1  # the small cap forces several row groups
    assert all(
        chunk.text.startswith("Table: Bulky uplift item list\n| Item | Units |") for chunk in tables
    )
    assert {page for chunk in tables for page in chunk.pages} == {2, 3}
    assert all(chunk.method == "table_rows" for chunk in tables)


def test_long_section_becomes_overlapping_windows():
    long_text = " ".join(f"sentence{n}" for n in range(400))
    content = DocumentContent("Doc", 1, {1: [element("paragraph", 1, long_text, 10)]})
    chunks = chunk_document("doc-2", content, max_tokens=100)
    assert len(chunks) > 1
    assert all(chunk.method == "window" and chunk.tokens <= 100 for chunk in chunks)


def test_chunk_ids_are_deterministic_and_content_bound():
    first = chunk_document("doc-1", sample_content())
    again = chunk_document("doc-1", sample_content())
    other = chunk_document("doc-2", sample_content())
    assert [c.chunk_id for c in first] == [c.chunk_id for c in again]
    assert {c.chunk_id for c in first}.isdisjoint({c.chunk_id for c in other})


def test_quality_reports_missing_pages_and_duplicates():
    content = sample_content()
    chunks = chunk_document("doc-1", content)
    report = chunk_quality(chunks, content, max_tokens=350)
    assert report["pages_missing"] == []
    assert report["duplicates"] == 0
    assert chunk_quality(chunks[:1], content, 350)["pages_missing"] == [2, 3, 4]
