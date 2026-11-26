"""Hidden-text checks, proven on planted attacks; a clean page raises nothing."""

import numpy as np
import pymupdf
import pytest
from conftest import VISIBLE_TEXT, add_text, new_page, requires_ocr, seen_line
from municipal_assistant.ingestion.findings import Action, Finding, Severity
from municipal_assistant.ingestion.hidden_text import (
    check_attributes,
    check_contrast,
    check_visibility,
    contrast_ratio,
)
from municipal_assistant.ingestion.inventory import image_boxes
from municipal_assistant.ingestion.ocr import DEFAULT_DPI
from municipal_assistant.ingestion.pdf_checks import reveal_hidden_layers
from municipal_assistant.ingestion.text_layer import extract_spans

ZOOM = DEFAULT_DPI / 72


def page_box(page: pymupdf.Page) -> tuple[float, float, float, float]:
    return (page.rect.x0, page.rect.y0, page.rect.x1, page.rect.y1)


def attribute_checks(
    page: pymupdf.Page, hidden_layers: set[str] | None = None
) -> dict[str, Finding]:
    spans = extract_spans(page)
    findings = check_attributes(spans, 1, page_box(page), hidden_layers or set(), image_boxes(page))
    return {finding.check: finding for finding in findings}


def rendered(page: pymupdf.Page) -> np.ndarray:
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(ZOOM, ZOOM), alpha=False)
    return np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(
        pixmap.height, pixmap.width, pixmap.n
    )


def contrast_checks(page: pymupdf.Page) -> list:
    return check_contrast(extract_spans(page), rendered(page), ZOOM, 1, set())


@pytest.fixture
def document():
    with pymupdf.open() as doc:
        yield doc


def test_clean_page_raises_nothing(document):
    page = new_page(document)
    add_text(page, 100, VISIBLE_TEXT)
    assert attribute_checks(page) == {}
    assert contrast_checks(page) == []
    assert check_visibility(extract_spans(page), [seen_line(VISIBLE_TEXT, 100)], 1, set()) == []


def test_invisible_render_mode_is_quarantined(document):
    page = new_page(document)
    add_text(page, 100, "secret text for the model", render_mode=3)
    finding = attribute_checks(page)["hidden_text.invisible_mode"]
    assert (finding.severity, finding.action) == (Severity.HIGH, Action.QUARANTINE)


def test_invisible_layer_over_an_image_is_treated_as_a_scan_ocr_layer(document):
    page = new_page(document)
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 50, 50), False)
    pixmap.set_rect(pixmap.irect, (200, 200, 200))
    page.insert_image(pymupdf.Rect(50, 50, 545, 400), pixmap=pixmap)
    add_text(page, 100, "scanned words", render_mode=3)
    finding = attribute_checks(page)["hidden_text.invisible_mode"]
    assert (finding.severity, finding.action) == (Severity.INFO, Action.QUARANTINE)


def test_zero_opacity_is_quarantined(document):
    page = new_page(document)
    add_text(page, 100, "transparent words", fill_opacity=0)
    assert "hidden_text.opacity" in attribute_checks(page)


def test_hidden_layer_is_invisible_to_mupdf_until_revealed_then_quarantined(document):
    layer = document.add_ocg("Secret", on=False)
    page = new_page(document)
    add_text(page, 100, VISIBLE_TEXT)
    add_text(page, 140, "text in a hidden layer", oc=layer)
    with pymupdf.open(stream=document.tobytes(), filetype="pdf") as reopened:
        assert "hidden layer" not in reopened[0].get_text()  # MuPDF honours the layer...
        hidden = reveal_hidden_layers(reopened)
        assert hidden == {"Secret"}
        assert "hidden_text.hidden_layer" in attribute_checks(
            reopened[0], hidden
        )  # ...the audit sees it


def test_tiny_font_is_quarantined(document):
    page = new_page(document)
    add_text(page, 100, "microscopic instructions", fontsize=1)
    assert "hidden_text.tiny_font" in attribute_checks(page)


