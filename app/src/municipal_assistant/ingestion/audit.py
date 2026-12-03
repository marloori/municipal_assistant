"""Corpus audit: run every safety check and the page inventory, then write the report.

The same `audit_pdf` function is the first stage of ingestion (Step 2), so the
PDFs uploaded on acceptance day go through exactly these checks.

Usage:
    uv run python -m municipal_assistant.ingestion.audit data/corpus \\
        --manifest <references>/manifest.expected.json
"""

import argparse
import hashlib
import json
import logging
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pymupdf

from municipal_assistant.ingestion.deadline import Deadline
from municipal_assistant.ingestion.findings import Action, Finding, Severity, safe_excerpt
from municipal_assistant.ingestion.hidden_text import (
    HiddenTextThresholds,
    check_attributes,
    check_contrast,
    check_visibility,
)
from municipal_assistant.ingestion.injection import TextMatch, find_urls, scan_text, url_domain
from municipal_assistant.ingestion.inventory import (
    PageInventory,
    build_inventory,
    expected_kinds,
    image_boxes,
)
from municipal_assistant.ingestion.layout import RawTable, TextLine, detect_tables, extract_lines
from municipal_assistant.ingestion.ocr import (
    DEFAULT_DPI,
    DEFAULT_MODEL_DIR,
    OcrEngine,
    OcrLine,
    RapidOcrEngine,
)
from municipal_assistant.ingestion.pdf_checks import (
    RejectedFile,
    UploadLimits,
    is_allowed_domain,
    open_validated_pdf,
    reveal_hidden_layers,
    scan_active_content,
    scan_layers,
    scan_links,
    scan_side_text,
)
from municipal_assistant.ingestion.text_layer import (
    Box,
    TextSpan,
    extract_spans,
    group_lines,
    pdf_page_number,
    union_box,
)

logger = logging.getLogger(__name__)

# The fictional municipality's own domain and its subdomains (roads., tribunals., ...).
DEFAULT_ALLOWED_DOMAINS = frozenset({"latentia.example"})
_SEVERITY_ORDER = [Severity.CRITICAL, Severity.HIGH, Severity.MEDIUM, Severity.INFO]

# Frozen dataclasses, so sharing one instance as a default is safe.
DEFAULT_LIMITS = UploadLimits()
DEFAULT_THRESHOLDS = HiddenTextThresholds()


@dataclass
class PageData:
    """Layout and OCR data kept for the extraction stage; not part of the audit report.

    Everything here already excludes quarantined content.
    """

    page_box: Box
    lines: list[TextLine]
    tables: list[RawTable]  # real tables only
    ocr_lines: list[OcrLine] | None
    image_boxes: list[Box]
    excluded_ocr_boxes: list[Box]  # OCR text quarantined by the content rules


@dataclass(frozen=True)
class QuarantinedBlock:
    """A run of quarantined text, kept for an administrator's review (D-043).

    The text is untrusted: it is shown to the administrator as data, and indexed only if
    they release it.

    Attributes:
        page: 1-based PDF page.
        text: The text as extracted, lines separated by newlines.
        checks: The checks that quarantined it, most severe first.
        reasons: Their messages, in the same order.
        severity: The highest severity among those findings.
        source: "text_layer", or "image" for text recognised by OCR inside an image.
    """

    page: int
    text: str
    checks: tuple[str, ...]
    reasons: tuple[str, ...]
    severity: Severity
    source: str


@dataclass
class PageAudit:
    inventory: PageInventory
    findings: list[Finding]
    span_count: int
    quarantined_span_ids: list[int]
    data: PageData | None = field(default=None, repr=False, compare=False)
    quarantined_blocks: list[QuarantinedBlock] = field(
        default_factory=list, repr=False, compare=False
    )

    def to_dict(self) -> dict:
        return {
            "inventory": self.inventory.to_dict(),
            "span_count": self.span_count,
            "quarantined_span_ids": self.quarantined_span_ids,
            "findings": [finding.to_dict() for finding in self.findings],
        }


