"""Chunking: structured content becomes citable chunks (lecture 13, hybrid strategy).

- Text is split by structure first: a chunk never crosses a heading or a page,
  so every chunk cites one page and one section. A section longer than the cap
  is cut into overlapping windows (about 12 % overlap).
- Tables are chunked by rows, with the header repeated in every chunk; a row
  is never split. A chunk spans the pages of its rows.
- Every chunk records how it was made (`method`) and has a deterministic id
  (document, position, content hash), stable across index rebuilds.

Token counts are estimated (about 4 characters per token for English text):
the cap only needs to be safe, not exact.
"""

import hashlib
import math
import uuid
from dataclasses import dataclass

from municipal_assistant.ingestion.extraction import (
    DocumentContent,
    Table,
    TableRow,
    table_markdown,
)

_CHUNK_NAMESPACE = uuid.UUID("6f3b8c1e-5a2d-4e7b-9c41-2b8f0d6a7e15")
CHARS_PER_TOKEN = 4


def estimate_tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


@dataclass(frozen=True)
class Chunk:
    """A unit of retrieval and citation.

    Attributes:
        chunk_id: Deterministic UUID (document, position, content hash).
        position: Order of the chunk within the document, from 0.
        page: The page cited for this chunk (the first of `pages`).
        pages: Every page the chunk draws from.
        section: Heading path, e.g. "Housing repairs > Emergency repairs".
        kind: "text" or "table".
        text: What is shown and cited.
        embed_text: What is embedded: document title and section, then the text.
        method: "section", "window" or "table_rows".
        tokens: Estimated token count of `text`.
    """

    chunk_id: str
    position: int
    page: int
    pages: tuple[int, ...]
    section: str
    kind: str
    text: str
    embed_text: str
    method: str
    tokens: int


def chunk_id(document_id: str, position: int, text: str) -> str:
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    return str(uuid.uuid5(_CHUNK_NAMESPACE, f"{document_id}:{position}:{digest}"))


def embedding_text(title: str, section: str, text: str) -> str:
    """What gets embedded: "title > section", a blank line, then the chunk text.

    Every input is kept in the index payload, so the retrieval evaluation can
    re-embed stored chunks with another model without re-running extraction.
    """
    context = " > ".join(part for part in (title, section) if part)
    return f"{context}\n\n{text}" if context else text


def split_into_windows(text: str, max_tokens: int, overlap_share: float) -> list[str]:
    """Cut a long text into word windows of at most `max_tokens`, overlapping by `overlap_share`."""
    words = text.split()
    window_chars = max_tokens * CHARS_PER_TOKEN
    windows: list[str] = []
    start = 0
    while start < len(words):
        end, length = start, 0
        while end < len(words) and length + len(words[end]) + 1 <= window_chars:
            length += len(words[end]) + 1
            end += 1
        end = max(end, start + 1)  # a single word longer than the window still moves forward
        windows.append(" ".join(words[start:end]))
        if end >= len(words):
            break
        step = max(1, int((end - start) * (1 - overlap_share)))
        start += step
    return windows


@dataclass
class _Draft:
    page: int
    pages: tuple[int, ...]
    section: str
    kind: str
    text: str
    method: str


def _section_drafts(
    texts: list[str], page: int, section: str, max_tokens: int, overlap_share: float
) -> list[_Draft]:
    """One draft for a short section; overlapping windows for a section over the cap."""
    text = "\n\n".join(texts).strip()
    if not text:
        return []
    if len(text) <= max_tokens * CHARS_PER_TOKEN:
        return [_Draft(page, (page,), section, "text", text, "section")]
    return [
        _Draft(page, (page,), section, "text", window, "window")
        for window in split_into_windows(text, max_tokens, overlap_share)
    ]


