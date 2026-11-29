"""Layout capture: lines with font attributes, exclusions, table candidates."""

import pymupdf
from conftest import add_text, new_page
from municipal_assistant.ingestion.layout import (
    RawTable,
    TextLine,
    clean_cell,
    extract_lines,
    merge_same_baseline,
)

SOFT_HYPHEN = chr(0x00AD)


def line(
    text: str, box: tuple[float, float, float, float], block: int = 0, bold: bool = False
) -> TextLine:
    return TextLine(text=text, bbox=box, size=12.0, bold=bold, block=block)


def test_real_tables_are_mostly_filled():
    full = RawTable((0, 0, 1, 1), (("Item", "Units"), ("Sofa", "6"), ("Chair", "3")))
    sparse = RawTable((0, 0, 1, 1), (("1.1 Civic Services is", ""), ("", "areas to properties")))
    single_row = RawTable((0, 0, 1, 1), (("a", "b"),))
    assert full.is_real
    assert not sparse.is_real  # paragraphs laid out in columns
    assert not single_row.is_real


def test_clean_cell_handles_soft_hyphens_and_line_breaks():
    assert clean_cell(f"co{SOFT_HYPHEN}\nordinate") == "coordinate"  # hyphenation at a line end
    assert clean_cell(f"LT{SOFT_HYPHEN}PF00361") == "LT-PF00361"  # a visible hyphen
    assert clean_cell("5 working\ndays") == "5 working days"
    assert clean_cell(None) == ""


def test_extract_lines_reports_size_bold_and_honours_exclusions():
    with pymupdf.open() as document:
        page = new_page(document)
        add_text(page, 80, "Bulky uplifts", fontsize=24, fontname="hebo")
        add_text(page, 120, "Book a collection online.", fontsize=12)
        add_text(page, 160, "quarantined words here", fontsize=12)
        lines = extract_lines(page, exclude=[(60, 145, 540, 165)])
    texts = [item.text for item in lines]
    assert texts == ["Bulky uplifts", "Book a collection online."]
    assert lines[0].bold and lines[0].size > 20
    assert not lines[1].bold


def test_lines_on_the_same_baseline_are_merged():
    first = line("responsive repairs service,", (40, 100, 200, 112))
    second = line("including", (210, 100, 260, 112))
    other_block = line("Next block", (270, 100, 330, 112), block=1)
    merged = merge_same_baseline([first, second, other_block])
    assert [item.text for item in merged] == ["responsive repairs service, including", "Next block"]


def test_lines_on_different_baselines_are_kept_apart():
    first = line("first line", (40, 100, 200, 112))
    second = line("second line", (40, 116, 200, 128))
    assert len(merge_same_baseline([first, second])) == 2