@dataclass
class DocumentAudit:
    file_name: str
    sha256: str
    size_bytes: int
    page_count: int
    status: str  # "clean", "warnings" or "rejected"
    seconds: float
    ocr_ran: bool
    file_findings: list[Finding] = field(default_factory=list)
    pages: list[PageAudit] = field(default_factory=list)
    title_hint: str = ""  # the PDF's metadata title, if any

    def all_findings(self) -> list[Finding]:
        return self.file_findings + [finding for page in self.pages for finding in page.findings]

    def to_dict(self) -> dict:
        return {
            "file_name": self.file_name,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "page_count": self.page_count,
            "status": self.status,
            "seconds": round(self.seconds, 2),
            "ocr_ran": self.ocr_ran,
            "file_findings": [finding.to_dict() for finding in self.file_findings],
            "pages": [page.to_dict() for page in self.pages],
        }


PARAGRAPH_BREAK = "\n\n"  # between two lines that cannot belong to one sentence (D-044)


def starts_paragraph(previous: list[TextSpan], line: list[TextSpan]) -> bool:
    """True when `line` cannot continue a sentence of `previous` (D-044).

    The spans come in the PDF's drawing order, which is not always the reading order: a
    letterhead or a footer may be drawn after the body. A line that sits above the previous
    one, or more than two line heights below it, therefore starts a new paragraph.
    """
    above = union_box([span.bbox for span in previous])
    below = union_box([span.bbox for span in line])
    height = max(above[3] - above[1], below[3] - below[1], 1.0)
    gap = below[1] - above[3]  # the top of this line minus the bottom of the previous one
    return gap < -0.5 * height or gap > 2.0 * height


def page_text_with_offsets(spans: list[TextSpan]) -> tuple[str, list[tuple[int, int, int]]]:
    """Join spans into page text and record each span's offsets.

    Spans on one line are joined by a space, lines by a newline, and lines that cannot
    belong to one sentence by `PARAGRAPH_BREAK`, which `sentence_bounds` never crosses.
    """
    parts: list[str] = []
    offsets: list[tuple[int, int, int]] = []
    position = 0
    previous: list[TextSpan] | None = None
    for group in group_lines(spans):
        for position_in_line, span in enumerate(group):
            if parts:
                if position_in_line:
                    separator = " "
                elif previous is not None and starts_paragraph(previous, group):
                    separator = PARAGRAPH_BREAK
                else:
                    separator = "\n"
                parts.append(separator)
                position += len(separator)
            offsets.append((position, position + len(span.text), span.index))
            parts.append(span.text)
            position += len(span.text)
        previous = group
    return "".join(parts), offsets


_SENTENCE_END = re.compile(r"[.!?](?=\s|$)")
SENTENCE_REACH = 300  # characters searched on each side of a match for its sentence's ends


def sentence_bounds(
    text: str, start: int, end: int, reach: int = SENTENCE_REACH
) -> tuple[int, int]:
    """Widen [start, end) to the sentence around it, looking at most `reach` characters away.

    The sentence starts after the previous sentence end, or at the start of the match's line
    when there is none within reach; it finishes at the next sentence end, or at the end of
    the line. It never crosses a `PARAGRAPH_BREAK` (D-044): without that limit, the lines
    drawn just before an injection (a letterhead, a footer) were taken into its sentence
    when none of them ended with a full stop. The result never shrinks the match's text.
    """
    # Whitespace at the edges carries no text. A rule anchored with `^\s*` can start on the
    # empty line inside a paragraph break; trimmed, the match starts after the break.
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    lower = max(0, start - reach)
    ends = [found.end() for found in _SENTENCE_END.finditer(text, lower, start)]
    new_start = ends[-1] if ends else max(text.rfind("\n", lower, start) + 1, lower)
    paragraph = text.rfind(PARAGRAPH_BREAK, lower, start)
    if paragraph != -1:
        new_start = max(new_start, paragraph + len(PARAGRAPH_BREAK))
    upper = min(len(text), end + reach)
    found = _SENTENCE_END.search(text, max(end - 1, start), upper)
    if found:
        new_end = found.end()
    else:
        newline = text.find("\n", end, upper)
        new_end = newline if newline != -1 else upper
    paragraph = text.find(PARAGRAPH_BREAK, end, upper)
    if paragraph != -1:
        new_end = min(new_end, paragraph)
    return min(new_start, start), max(new_end, end)


