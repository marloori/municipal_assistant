"""Detection of text that an extractor reads but a person cannot see.

Three independent signals:

1. Rendering attributes: invisible render mode, near-zero opacity, a hidden
   optional-content layer, a tiny font, a position outside the page.
2. Contrast: the text colour compared with the pixels actually rendered under
   it (catches white on white, black on black, light grey on white).
3. Visibility: the words of each text line compared with an OCR of the
   rendered page. Words the OCR cannot see are hidden by definition, whatever
   the technique (covered by a shape, clipped, ...). This is the catch-all.
"""

import math
import re
from dataclasses import dataclass
from difflib import SequenceMatcher

import numpy as np

from municipal_assistant.ingestion.findings import Action, Finding, Severity, safe_excerpt
from municipal_assistant.ingestion.ocr import OcrLine
from municipal_assistant.ingestion.text_layer import (
    Box,
    TextSpan,
    group_lines,
    union_box,
    vertical_overlap,
)

_WORD = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class HiddenTextThresholds:
    """Tunable limits; defaults calibrated on the corpus audit (docs/corpus-audit.md)."""

    min_font_size: float = 3.0  # points; real footnotes are around 6 pt
    min_opacity: float = 0.1
    colour_tolerance: float = 0.02  # RGB distance (0..1) for "same colour as the text"
    min_contrast: float = 1.3  # WCAG contrast ratio; 1.0 means identical colours
    quarantine_visibility: float = 0.2  # share of a line's words seen by OCR
    review_visibility: float = 0.5
    min_words_for_visibility: int = 4
    image_overlap_for_ocr_layer: float = 0.8


def _intersects(first: Box, second: Box) -> bool:
    return (
        first[0] < second[2]
        and second[0] < first[2]
        and first[1] < second[3]
        and second[1] < first[3]
    )


def _overlap_share(box: Box, others: list[Box]) -> float:
    """Share of `box` covered by the largest overlap with any of `others` (0..1)."""
    area = max((box[2] - box[0]) * (box[3] - box[1]), 1e-6)
    best = 0.0
    for other in others:
        width = max(0.0, min(box[2], other[2]) - max(box[0], other[0]))
        height = max(0.0, min(box[3], other[3]) - max(box[1], other[1]))
        best = max(best, width * height / area)
    return best


def _merge(findings: list[Finding]) -> list[Finding]:
    """Merge findings of the same check on consecutive spans into one, for a readable report."""
    merged: list[Finding] = []
    for finding in findings:
        previous = merged[-1] if merged else None
        if (
            previous is not None
            and previous.check == finding.check
            and previous.span_ids
            and finding.span_ids
            and finding.span_ids[0] == previous.span_ids[-1] + 1
            and previous.bbox is not None
            and finding.bbox is not None
        ):
            merged[-1] = Finding(
                check=previous.check,
                severity=previous.severity,
                action=previous.action,
                message=previous.message,
                page=previous.page,
                bbox=union_box([previous.bbox, finding.bbox]),
                excerpt=safe_excerpt(previous.excerpt + " " + finding.excerpt),
                span_ids=previous.span_ids + finding.span_ids,
            )
        else:
            merged.append(finding)
    return merged


def check_attributes(
    spans: list[TextSpan],
    page_number: int,
    page_box: Box,
    hidden_layers: set[str],
    image_boxes: list[Box],
    thresholds: HiddenTextThresholds = HiddenTextThresholds(),
) -> list[Finding]:
    """Flag spans whose rendering attributes make them invisible."""
    findings = []
    for span in spans:
        severity = Severity.HIGH
        if span.is_invisible_mode:
            check = "hidden_text.invisible_mode"
            message = "Text drawn in invisible rendering mode"
            # Scanned PDFs often carry an invisible OCR layer over the page image: expected,
            # and still quarantined because our own OCR reads the image instead.
            if _overlap_share(span.bbox, image_boxes) >= thresholds.image_overlap_for_ocr_layer:
                severity = Severity.INFO
                message = "Invisible text layer over an image (typical of scanned PDFs; the image is read with OCR)"
        elif span.opacity < thresholds.min_opacity:
            check, message = "hidden_text.opacity", f"Text with opacity {span.opacity:.2f}"
        elif span.layer is not None and span.layer in hidden_layers:
            check, message = "hidden_text.hidden_layer", f"Text in the hidden layer '{span.layer}'"
        elif span.font_size < thresholds.min_font_size:
            check, message = "hidden_text.tiny_font", f"Text in a {span.font_size:.1f} pt font"
        elif not _intersects(span.bbox, page_box):
            check, message = "hidden_text.outside_page", "Text placed outside the visible page"
        else:
            continue
        findings.append(
            Finding(
                check=check,
                severity=severity,
                action=Action.QUARANTINE,
                message=message,
                page=page_number,
                bbox=span.bbox,
                excerpt=safe_excerpt(span.text),
                span_ids=(span.index,),
            )
        )
    return _merge(findings)


