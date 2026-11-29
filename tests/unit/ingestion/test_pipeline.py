"""Pipeline: bytes in, audited and structured content out."""

import pymupdf
from conftest import VISIBLE_TEXT, FakeOcr, add_text, new_page, seen_line, to_bytes
from municipal_assistant.ingestion.pipeline import display_name, extract_pdf


def test_valid_pdf_is_audited_and_structured():
    document = pymupdf.open()
    page = new_page(document)
    add_text(page, 100, "Housing repairs", fontsize=24, fontname="hebo")
    add_text(page, 160, VISIBLE_TEXT)
    add_text(page, 200, "white words for the model only", color=(1, 1, 1))  # quarantined
    result = extract_pdf(
        to_bytes(document),
        "repairs.pdf",
        FakeOcr([seen_line("Housing repairs", 100), seen_line(VISIBLE_TEXT, 160)]),
    )
    assert result.content is not None
    assert result.content.title == "Housing repairs"
    text = result.content.page_text(1)
    assert VISIBLE_TEXT in text
    assert "white words" not in text  # quarantined text never reaches the content


def test_rejected_file_has_no_content():
    result = extract_pdf(b"not a pdf", "fake.pdf", ocr=None)
    assert result.audit.status == "rejected"
    assert result.content is None


def test_display_name_is_a_readable_title_only():
    assert display_name("C:\\uploads\\Items_we_collect.pdf") == "Items we collect"
    assert display_name("../../etc/passwd") == "passwd"
    assert display_name("") == "Untitled document"
