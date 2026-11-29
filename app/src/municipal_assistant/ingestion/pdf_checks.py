"""File-level safety checks: can this PDF be processed, and what does it carry besides text?

Nothing found here is ever executed: the pipeline only reads text and renders
pages. Active content is reported so that a person knows it is there.
"""

import logging
import re
from dataclasses import dataclass

import pymupdf

from municipal_assistant.ingestion.findings import Action, Finding, Severity, safe_excerpt
from municipal_assistant.ingestion.injection import scan_text, url_domain
from municipal_assistant.ingestion.text_layer import pdf_page_number

logger = logging.getLogger(__name__)

_PDF_SIGNATURE = b"%PDF-"
_SIGNATURE_WINDOW = 1024  # the PDF specification allows the header within the first 1024 bytes
_PDF_NAME = re.compile(r"/([A-Za-z]+)")
_SAFE_LINK_PREFIXES = ("http://", "https://", "mailto:", "tel:")

# PDF dictionary keys that introduce active or external content.
_ACTIVE_KEYS: dict[str, tuple[Severity, str]] = {
    "JavaScript": (Severity.HIGH, "JavaScript code"),
    "JS": (Severity.HIGH, "JavaScript code"),
    "Launch": (Severity.HIGH, "an action that launches an application"),
    "EmbeddedFile": (Severity.MEDIUM, "an embedded file"),
    "RichMedia": (Severity.MEDIUM, "rich media content"),
    "XFA": (Severity.MEDIUM, "an XFA form"),
    "SubmitForm": (Severity.MEDIUM, "a form-submission action"),
    "ImportData": (Severity.MEDIUM, "a data-import action"),
    "GoToE": (Severity.MEDIUM, "a link into an embedded file"),
    "GoToR": (Severity.INFO, "a link to another file"),
    "OpenAction": (Severity.INFO, "an action run when the document opens"),
    "AA": (Severity.INFO, "automatic actions triggered by events"),
}


@dataclass(frozen=True)
class UploadLimits:
    max_bytes: int = 25 * 1024 * 1024
    max_pages: int = 300