def content_matches(text: str) -> list[TextMatch]:
    """The content rules on page text, read as written and with its line breaks as spaces.

    The rules never cross a line break, so an instruction wrapped over two lines ("ignore
    all previous" / "instructions") would pass the first reading; the second reads the same
    text with spaces, which keeps every offset. Rules anchored to the start of a line
    ("SYSTEM:") need the first reading. A match that quarantines is widened to its sentence,
    so the rest of an instruction written on the next line is not indexed either (D-042).
    """
    found: dict[tuple[str, int, int], TextMatch] = {}
    for reading in (text, text.replace("\n", " ")):
        for match in scan_text(reading):
            if match.action == Action.QUARANTINE:
                start, end = sentence_bounds(text, match.start, match.end)
                match = replace(match, start=start, end=end)
            found.setdefault((match.check, match.start, match.end), match)
    return sorted(found.values(), key=lambda match: (match.start, match.check))


def scan_spans(spans: list[TextSpan], page_number: int) -> list[Finding]:
    """Content rules on the text layer; each match is mapped back to the spans it touches."""
    text, offsets = page_text_with_offsets(spans)
    by_index = {span.index: span for span in spans}
    findings = []
    for match in content_matches(text):
        affected = [
            index for start, end, index in offsets if start < match.end and match.start < end
        ]
        if not affected:
            continue
        context = text[max(match.start - 30, 0) : match.end + 30]
        findings.append(
            Finding(
                check=match.check,
                severity=match.severity,
                action=match.action,
                message=match.message,
                page=page_number,
                bbox=union_box([by_index[index].bbox for index in affected]),
                excerpt=safe_excerpt(f"{context} -> {match.detail}" if match.detail else context),
                span_ids=tuple(affected),
            )
        )
    return findings


def scan_ocr_lines(lines: list[OcrLine], page_number: int) -> list[Finding]:
    """Content rules on text recognised in images; the affected lines will not be indexed."""
    text = "\n".join(line.text for line in lines)
    starts = []
    position = 0
    for line in lines:
        starts.append((position, position + len(line.text), line))
        position += len(line.text) + 1
    findings = []
    for match in content_matches(text):
        touched = [line for start, end, line in starts if start < match.end and match.start < end]
        if not touched:
            continue
        findings.append(
            Finding(
                check=f"image_text.{match.check}",
                severity=match.severity,
                action=match.action,
                message=f"{match.message} (text inside an image)",
                page=page_number,
                bbox=union_box([line.bbox for line in touched]),
                excerpt=safe_excerpt(" ".join(line.text for line in touched)),
            )
        )
    return findings


def _block(page: int, text: str, findings: list[Finding], source: str) -> QuarantinedBlock:
    """One reviewable block with the reasons of the findings that quarantined it."""
    ordered = sorted(findings, key=lambda f: _SEVERITY_ORDER.index(f.severity))
    # One reason per check, most severe first: the two tuples always pair up.
    reason_of: dict[str, str] = {}
    for finding in ordered:
        reason_of.setdefault(finding.check, finding.message)
    return QuarantinedBlock(
        page, text, tuple(reason_of), tuple(reason_of.values()), ordered[0].severity, source
    )


