"""Withheld passages: quarantined text kept for an administrator's review (D-043).

The safety audit keeps flagged text out of the index (D-007). Since D-043 that text is
kept, not thrown away. Each quarantined block becomes a *withheld passage*, stored in the
document's Qdrant collection with status "quarantined", which no search sees. An
administrator reads it, then makes one of two decisions:

- **release:** status "active", so it becomes searchable like any chunk;
- **reject:** status "rejected", so it stays as a record and is never searched.

Every decision goes to the audit log. The passage text never does: it is untrusted content.

Passages are embedded at ingestion, so a release is only a payload update (the Step 3b
design). The index is rebuilt from empty at every deployment, so passages last as long as
their document; the audit log keeps the history.
"""

import re
import unicodedata
from dataclasses import dataclass

from municipal_assistant.ingestion.audit import DocumentAudit, QuarantinedBlock
from municipal_assistant.ingestion.chunking import chunk_id, embedding_text, estimate_tokens

QUARANTINED = "quarantined"  # waiting for review: never searched
REJECTED = "rejected"  # refused by an administrator: never searched
METHOD = "quarantine"  # the `method` payload value that marks a withheld passage
MAX_PASSAGE_CHARS = 1400  # about 350 tokens, the chunk size (D-016)

# Invisible and control characters: removed from the indexed text, escaped in the review text.
_INVISIBLE = {"Cc", "Cf", "Co", "Cs", "Zl", "Zp"}
_SPACES = re.compile(r"[ \t]+")


@dataclass(frozen=True)
class WithheldPassage:
    """One withheld passage, ready to be stored next to the document's chunks.

    Attributes:
        passage_id: Deterministic UUID, the Qdrant point id (same scheme as chunk ids).
        position: Pass 1: after the document's last chunk, so it never takes position 0.
            A chunk flagged by the guardrail (D-050) keeps its own position, which can be 0:
            the index then stores the document's fields on this passage (D-051).
        page: 1-based PDF page, the page a released passage is cited with.
        text: The cleaned text: what is indexed and cited if the passage is released.
        embed_text: What is embedded: the document title, then the text.
        review_text: The text for the administrator, invisible characters made visible.
        checks: The checks that quarantined it, most severe first.
        reasons: Their messages for a human reader, in the same order.
        severity: The highest severity of those checks.
        source: "text_layer", "image" or "guardrail".
        section, kind, pages: A flagged chunk's heading path, kind and pages, so that a
            release puts back exactly that chunk (D-051). Pass 1 keeps the defaults: a
            plain text passage on its one page.
    """

    passage_id: str
    position: int
    page: int
    text: str
    embed_text: str
    review_text: str
    checks: tuple[str, ...]
    reasons: tuple[str, ...]
    severity: str
    source: str
    section: str = ""
    kind: str = "text"
    pages: tuple[int, ...] = ()

    @property
    def tokens(self) -> int:
        return estimate_tokens(self.text)


def indexable_text(text: str) -> str:
    """The text as it would be indexed: invisible characters removed, blank lines dropped."""
    visible = "".join(
        " " if character == "\t" else character
        for character in text
        if character in "\n\t" or unicodedata.category(character) not in _INVISIBLE
    )
    lines = (_SPACES.sub(" ", line).strip() for line in visible.splitlines())
    return "\n".join(line for line in lines if line)


def review_text(text: str) -> str:
    """The text for a reviewer: every invisible character shown as an escape, e.g. "\\u200b".

    Line breaks are kept, so the administrator sees the passage as it was laid out.
    """
    return "".join(
        character
        if character == "\n" or unicodedata.category(character) not in _INVISIBLE
        else f"\\u{ord(character):04x}"
        for character in text
    )


def split_text(text: str, limit: int = MAX_PASSAGE_CHARS) -> list[str]:
    """Split a long block at spaces into pieces of at most `limit` characters.

    A word longer than the limit is cut, so no piece ever exceeds it.
    """
    pieces: list[str] = []
    rest = text.strip()
    while len(rest) > limit:
        cut = max(rest.rfind(" ", 0, limit + 1), rest.rfind("\n", 0, limit + 1))
        if cut <= 0:
            cut = limit
        pieces.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    if rest:
        pieces.append(rest)
    return pieces


def document_blocks(audit: DocumentAudit) -> list[QuarantinedBlock]:
    """Every quarantined block of the document, page by page."""
    return [block for page in audit.pages for block in page.quarantined_blocks]


def withheld_passages(
    document_id: str, title: str, blocks: list[QuarantinedBlock], first_position: int
) -> list[WithheldPassage]:
    """Turn the audit's quarantined blocks into passages to store for review.

    A block longer than one chunk is split, so a released passage is never larger than a
    chunk. A piece with nothing visible left after cleaning (only invisible characters) is
    skipped: there is nothing to index or to decide; the audit still counts it.

    Args:
        first_position: The position of the first passage: the number of chunks.
    """
    passages: list[WithheldPassage] = []
    for block in blocks:
        for piece in split_text(block.text):
            text = indexable_text(piece)
            if not text:
                continue
            position = first_position + len(passages)
            passages.append(
                WithheldPassage(
                    passage_id=chunk_id(document_id, position, text),
                    position=position,
                    page=block.page,
                    text=text,
                    embed_text=embedding_text(title, "", text),
                    review_text=review_text(piece),
                    checks=block.checks,
                    reasons=block.reasons,
                    severity=str(block.severity),
                    source=block.source,
                )
            )
    return passages
