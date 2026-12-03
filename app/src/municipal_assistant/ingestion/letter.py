"""Read a resident's letter for "Explain my letter": the safety audit and extraction, no index.

A letter is personal data. It goes through the same safety audit and extraction as a policy
PDF (`pipeline.extract_pdf`: validation, hidden-text and injection checks, OCR), and then
stops: nothing is chunked, embedded, indexed, written to disk or stored in the database.
The extracted text lives only in the chat's memory (`agent/chat_state.py`) until the chat
ends (D-048).

Text the audit quarantines (hidden text, instructions written for the assistant) is never
part of the letter's text: `PageData` already excludes it. `LetterFindings` records only
what was blocked (the checks and a count), never the text, so the API can report it to an
administrator without keeping any of the letter.
"""

from dataclasses import dataclass

from municipal_assistant.ingestion.audit import DocumentAudit
from municipal_assistant.ingestion.deadline import Deadline
from municipal_assistant.ingestion.findings import Action, Severity
from municipal_assistant.ingestion.ocr import OcrEngine
from municipal_assistant.ingestion.pdf_checks import UploadLimits
from municipal_assistant.ingestion.pipeline import extract_pdf

# A letter is short. These bound the work a single "explain" request can cause.
LETTER_MAX_PAGES = 10
LETTER_MAX_BYTES = 10 * 1024 * 1024
# Only a display name for the audit: the client's file name is never used or kept.
LETTER_FILE_NAME = "letter.pdf"
TRUNCATION_MARK = "[The rest of the letter was not read: it is longer than the assistant can take.]"


class LetterRejected(Exception):
    """The letter cannot be read: not a usable PDF, over the limits, or no readable text."""


@dataclass(frozen=True)
class LetterFindings:
    """What the safety audit blocked or flagged in a letter: no letter text at all.

    Attributes:
        blocked: Quarantined runs of text, never shown to the model.
        checks: The names of the checks that fired (`injection.instruction`, ...), sorted.
        pages: The pages where they fired, sorted.
    """

    blocked: int = 0
    checks: tuple[str, ...] = ()
    pages: tuple[int, ...] = ()

    @property
    def flagged(self) -> bool:
        return bool(self.blocked or self.checks)

    def summary(self) -> str:
        """One line for the audit log: counts and check names, never text."""
        pages = ", ".join(str(page) for page in self.pages) or "-"
        return f"{self.blocked} part(s) blocked; checks: {', '.join(self.checks)}; pages: {pages}"


@dataclass(frozen=True)
class Letter:
    """A letter as the chat keeps it in memory.

    Attributes:
        text: Page-anchored markdown of the readable text, quarantined text excluded,
            cut to the room the chat allows (`truncated`).
        pages: Pages in the PDF.
        truncated: The text was cut to fit the model's context.
        findings: What the safety audit blocked (kept to warn staff on later turns).
    """

    text: str
    pages: int
    truncated: bool = False
    findings: LetterFindings = LetterFindings()


def letter_findings(audit: DocumentAudit) -> LetterFindings:
    """The checks that quarantined text or raised a warning (medium or high severity).

    Routine clean-up (icon-font characters stripped at INFO level) and plain reports
    (an external web address) are not findings here, as in the audit's own status.
    """
    relevant = [
        finding
        for finding in audit.all_findings()
        if finding.action == Action.QUARANTINE
        or finding.severity in (Severity.HIGH, Severity.MEDIUM)
    ]
    blocked = sum(len(page.quarantined_blocks) for page in audit.pages)
    return LetterFindings(
        blocked=blocked,
        checks=tuple(sorted({finding.check for finding in relevant})),
        pages=tuple(sorted({finding.page for finding in relevant if finding.page is not None})),
    )


def cut_text(text: str, max_chars: int) -> tuple[str, bool]:
    """Cut `text` to at most `max_chars` characters, at a line or word end when possible.

    Returns the text and whether it was cut. A cut text ends with `TRUNCATION_MARK`, which
    counts towards the limit, so the model knows it did not see everything.
    """
    if len(text) <= max_chars:
        return text, False
    room = max(0, max_chars - len(TRUNCATION_MARK) - 2)
    cut = max(text.rfind("\n", 0, room + 1), text.rfind(" ", 0, room + 1))
    if cut < room // 2:  # no break near the end: cut inside the word
        cut = room
    return f"{text[:cut].rstrip()}\n\n{TRUNCATION_MARK}", True


def read_letter(
    data: bytes,
    ocr: OcrEngine | None,
    *,
    max_chars: int,
    deadline: Deadline | None = None,
) -> tuple[Letter, DocumentAudit]:
    """Audit and extract a letter in memory; returns the letter and the audit.

    Args:
        max_chars: The most letter text the chat can take (see `Agent.letter_room_chars`).
        deadline: The time allowed; checked before each page.

    Raises:
        LetterRejected: the file is not a readable PDF, is over the limits, or holds no
            readable text once the quarantined parts are removed.
        DeadlineExceeded: the deadline passed during the audit.
    """
    if len(data) > LETTER_MAX_BYTES:
        raise LetterRejected(f"The letter is larger than {LETTER_MAX_BYTES // (1024 * 1024)} MB.")
    limits = UploadLimits(max_bytes=LETTER_MAX_BYTES, max_pages=LETTER_MAX_PAGES)
    extraction = extract_pdf(data, LETTER_FILE_NAME, ocr, deadline, limits=limits)
    audit = extraction.audit
    if extraction.content is None:
        reason = audit.file_findings[0].message if audit.file_findings else "Rejected."
        raise LetterRejected(f"The letter could not be read: {reason}")
    content = extraction.content
    text = "\n\n".join(
        content.page_markdown(page)
        for page in range(1, content.page_count + 1)
        if content.elements.get(page)
    ).strip()
    if not text:
        raise LetterRejected("No readable text was found in the letter.")
    text, truncated = cut_text(text, max_chars)
    return Letter(text, content.page_count, truncated, letter_findings(audit)), audit