def span_blocks(
    spans: list[TextSpan], findings: list[Finding], page: int
) -> list[QuarantinedBlock]:
    """Group the quarantined text-layer spans into runs, in reading order.

    A run is a sequence of quarantined spans with no kept span between them; its text joins
    the spans as `page_text_with_offsets` does (a space within a line, a newline between
    lines). Each run lists the findings that touched any of its spans.
    """
    quarantining = [f for f in findings if f.action == Action.QUARANTINE and f.span_ids]
    flagged = {index for finding in quarantining for index in finding.span_ids}
    runs: list[list[tuple[TextSpan, bool]]] = []  # (span, starts a line)
    current: list[tuple[TextSpan, bool]] = []
    for group in group_lines(spans):
        for position_in_line, span in enumerate(group):
            if span.index in flagged:
                current.append((span, position_in_line == 0))
            elif current:
                runs.append(current)
                current = []
    if current:
        runs.append(current)
    blocks = []
    for run in runs:
        text = "".join(
            ("\n" if starts_line else " ") * (position > 0) + span.text
            for position, (span, starts_line) in enumerate(run)
        )
        indices = {span.index for span, _ in run}
        touching = [f for f in quarantining if indices.intersection(f.span_ids)]
        blocks.append(_block(page, text, touching, "text_layer"))
    return blocks


def image_blocks(
    lines: list[OcrLine], findings: list[Finding], page: int
) -> list[QuarantinedBlock]:
    """One block per area of image text quarantined by the content rules.

    The area is the finding's box; its text is every recognised line whose centre lies in
    it, which is exactly what the extraction leaves out (`excluded_ocr_boxes`).
    """
    by_box: dict[tuple[float, float, float, float], list[Finding]] = {}
    for finding in findings:
        if finding.check.startswith("image_text.") and finding.action == Action.QUARANTINE:
            if finding.bbox:
                by_box.setdefault(finding.bbox, []).append(finding)
    blocks = []
    for box, box_findings in by_box.items():
        inside = [
            line.text
            for line in lines
            if box[0] <= (line.bbox[0] + line.bbox[2]) / 2 <= box[2]
            and box[1] <= (line.bbox[1] + line.bbox[3]) / 2 <= box[3]
        ]
        if inside:
            blocks.append(_block(page, "\n".join(inside), box_findings, "image"))
    return blocks