def _text_drafts(content: DocumentContent, max_tokens: int, overlap_share: float) -> list[_Draft]:
    drafts: list[_Draft] = []
    path: list[tuple[int, str]] = []  # (level, heading)
    for page in range(1, content.page_count + 1):
        buffer: list[str] = []
        page_headings: list[str] = []
        drafts_before = len(drafts)
        for element in content.elements.get(page, []):
            section = " > ".join(heading for _, heading in path)
            if element.kind in ("heading", "table"):
                # A heading closes the section; tables are chunked by rows from content.tables.
                drafts.extend(_section_drafts(buffer, page, section, max_tokens, overlap_share))
                buffer = []
                if element.kind == "heading":
                    path = [(level, text) for level, text in path if level < element.level]
                    path.append((element.level, element.text))
                    page_headings.append(element.text)
            else:
                candidate = "\n\n".join([*buffer, element.text])
                if buffer and len(candidate) > max_tokens * CHARS_PER_TOKEN:
                    drafts.extend(_section_drafts(buffer, page, section, max_tokens, overlap_share))
                    buffer = []
                buffer.append(element.text)
        section = " > ".join(heading for _, heading in path)
        drafts.extend(_section_drafts(buffer, page, section, max_tokens, overlap_share))
        has_table = any(element.kind == "table" for element in content.elements.get(page, []))
        if len(drafts) == drafts_before and page_headings and not has_table:
            # A page of headings only (e.g. a list of links to other sections) is still content.
            drafts.extend(
                _Draft(page, (page,), "", "text", text, "headings")
                for text in [
                    window
                    for window in split_into_windows(
                        "\n".join(page_headings), max_tokens, overlap_share
                    )
                ]
            )
    return drafts


def _table_drafts(table: Table, max_tokens: int) -> list[_Draft]:
    drafts: list[_Draft] = []
    caption = f"Table: {table.title}" if table.title else "Table"
    rows: list[TableRow] = []

    def flush() -> None:
        if not rows:
            return
        pages = tuple(sorted({page for row in rows for page in row.pages}))
        text = caption + "\n" + table_markdown(table.header, rows)
        drafts.append(_Draft(pages[0], pages, table.title, "table", text, "table_rows"))
        rows.clear()

    for row in table.rows:
        candidate = caption + "\n" + table_markdown(table.header, [*rows, row])
        if rows and estimate_tokens(candidate) > max_tokens:
            flush()
        rows.append(row)  # a single oversized row is kept whole, never split
    flush()
    return drafts


def chunk_document(
    document_id: str, content: DocumentContent, max_tokens: int = 350, overlap_share: float = 0.12
) -> list[Chunk]:
    """All chunks of a document: text by section and page, then tables by rows."""
    drafts = _text_drafts(content, max_tokens, overlap_share)
    for table in content.tables:
        drafts.extend(_table_drafts(table, max_tokens))
    drafts.sort(key=lambda draft: (draft.page, 0 if draft.kind == "text" else 1))
    chunks = []
    for position, draft in enumerate(drafts):
        chunks.append(
            Chunk(
                chunk_id=chunk_id(document_id, position, draft.text),
                position=position,
                page=draft.page,
                pages=draft.pages,
                section=draft.section,
                kind=draft.kind,
                text=draft.text,
                embed_text=embedding_text(content.title, draft.section, draft.text),
                method=draft.method,
                tokens=estimate_tokens(draft.text),
            )
        )
    return chunks


def chunk_quality(chunks: list[Chunk], content: DocumentContent, max_tokens: int) -> dict:
    """Lecture 13 gates for one document: page coverage, size cap, duplicates."""
    content_pages = {page for page, elements in content.elements.items() if elements}
    covered = {page for chunk in chunks for page in chunk.pages}
    texts = [chunk.text for chunk in chunks]
    return {
        "chunks": len(chunks),
        "pages_with_content": len(content_pages),
        "pages_missing": sorted(content_pages - covered),
        "over_cap": sum(
            1 for chunk in chunks if chunk.tokens > max_tokens and chunk.method != "table_rows"
        ),
        "duplicates": len(texts) - len(set(texts)),
    }
