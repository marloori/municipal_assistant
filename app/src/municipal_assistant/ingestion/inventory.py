"""Page inventory: what kind of page is this, and what does it contain?

The page kind decides the extraction route in Step 2:
- native: the text layer carries the content;
- mixed: a text layer plus images that contain text (OCR the image areas);
- scanned: (almost) no visible text layer, the page is an image (OCR the page);
- empty: neither text nor images.
"""

import logging
from dataclasses import asdict, dataclass

import pymupdf

from municipal_assistant.ingestion.ocr import OcrLine
from municipal_assistant.ingestion.text_layer import Box, TextSpan, pdf_page_number

logger = logging.getLogger(__name__)

MIN_TEXT_CHARS = 30  # fewer visible characters than this: the text layer is not the content
MIN_SCANNED_IMAGE_COVERAGE = 0.3
MIN_IMAGE_TEXT_LINES = 3  # OCR lines inside images needed to call a native page mixed
COVERAGE_GRID = 60


@dataclass(frozen=True)
class PageInventory:
    page: int
    kind: str
    visible_chars: int
    invisible_chars: int
    image_count: int
    image_coverage: float
    image_text_lines: int | None  # None when OCR did not run
    tables: int | None  # None when table detection failed
    ocr_lines: int | None

    def to_dict(self) -> dict:
        return asdict(self)


def image_boxes(page: pymupdf.Page) -> list[Box]:
    """Bounding boxes of the images actually drawn on the page, clipped to it."""
    page_box = page.rect
    boxes = []
    for info in page.get_image_info():
        box = pymupdf.Rect(info["bbox"]) & page_box
        if not box.is_empty:
            boxes.append((box.x0, box.y0, box.x1, box.y1))
    return boxes


def coverage(boxes: list[Box], page_box: Box, grid: int = COVERAGE_GRID) -> float:
    """Share of the page covered by the union of boxes, estimated on a grid (0..1)."""
    if not boxes:
        return 0.0
    x0, y0, x1, y1 = page_box
    step_x, step_y = (x1 - x0) / grid, (y1 - y0) / grid
    inside = 0
    for row in range(grid):
        y = y0 + (row + 0.5) * step_y
        for column in range(grid):
            x = x0 + (column + 0.5) * step_x
            if any(box[0] <= x <= box[2] and box[1] <= y <= box[3] for box in boxes):
                inside += 1
    return inside / (grid * grid)


def count_image_text_lines(ocr_lines: list[OcrLine], boxes: list[Box]) -> int:
    """OCR lines whose centre lies inside an image: text that only exists as pixels."""
    count = 0
    for line in ocr_lines:
        centre_x = (line.bbox[0] + line.bbox[2]) / 2
        centre_y = (line.bbox[1] + line.bbox[3]) / 2
        if any(box[0] <= centre_x <= box[2] and box[1] <= centre_y <= box[3] for box in boxes):
            count += 1
    return count


def classify_page(
    visible_chars: int, image_coverage: float, image_text_lines: int | None, ocr_lines: int | None
) -> str:
    """Decide the page kind from measured signals (see the module docstring)."""
    if visible_chars < MIN_TEXT_CHARS:
        if image_coverage >= MIN_SCANNED_IMAGE_COVERAGE or (ocr_lines or 0) > 0:
            return "scanned"
        return "empty"
    if image_text_lines is not None and image_text_lines >= MIN_IMAGE_TEXT_LINES:
        return "mixed"
    return "native"


def build_inventory(
    page: pymupdf.Page,
    spans: list[TextSpan],
    boxes: list[Box],
    ocr_lines: list[OcrLine] | None,
    table_count: int | None = None,
) -> PageInventory:
    """Measure the page and classify it.

    Args:
        table_count: Real native tables found on the page (None: detection failed or not run).
    """
    visible = sum(len(span.text.strip()) for span in spans if not span.is_invisible_mode)
    invisible = sum(len(span.text.strip()) for span in spans if span.is_invisible_mode)
    page_box = (page.rect.x0, page.rect.y0, page.rect.x1, page.rect.y1)
    image_coverage = coverage(boxes, page_box)
    image_lines = count_image_text_lines(ocr_lines, boxes) if ocr_lines is not None else None
    line_count = len(ocr_lines) if ocr_lines is not None else None
    return PageInventory(
        page=pdf_page_number(page),
        kind=classify_page(visible, image_coverage, image_lines, line_count),
        visible_chars=visible,
        invisible_chars=invisible,
        image_count=len(boxes),
        image_coverage=round(image_coverage, 3),
        image_text_lines=image_lines,
        tables=table_count,
        ocr_lines=line_count,
    )


def expected_kinds(treatment: dict) -> dict[int, str]:
    """Translate a Workshop 5 manifest `treatment` into an expected kind per page."""
    native = set(treatment.get("native_text_pages", []))
    image_text = set(treatment.get("image_text_pages", []))
    image_only = image_text | set(treatment.get("footer_only_pages", []))
    kinds = {}
    for page in native | image_only:
        if page in native and page in image_text:
            kinds[page] = "mixed"
        elif page in native:
            kinds[page] = "native"
        else:
            kinds[page] = "scanned"
    return kinds