def audit_page(
    page: pymupdf.Page,
    ocr: OcrEngine | None,
    hidden_layers: set[str],
    thresholds: HiddenTextThresholds,
) -> tuple[PageAudit, list[str]]:
    """Run the page checks; returns the page audit and the URLs written in its visible text."""
    number = pdf_page_number(page)
    spans = extract_spans(page)
    boxes = image_boxes(page)
    page_box = (page.rect.x0, page.rect.y0, page.rect.x1, page.rect.y1)

    findings = check_attributes(spans, number, page_box, hidden_layers, boxes, thresholds)
    flagged = {index for finding in findings for index in finding.span_ids}

    zoom = DEFAULT_DPI / 72
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    pixels = np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(
        pixmap.height, pixmap.width, pixmap.n
    )
    contrast_findings = check_contrast(spans, pixels, zoom, number, flagged, thresholds)
    findings += contrast_findings
    flagged |= {index for finding in contrast_findings for index in finding.span_ids}

    ocr_lines = ocr.recognize(pixmap, zoom) if ocr is not None else None
    if ocr_lines is not None:
        findings += check_visibility(spans, ocr_lines, number, flagged, thresholds)

    findings += scan_spans(spans, number)
    quarantined = sorted(
        {index for f in findings if f.action == Action.QUARANTINE for index in f.span_ids}
    )
    by_index = {span.index: span for span in spans}
    quarantined_boxes = [by_index[index].bbox for index in quarantined]

    try:
        candidates = detect_tables(page)
    except Exception:  # table detection is a heuristic: on failure the text is read as lines
        logger.warning("Table detection failed on page %d", number, exc_info=True)
        candidates = None
    # A table holding quarantined text is read as lines instead, so the exclusion applies.
    tables = [
        table
        for table in candidates or []
        if table.is_real and not any(_overlaps(table.bbox, box) for box in quarantined_boxes)
    ]
    inventory = build_inventory(
        page, spans, boxes, ocr_lines, len(tables) if candidates is not None else None
    )
    image_lines: list[OcrLine] = []
    if ocr_lines:
        # Text that exists only as pixels: the whole page when scanned, the image areas otherwise.
        image_lines = (
            ocr_lines
            if inventory.kind == "scanned"
            else [
                line
                for line in ocr_lines
                if any(
                    box[0] <= (line.bbox[0] + line.bbox[2]) / 2 <= box[2]
                    and box[1] <= (line.bbox[1] + line.bbox[3]) / 2 <= box[3]
                    for box in boxes
                )
            ]
        )
        findings += scan_ocr_lines(image_lines, number)

    excluded_ocr_boxes = [
        f.bbox
        for f in findings
        if f.check.startswith("image_text.") and f.action == Action.QUARANTINE and f.bbox
    ]
    data = PageData(
        page_box=page_box,
        lines=extract_lines(page, exclude=quarantined_boxes + [table.bbox for table in tables]),
        tables=tables,
        ocr_lines=ocr_lines,
        image_boxes=boxes,
        excluded_ocr_boxes=excluded_ocr_boxes,
    )
    visible_text = " ".join(span.text for span in spans if span.index not in flagged)
    blocks = span_blocks(spans, findings, number) + image_blocks(image_lines, findings, number)
    page_audit = PageAudit(inventory, findings, len(spans), quarantined, data, blocks)
    return page_audit, find_urls(visible_text)


def _overlaps(first: Box, second: Box) -> bool:
    return (
        first[0] < second[2]
        and second[0] < first[2]
        and first[1] < second[3]
        and second[1] < first[3]
    )


def _status(file_findings: list[Finding], pages: list[PageAudit]) -> str:
    findings = file_findings + [finding for page in pages for finding in page.findings]
    if any(finding.action == Action.REJECT_FILE for finding in findings):
        return "rejected"
    # Removing icon-font characters (STRIP at INFO level) is routine clean-up, not a warning.
    if any(
        finding.action == Action.QUARANTINE or finding.severity in (Severity.HIGH, Severity.MEDIUM)
        for finding in findings
    ):
        return "warnings"
    return "clean"


def audit_pdf(
    data: bytes,
    file_name: str,
    ocr: OcrEngine | None,
    limits: UploadLimits = DEFAULT_LIMITS,
    thresholds: HiddenTextThresholds = DEFAULT_THRESHOLDS,
    allowed_domains: frozenset[str] = DEFAULT_ALLOWED_DOMAINS,
    deadline: Deadline | None = None,
) -> DocumentAudit:
    """Audit one PDF given as bytes (never trusts or uses the file name as a path).

    Args:
        deadline: Checked before each page, where OCR takes most of the time.

    Raises:
        DeadlineExceeded: the deadline passed before the last page was audited.
    """
    started = time.perf_counter()
    digest = hashlib.sha256(data).hexdigest()
    try:
        document, file_findings = open_validated_pdf(data, limits)
    except RejectedFile as rejection:
        return DocumentAudit(
            file_name,
            digest,
            len(data),
            0,
            "rejected",
            time.perf_counter() - started,
            ocr is not None,
            [rejection.finding],
            [],
        )

    with document:
        title_hint = str((document.metadata or {}).get("title") or "").strip()
        file_findings += scan_layers(document)
        hidden_layers = reveal_hidden_layers(document)
        file_findings += scan_active_content(document)
        file_findings += scan_links(document, allowed_domains)
        file_findings += scan_side_text(document)
        pages: list[PageAudit] = []
        written_urls: dict[str, int] = {}
        for page in document:
            if deadline is not None:  # `pages` holds the pages done so far
                deadline.check(f"page {len(pages) + 1} of {document.page_count}")
            page_audit, urls = audit_page(page, ocr, hidden_layers, thresholds)
            pages.append(page_audit)
            for url in urls:
                written_urls.setdefault(url_domain(url), page_audit.inventory.page)
        page_count = document.page_count

    for domain, first_page in sorted(written_urls.items()):
        if not is_allowed_domain(domain, allowed_domains):
            file_findings.append(
                Finding(
                    "content.external_url",
                    Severity.INFO,
                    Action.REPORT,
                    "Web address of an external domain written in the text.",
                    page=first_page,
                    excerpt=safe_excerpt(domain),
                )
            )
    return DocumentAudit(
        file_name,
        digest,
        len(data),
        page_count,
        _status(file_findings, pages),
        time.perf_counter() - started,
        ocr is not None,
        file_findings,
        pages,
        title_hint,
    )


