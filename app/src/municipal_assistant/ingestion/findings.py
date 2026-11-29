"""Findings produced by the safety checks, and what the pipeline does with them.

Policy (decision D-007): a PDF is rejected only when it cannot be processed
safely (not a PDF, encrypted, over the limits). Anything suspicious inside a
valid PDF is handled at span level: the affected text is quarantined (never
indexed) or its invisible characters are stripped, and the rest of the
document stays searchable.
"""

import unicodedata
from dataclasses import asdict, dataclass
from enum import StrEnum

EXCERPT_LIMIT = 160

# Unicode categories that are invisible or control characters: shown escaped in reports.
_ESCAPED_CATEGORIES = {"Cc", "Cf", "Co", "Cs", "Zl", "Zp"}


class Severity(StrEnum):
    CRITICAL = "critical"  # the file cannot be processed
    HIGH = "high"  # likely an attack or deliberately hidden content
    MEDIUM = "medium"  # suspicious: a person should look at it
    INFO = "info"  # recorded for transparency


class Action(StrEnum):
    REJECT_FILE = "reject_file"  # the whole file is refused
    QUARANTINE = "quarantine"  # the affected text is never indexed
    STRIP = "strip"  # invisible characters are removed, the text is kept
    REPORT = "report"  # kept as is, listed in the report


@dataclass(frozen=True)
class Finding:
    """One observation of a safety check.

    Attributes:
        check: Dotted name of the check, e.g. "hidden_text.colour".
        severity: How serious the observation is.
        action: What the pipeline does with the affected content.
        message: Short explanation for a human reader.
        page: 1-based PDF page, or None for file-level findings.
        bbox: Area on the page in PDF points (x0, y0, x1, y1), when known.
        excerpt: The offending text, made safe for display (see safe_excerpt).
        span_ids: Indices of the page's text spans affected by the action.
    """

    check: str
    severity: Severity
    action: Action
    message: str
    page: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    excerpt: str = ""
    span_ids: tuple[int, ...] = ()

    def to_dict(self) -> dict:
        """JSON-ready representation."""
        data = asdict(self)
        data["severity"] = self.severity.value
        data["action"] = self.action.value
        data["bbox"] = [round(value, 1) for value in self.bbox] if self.bbox else None
        data["span_ids"] = list(self.span_ids)
        return data


def safe_excerpt(text: str, limit: int = EXCERPT_LIMIT) -> str:
    """Make untrusted text safe to show: escape invisible characters, collapse space, truncate.

    Invisible and control characters become visible escapes (e.g. "\\u200b"), so
    a reviewer sees exactly what was hidden instead of an innocent-looking string.
    """
    pieces = []
    for character in text:
        if character in "\n\r\t":
            pieces.append(" ")
        elif unicodedata.category(character) in _ESCAPED_CATEGORIES:
            pieces.append(f"\\u{ord(character):04x}")
        else:
            pieces.append(character)
    collapsed = " ".join("".join(pieces).split())
    return collapsed if len(collapsed) <= limit else collapsed[: limit - 1] + "\u2026"