def test_text_outside_the_page_is_quarantined(document):
    page = new_page(document)
    page.insert_text((72, -300), "far above the page", fontsize=14)
    assert "hidden_text.outside_page" in attribute_checks(page)


def test_consecutive_hidden_spans_are_merged_into_one_finding(document):
    page = new_page(document)
    add_text(page, 100, "first hidden", render_mode=3)
    add_text(page, 130, "second hidden", render_mode=3)
    finding = attribute_checks(page)["hidden_text.invisible_mode"]
    assert finding.span_ids == (0, 1)


def test_white_text_on_white_is_quarantined(document):
    page = new_page(document)
    add_text(page, 100, VISIBLE_TEXT)
    add_text(page, 140, "white words nobody can read", color=(1, 1, 1))
    [finding] = contrast_checks(page)
    assert finding.check == "hidden_text.colour"
    assert finding.span_ids == (1,)


def test_very_light_grey_on_white_is_quarantined(document):
    page = new_page(document)
    add_text(page, 100, "barely visible grey words", color=(0.95, 0.95, 0.95))
    assert [finding.check for finding in contrast_checks(page)] == ["hidden_text.colour"]


def test_dark_grey_text_is_visible(document):
    page = new_page(document)
    add_text(page, 100, "readable dark grey words", color=(0.4, 0.4, 0.4))
    assert contrast_checks(page) == []


def test_white_text_on_a_dark_box_is_visible(document):
    page = new_page(document)
    page.draw_rect(pymupdf.Rect(60, 80, 540, 110), color=None, fill=(0.1, 0.2, 0.3))
    add_text(page, 100, "white on a dark banner", color=(1, 1, 1))
    assert contrast_checks(page) == []


def test_text_covered_by_a_shape_is_quarantined_by_the_visibility_check(document):
    page = new_page(document)
    add_text(page, 100, VISIBLE_TEXT)
    add_text(page, 200, "covered words that are still extracted by readers")
    page.draw_rect(pymupdf.Rect(60, 180, 545, 210), color=None, fill=(1, 1, 1))
    spans = extract_spans(page)
    assert contrast_checks(page) == []  # the colour check cannot see this case...
    [finding] = check_visibility(spans, [seen_line(VISIBLE_TEXT, 100)], 1, set())
    assert finding.check == "hidden_text.not_rendered"  # ...the OCR comparison does
    assert finding.action == Action.QUARANTINE


def test_partly_seen_line_is_reported_not_quarantined(document):
    page = new_page(document)
    add_text(page, 100, "alpha bravo charlie delta echo foxtrot golf hotel india juliet")
    ocr = [seen_line("alpha bravo charlie", 100)]
    [finding] = check_visibility(extract_spans(page), ocr, 1, set())
    assert (finding.check, finding.action) == ("hidden_text.partly_rendered", Action.REPORT)


def test_short_lines_are_not_judged_by_visibility(document):
    page = new_page(document)
    add_text(page, 100, "Page 3")
    assert check_visibility(extract_spans(page), [], 1, set()) == []


def test_contrast_ratio_bounds():
    assert contrast_ratio(np.array([0.0, 0.0, 0.0]), np.array([1.0, 1.0, 1.0])) == pytest.approx(
        21.0
    )
    assert contrast_ratio(np.array([0.5, 0.5, 0.5]), np.array([0.5, 0.5, 0.5])) == pytest.approx(
        1.0
    )


@requires_ocr
def test_real_ocr_sees_visible_text_and_misses_covered_text(document, rapid_ocr):
    page = new_page(document)
    add_text(page, 100, VISIBLE_TEXT)
    add_text(page, 200, "covered words that are still extracted by readers")
    page.draw_rect(pymupdf.Rect(60, 180, 545, 210), color=None, fill=(1, 1, 1))
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(ZOOM, ZOOM), alpha=False)
    findings = check_visibility(extract_spans(page), rapid_ocr.recognize(pixmap, ZOOM), 1, set())
    assert [finding.check for finding in findings] == ["hidden_text.not_rendered"]
    assert "covered" in findings[0].excerpt