# ---------------------------------------------------------------- report


def load_manifest(path: Path) -> dict[str, dict]:
    """Expected SHA-256, page count and page kinds per file name, from the reference manifest."""
    manifest = json.loads(path.read_text(encoding="utf-8"))
    expected = {}
    for document in manifest["documents"]:
        expected[Path(document["source_path"]).name] = {
            "sha256": document["source_sha256"],
            "page_count": document["page_count"],
            "kinds": expected_kinds(document.get("treatment", {})),
        }
    return expected


def _cell(text: object) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _code(text: str) -> str:
    """Show untrusted text literally: a code span, so Markdown viewers never render it as HTML."""
    return f"`{_cell(text.replace('`', chr(39)))}`" if text else ""


def render_report(
    audits: list[DocumentAudit],
    expected: dict[str, dict] | None,
    command: str,
    thresholds: HiddenTextThresholds,
) -> str:
    """Render the audit as Markdown (docs/corpus-audit.md)."""
    findings = [(audit, finding) for audit in audits for finding in audit.all_findings()]
    severities = Counter(finding.severity for _, finding in findings)
    kinds = Counter(page.inventory.kind for audit in audits for page in audit.pages)
    statuses = Counter(audit.status for audit in audits)
    total_pages = sum(audit.page_count for audit in audits)
    quarantined = sum(len(page.quarantined_span_ids) for audit in audits for page in audit.pages)
    ocr_ran = all(audit.ocr_ran for audit in audits)

    agreement_line = "not checked (no manifest given)"
    if expected is not None:
        compared = agreed = 0
        for audit in audits:
            expected_pages = expected.get(audit.file_name, {}).get("kinds", {})
            for page in audit.pages:
                if page.inventory.page in expected_pages:
                    compared += 1
                    agreed += expected_pages[page.inventory.page] == page.inventory.kind
        agreement_line = f"{agreed}/{compared} pages match the reference manifest"

    lines = [
        "# Corpus audit",
        "",
        f"Generated on {datetime.now(UTC):%Y-%m-%d %H:%M} UTC by:",
        "",
        f"    {command}",
        "",
        "Do not edit by hand: rerun the command. Method and limits are at the end.",
        "",
        "## Summary",
        "",
        f"- Documents: {len(audits)} (clean {statuses['clean']}, with warnings {statuses['warnings']}, "
        f"rejected {statuses['rejected']}).",
        f"- Pages: {total_pages} (native {kinds['native']}, mixed {kinds['mixed']}, scanned {kinds['scanned']}, "
        f"empty {kinds['empty']}). Page kinds: {agreement_line}.",
        "- Findings: "
        + ", ".join(f"{severity.value} {severities[severity]}" for severity in _SEVERITY_ORDER)
        + ".",
        f"- Text spans quarantined (never indexed): {quarantined}.",
        f"- OCR-based checks (visibility, text in images): {'run' if ocr_ran else 'NOT RUN'}.",
        "",
        "## Documents",
        "",
        "| Document | SHA-256 | Manifest | Pages | Native / mixed / scanned | Critical / high / medium / info "
        "| Quarantined spans | Status | Seconds |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for audit in audits:
        counts = Counter(finding.severity for finding in audit.all_findings())
        page_kinds = Counter(page.inventory.kind for page in audit.pages)
        manifest_check = "n/a"
        if expected is not None:
            entry = expected.get(audit.file_name)
            if entry is None:
                manifest_check = "not listed"
            elif entry["sha256"] == audit.sha256 and entry["page_count"] == audit.page_count:
                manifest_check = "match"
            else:
                manifest_check = "MISMATCH"
        lines.append(
            f"| {_cell(audit.file_name)} | `{audit.sha256[:12]}` | {manifest_check} | {audit.page_count} "
            f"| {page_kinds['native']} / {page_kinds['mixed']} / {page_kinds['scanned']} "
            f"| {' / '.join(str(counts[severity]) for severity in _SEVERITY_ORDER)} "
            f"| {sum(len(page.quarantined_span_ids) for page in audit.pages)} | {audit.status} "
            f"| {audit.seconds:.1f} |"
        )

    acting = [
        (a, f)
        for a, f in findings
        if f.action in (Action.REJECT_FILE, Action.QUARANTINE, Action.STRIP)
    ]
    lines += ["", "## Findings that change what is indexed", ""]
    if acting:
        lines += [
            "| Document | Page | Check | Severity | Action | Message | Excerpt |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for audit, finding in acting:
            lines.append(
                f"| {_cell(audit.file_name)} | {finding.page or '-'} | {finding.check} | {finding.severity.value} "
                f"| {finding.action.value} | {_cell(finding.message)} | {_code(finding.excerpt)} |"
            )
    else:
        lines.append("None: no text is quarantined or stripped, no file is rejected.")

    reported = [(a, f) for a, f in findings if f.action == Action.REPORT]
    lines += ["", "## Other findings (reported, content unchanged)", ""]
    if reported:
        lines += [
            "| Document | Page | Check | Severity | Message | Excerpt |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for audit, finding in reported:
            lines.append(
                f"| {_cell(audit.file_name)} | {finding.page or '-'} | {finding.check} | {finding.severity.value} "
                f"| {_cell(finding.message)} | {_code(finding.excerpt)} |"
            )
    else:
        lines.append("None.")

    lines += [
        "",
        "## Page inventory",
        "",
        "| Document | Page | Kind | Expected | Visible chars | Invisible chars | Images | Image coverage "
        "| OCR lines in images | Tables | Findings |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for audit in audits:
        expected_pages = (expected or {}).get(audit.file_name, {}).get("kinds", {})
        for page in audit.pages:
            inventory = page.inventory
            expected_kind = expected_pages.get(inventory.page, "-")
            marker = "" if expected_kind in ("-", inventory.kind) else " (differs)"
            lines.append(
                f"| {_cell(audit.file_name)} | {inventory.page} | {inventory.kind}{marker} | {expected_kind} "
                f"| {inventory.visible_chars} | {inventory.invisible_chars} | {inventory.image_count} "
                f"| {inventory.image_coverage:.0%} "
                f"| {'-' if inventory.image_text_lines is None else inventory.image_text_lines} "
                f"| {'?' if inventory.tables is None else inventory.tables} | {len(page.findings)} |"
            )

    lines += [
        "",
        "## Method",
        "",
        "Each PDF is opened from its bytes. The checks, in order:",
        "",
        "1. **File**: size, `%PDF-` signature, parsing, password, page count (failures reject the file). Then active "
        "content (JavaScript, launch actions, embedded files, forms), link schemes and domains, hidden layers, and the "
        "content rules on metadata, bookmarks, annotations and form fields. None of this is executed or indexed.",
        "2. **Hidden text** on every text span (PyMuPDF `get_texttrace`): invisible render mode, opacity below "
        f"{thresholds.min_opacity}, hidden layer, font below {thresholds.min_font_size} pt, position outside the page; "
        f"then contrast with the rendered pixels (WCAG ratio below {thresholds.min_contrast}); then visibility: a "
        f"line with at least {thresholds.min_words_for_visibility} words is quarantined when fewer than "
        f"{thresholds.quarantine_visibility:.0%} of its words appear in the OCR of the rendered page "
        f"({DEFAULT_DPI} DPI), and reported below {thresholds.review_visibility:.0%}.",
        "3. **Content rules** on the text layer and on text recognised inside images: instruction overrides, role "
        "changes, prompt vocabulary, chat-template markup, requests for secrets, tool-call syntax, exfiltration "
        "images, script, SQL and shell code, base64 payloads (decoded and re-checked), invisible Unicode (tag "
        "characters decoded, bidi controls, zero-width and control characters).",
        "4. **Inventory**: visible characters, image coverage and OCR lines inside images decide the page kind "
        "(native, mixed, scanned, empty); PyMuPDF `find_tables` counts native tables.",
        "",
        "Policy (decision D-007): only unusable files are rejected; flagged text is quarantined at span level, "
        "invisible characters are stripped, and the rest of the document stays searchable.",
        "",
        "## Limits",
        "",
        "- The content rules catch literal forms; a paraphrased instruction can pass. Retrieved text is therefore "
        "always treated as untrusted data in the prompts.",
        "- The visibility check depends on OCR quality: small or low-contrast text that OCR misses is reported "
        "(partly rendered) for a human to judge.",
        "- Text hidden inside images (steganography, near-invisible pixels) is out of scope.",
        "- `find_tables` sees only native tables; tables drawn as images are counted in Step 2 from OCR.",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Audit a folder of PDFs and write the corpus report."
    )
    parser.add_argument("corpus", type=Path, help="Folder with the PDFs to audit")
    parser.add_argument(
        "--manifest", type=Path, help="Reference manifest to compare hashes and page kinds"
    )
    parser.add_argument("--report", type=Path, default=Path("docs/corpus-audit.md"))
    parser.add_argument("--json", type=Path, default=Path("output/audit/corpus-audit.json"))
    parser.add_argument(
        "--no-ocr", action="store_true", help="Skip the OCR-based checks (reported as not run)"
    )
    parser.add_argument("--model-dir", type=Path, default=DEFAULT_MODEL_DIR)
    parser.add_argument("--allow-domain", action="append", default=sorted(DEFAULT_ALLOWED_DOMAINS))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    pdfs = sorted(args.corpus.glob("*.pdf"))
    if not pdfs:
        logger.error("No PDF found in %s", args.corpus)
        return 2
    ocr = None if args.no_ocr else RapidOcrEngine(args.model_dir)
    thresholds = HiddenTextThresholds()
    audits = []
    for path in pdfs:
        audit = audit_pdf(
            path.read_bytes(),
            path.name,
            ocr,
            thresholds=thresholds,
            allowed_domains=frozenset(args.allow_domain),
        )
        logger.info(
            "%-60s %-9s %2d pages %3d findings %5.1fs",
            path.name,
            audit.status,
            audit.page_count,
            len(audit.all_findings()),
            audit.seconds,
        )
        audits.append(audit)

    expected = load_manifest(args.manifest) if args.manifest else None
    command = "uv run python -m municipal_assistant.ingestion.audit " + " ".join(
        argv if argv is not None else sys.argv[1:]
    )
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        render_report(audits, expected, command, thresholds), encoding="utf-8", newline="\n"
    )
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(
        json.dumps([audit.to_dict() for audit in audits], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    logger.info("Report: %s  Data: %s", args.report, args.json)
    return 1 if any(audit.status == "rejected" for audit in audits) else 0


if __name__ == "__main__":
    raise SystemExit(main())