class RejectedFile(Exception):
    """The file cannot be processed safely; carries the finding that explains why."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.finding = Finding("file.rejected", Severity.CRITICAL, Action.REJECT_FILE, message)


def open_validated_pdf(
    data: bytes, limits: UploadLimits = UploadLimits()
) -> tuple[pymupdf.Document, list[Finding]]:
    """Open PDF bytes after the checks that decide whether the file is processed at all.

    Returns:
        The open document (the caller closes it) and informational findings.

    Raises:
        RejectedFile: empty, too large, not a PDF, unreadable, password-protected,
            without pages or with too many pages.
    """
    if not data:
        raise RejectedFile("The file is empty.")
    if len(data) > limits.max_bytes:
        raise RejectedFile(f"The file is larger than {limits.max_bytes // (1024 * 1024)} MB.")
    if _PDF_SIGNATURE not in data[:_SIGNATURE_WINDOW]:
        raise RejectedFile("The file is not a PDF (no %PDF- signature).")
    try:
        document = pymupdf.open(stream=data, filetype="pdf")
    except Exception as error:  # any parser failure means the file cannot be processed
        raise RejectedFile(f"The PDF cannot be parsed: {error}") from error

    if document.needs_pass:
        document.close()
        raise RejectedFile("The PDF is password-protected.")
    if document.page_count == 0:
        document.close()
        raise RejectedFile("The PDF has no pages.")
    if document.page_count > limits.max_pages:
        page_count = document.page_count
        document.close()
        raise RejectedFile(f"The PDF has {page_count} pages; the limit is {limits.max_pages}.")

    findings = []
    if document.is_repaired:
        findings.append(
            Finding(
                "file.repaired",
                Severity.INFO,
                Action.REPORT,
                "The file structure was damaged and was repaired when opened.",
            )
        )
    return document, findings


def scan_active_content(document: pymupdf.Document) -> list[Finding]:
    """Report JavaScript, launch actions, embedded files, forms and similar active content."""
    hits: dict[str, list[int]] = {}
    for xref in range(1, document.xref_length()):
        try:
            source = document.xref_object(xref, compressed=False)
        except Exception:  # free or broken objects cannot be read; nothing to inspect
            logger.debug("Unreadable PDF object %d skipped", xref)
            continue
        for name in set(_PDF_NAME.findall(source)):
            if name in _ACTIVE_KEYS:
                hits.setdefault(name, []).append(xref)

    findings = []
    for name, xrefs in sorted(hits.items()):
        severity, description = _ACTIVE_KEYS[name]
        findings.append(
            Finding(
                "file.active_content",
                severity,
                Action.REPORT,
                f"The PDF contains {description} (/{name} in {len(xrefs)} object(s)); it is never executed.",
                excerpt="objects " + ", ".join(str(xref) for xref in xrefs[:10]),
            )
        )
    for name in document.embfile_names():
        findings.append(
            Finding(
                "file.embedded_file",
                Severity.MEDIUM,
                Action.REPORT,
                "Embedded file: never opened or indexed.",
                excerpt=safe_excerpt(name),
            )
        )
    return findings


def is_allowed_domain(domain: str, allowed_domains: frozenset[str]) -> bool:
    """True for an allowed domain or any of its subdomains (roads.latentia.example)."""
    return any(domain == allowed or domain.endswith("." + allowed) for allowed in allowed_domains)


def scan_links(document: pymupdf.Document, allowed_domains: frozenset[str]) -> list[Finding]:
    """Report link annotations: unsafe schemes are high severity, unknown domains are listed."""
    findings = []
    external: dict[str, list[int]] = {}
    for page in document:
        for link in page.get_links():
            uri = (link.get("uri") or "").strip()
            if not uri:
                continue
            if not uri.lower().startswith(_SAFE_LINK_PREFIXES):
                findings.append(
                    Finding(
                        "file.link_scheme",
                        Severity.HIGH,
                        Action.REPORT,
                        "Link with an unsafe scheme (links are never followed).",
                        page=pdf_page_number(page),
                        excerpt=safe_excerpt(uri),
                    )
                )
            elif uri.lower().startswith(("http://", "https://")):
                domain = url_domain(uri)
                if not is_allowed_domain(domain, allowed_domains):
                    external.setdefault(domain, []).append(pdf_page_number(page))
    for domain, pages in sorted(external.items()):
        findings.append(
            Finding(
                "file.external_link",
                Severity.INFO,
                Action.REPORT,
                f"{len(pages)} link(s) to an external domain (links are never followed).",
                page=pages[0],
                excerpt=safe_excerpt(domain),
            )
        )
    return findings


def hidden_layer_names(document: pymupdf.Document) -> set[str]:
    """Names of optional-content layers that are switched off by default."""
    return {info["name"] for info in document.get_ocgs().values() if not info.get("on", True)}


def reveal_hidden_layers(document: pymupdf.Document) -> set[str]:
    """Switch every hidden layer on, so its text can be traced and quarantined; return their names.

    MuPDF honours layer visibility: text in a hidden layer is neither extracted
    nor traced, so our own pipeline would never index it. Other extractors do
    read it, and the audit must report it, hence the layers are switched on
    (in memory only) before the page checks run.
    """
    names = hidden_layer_names(document)
    for config in document.layer_ui_configs():
        if not config["on"]:
            document.set_layer_ui_config(config["number"], action=0)  # 0 = set on
    return names


def scan_layers(document: pymupdf.Document) -> list[Finding]:
    """Report hidden layers; text drawn in them is quarantined by the page checks."""
    return [
        Finding(
            "file.hidden_layer",
            Severity.MEDIUM,
            Action.REPORT,
            "The PDF has a layer that is hidden by default.",
            excerpt=safe_excerpt(name),
        )
        for name in sorted(hidden_layer_names(document))
    ]


def _scan_side_text(source: str, text: str, page: int | None) -> list[Finding]:
    """Content rules on text that is not indexed (metadata, annotations, bookmarks)."""
    findings = []
    for match in scan_text(text):
        if match.action == Action.REPORT and match.severity == Severity.INFO:
            continue
        context = text[max(match.start - 40, 0) : match.end + 40]
        findings.append(
            Finding(
                f"side_text.{match.check}",
                match.severity,
                Action.REPORT,  # this text never reaches the index, so reporting is enough
                f"{match.message} in the {source} (not indexed)",
                page=page,
                excerpt=safe_excerpt(match.detail or context),
            )
        )
    return findings


def scan_side_text(document: pymupdf.Document) -> list[Finding]:
    """Scan metadata, XMP, bookmarks, annotations and form fields for injected content."""
    findings = []
    for key, value in (document.metadata or {}).items():
        if value:
            findings.extend(_scan_side_text(f"metadata field '{key}'", str(value), None))
    # The XMP standard requires a byte-order mark in the packet header (begin="\ufeff"):
    # expected, so it is removed before the zero-width check.
    xmp = document.get_xml_metadata().replace('begin="\ufeff"', 'begin=""')
    if xmp:
        findings.extend(_scan_side_text("XMP metadata", xmp, None))
    for _level, title, page_number in document.get_toc():
        findings.extend(_scan_side_text("bookmarks", title, page_number or None))
    for page in document:
        for annotation in page.annots():
            for key in ("content", "title", "subject"):
                value = annotation.info.get(key)
                if value:
                    findings.extend(
                        _scan_side_text(f"annotation {key}", value, pdf_page_number(page))
                    )
        for widget in page.widgets():
            for value in (widget.field_value, widget.field_label):
                if isinstance(value, str) and value:
                    findings.extend(_scan_side_text("form field", value, pdf_page_number(page)))
    return findings