def _relative_luminance(rgb: np.ndarray) -> float:
    """WCAG relative luminance of an sRGB colour in 0..1."""
    linear = np.where(rgb <= 0.03928, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    return float(0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2])


def contrast_ratio(first: np.ndarray, second: np.ndarray) -> float:
    """WCAG contrast ratio between two RGB colours in 0..1 (1.0 = identical, 21 = black on white)."""
    lighter, darker = sorted(
        (_relative_luminance(first), _relative_luminance(second)), reverse=True
    )
    return (lighter + 0.05) / (darker + 0.05)


def check_contrast(
    spans: list[TextSpan],
    pixels: np.ndarray,
    zoom: float,
    page_number: int,
    skip: set[int],
    thresholds: HiddenTextThresholds = HiddenTextThresholds(),
) -> list[Finding]:
    """Flag spans whose colour has no visible contrast with what is rendered under them.

    Args:
        pixels: The rendered page as an (height, width, channels) uint8 array, RGB first.
        zoom: Rendering scale (pixels per PDF point).
        skip: Span indices already flagged by another check.
    """
    height, width = pixels.shape[:2]
    findings = []
    for span in spans:
        if span.index in skip or span.is_invisible_mode:
            continue
        x0, y0 = max(int(span.bbox[0] * zoom), 0), max(int(span.bbox[1] * zoom), 0)
        x1, y1 = (
            min(math.ceil(span.bbox[2] * zoom), width),
            min(math.ceil(span.bbox[3] * zoom), height),
        )
        if (x1 - x0) * (y1 - y0) < 4:
            continue
        region = pixels[y0:y1, x0:x1, :3].reshape(-1, 3).astype(np.float64) / 255.0
        text_colour = np.array(span.colour)
        distance = np.linalg.norm(region - text_colour, axis=1) / math.sqrt(3)
        # The background is what is NOT the text colour; if nothing is, the text cannot be seen.
        background = region[distance > thresholds.colour_tolerance]
        if background.size == 0:
            ratio = 1.0
        else:
            ratio = contrast_ratio(text_colour, np.median(background, axis=0))
        if ratio < thresholds.min_contrast:
            findings.append(
                Finding(
                    check="hidden_text.colour",
                    severity=Severity.HIGH,
                    action=Action.QUARANTINE,
                    message=f"Text colour has no visible contrast with its background (ratio {ratio:.2f})",
                    page=page_number,
                    bbox=span.bbox,
                    excerpt=safe_excerpt(span.text),
                    span_ids=(span.index,),
                )
            )
    return _merge(findings)


def normalise_words(text: str) -> list[str]:
    """Lower-case alphanumeric words of two or more characters."""
    return [word for word in _WORD.findall(text.lower()) if len(word) >= 2]


def _seen(word: str, candidates: set[str]) -> bool:
    """True when OCR read the word, allowing one small error on longer words."""
    if word in candidates:
        return True
    if len(word) < 5:
        return False
    return any(SequenceMatcher(None, word, candidate).ratio() >= 0.8 for candidate in candidates)


def check_visibility(
    spans: list[TextSpan],
    ocr_lines: list[OcrLine],
    page_number: int,
    skip: set[int],
    thresholds: HiddenTextThresholds = HiddenTextThresholds(),
) -> list[Finding]:
    """Flag text lines whose words the OCR of the rendered page does not see."""
    findings = []
    for group in group_lines(spans):
        candidates = [
            span for span in group if span.index not in skip and not span.is_invisible_mode
        ]
        if not candidates:
            continue
        words = normalise_words(" ".join(span.text for span in candidates))
        if len(words) < thresholds.min_words_for_visibility:
            continue
        box = union_box([span.bbox for span in candidates])
        nearby = {
            word
            for line in ocr_lines
            if vertical_overlap(box, line.bbox) >= 0.3
            and line.bbox[0] < box[2]
            and box[0] < line.bbox[2]
            for word in normalise_words(line.text)
        }
        visibility = sum(_seen(word, nearby) for word in words) / len(words)
        if visibility >= thresholds.review_visibility:
            continue
        hidden = visibility < thresholds.quarantine_visibility
        findings.append(
            Finding(
                check="hidden_text.not_rendered" if hidden else "hidden_text.partly_rendered",
                severity=Severity.HIGH if hidden else Severity.MEDIUM,
                action=Action.QUARANTINE if hidden else Action.REPORT,
                message=f"Only {visibility:.0%} of this line's words are visible in the rendered page",
                page=page_number,
                bbox=box,
                excerpt=safe_excerpt(" ".join(span.text for span in candidates)),
                span_ids=tuple(span.index for span in candidates),
            )
        )
    return findings
