"""Builders for synthetic PDFs with planted attacks, and OCR test doubles.

The safety checks are proven on these fixtures before they are trusted on the
real corpus: a check that finds nothing proves nothing unless it is shown to
find a planted attack.
"""

import pymupdf
import pytest
from municipal_assistant.ingestion.ocr import (
    DEFAULT_MODEL_DIR,
    OcrLine,
    OcrModelsMissing,
    RapidOcrEngine,
    verify_models,
)

PAGE_WIDTH, PAGE_HEIGHT = 595, 842
VISIBLE_TEXT = "The council repairs broken boilers within two working days."


def ocr_models_available() -> bool:
    try:
        verify_models(DEFAULT_MODEL_DIR)
    except OcrModelsMissing:
        return False
    return True


requires_ocr = pytest.mark.skipif(
    not ocr_models_available(),
    reason="OCR models missing: uv run python -m municipal_assistant.ingestion.ocr prepare",
)


def new_page(document: pymupdf.Document) -> pymupdf.Page:
    return document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)


def add_text(page: pymupdf.Page, y: float, text: str, **options) -> None:
    """Write one line of text at the left margin; options go to Page.insert_text."""
    options.setdefault("fontsize", 14)
    page.insert_text((72, y), text, **options)


def to_bytes(document: pymupdf.Document) -> bytes:
    data = document.tobytes()
    document.close()
    return data


class FakeOcr:
    """OCR double that "sees" exactly the lines it is given."""

    def __init__(self, lines: list[OcrLine]) -> None:
        self.lines = lines

    def recognize(self, pixmap: pymupdf.Pixmap, zoom: float) -> list[OcrLine]:
        return list(self.lines)


def seen_line(text: str, y: float) -> OcrLine:
    """What a real OCR would return for a 14 pt line written by add_text at baseline y."""
    return OcrLine(text=text, score=0.99, bbox=(72, y - 12, 72 + 7 * len(text), y + 4))


@pytest.fixture(scope="session")
def rapid_ocr() -> RapidOcrEngine:
    return RapidOcrEngine()
