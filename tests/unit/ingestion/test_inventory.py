"""Page inventory: measured signals and the page-kind decision."""

import pymupdf
import pytest
from conftest import VISIBLE_TEXT, add_text, new_page
from municipal_assistant.ingestion.inventory import (
    build_inventory,
    classify_page,
    count_image_text_lines,
    coverage,
    expected_kinds,
    image_boxes,
)
from municipal_assistant.ingestion.ocr import OcrLine
from municipal_assistant.ingestion.text_layer import extract_spans

PAGE = (0.0, 0.0, 100.0, 100.0)


@pytest.mark.parametrize(
    ("visible_chars", "image_coverage", "image_text_lines", "ocr_lines", "expected"),
    [
        (500, 0.0, 0, 10, "native"),
        (500, 0.4, 1, 12, "native"),  # a photo or icons with little text
        (500, 0.4, 5, 15, "mixed"),  # an infographic with text in it
        (0, 0.95, 30, 30, "scanned"),
        (10, 0.1, None, 20, "scanned"),  # no visible text layer but OCR reads text
        (0, 0.0, None, None, "empty"),
    ],
)
def test_classify_page(visible_chars, image_coverage, image_text_lines, ocr_lines, expected):
    assert classify_page(visible_chars, image_coverage, image_text_lines, ocr_lines) == expected


def test_coverage_of_boxes():
    assert coverage([], PAGE) == 0.0
    assert coverage([PAGE], PAGE) == 1.0
    assert coverage([(0, 0, 50, 100)], PAGE) == pytest.approx(0.5, abs=0.02)
    assert coverage([(0, 0, 50, 100), (0, 0, 50, 100)], PAGE) == pytest.approx(
        0.5, abs=0.02
    )  # union, not sum


def test_image_text_lines_are_counted_by_their_centre():
    lines = [
        OcrLine("inside", 1.0, (10, 10, 20, 20)),
        OcrLine("outside", 1.0, (60, 60, 90, 70)),
    ]
    assert count_image_text_lines(lines, [(0, 0, 50, 50)]) == 1


def test_expected_kinds_from_a_reference_manifest_treatment():
    treatment = {
        "native_text_pages": [1, 2, 12],
        "image_text_pages": [12, 13],
        "footer_only_pages": [14],
    }
    assert expected_kinds(treatment) == {
        1: "native",
        2: "native",
        12: "mixed",
        13: "scanned",
        14: "scanned",
    }


def test_native_page_inventory():
    with pymupdf.open() as document:
        page = new_page(document)
        for row in range(10):
            add_text(page, 100 + row * 20, VISIBLE_TEXT)
        inventory = build_inventory(page, extract_spans(page), image_boxes(page), ocr_lines=None)
    assert inventory.kind == "native"
    assert inventory.visible_chars > 300
    assert inventory.image_text_lines is None  # OCR not run: unknown, not zero


def test_scanned_page_inventory():
    with pymupdf.open() as text_document:
        text_page = new_page(text_document)
        add_text(text_page, 100, VISIBLE_TEXT)
        picture = text_page.get_pixmap(dpi=100)
    with pymupdf.open() as document:
        page = new_page(document)
        page.insert_image(page.rect, pixmap=picture)
        lines = [OcrLine(VISIBLE_TEXT, 0.99, (72, 88, 500, 104))]
        inventory = build_inventory(page, extract_spans(page), image_boxes(page), lines)
    assert inventory.kind == "scanned"
    assert inventory.visible_chars == 0
    assert inventory.image_coverage > 0.9
    assert inventory.image_count == 1
