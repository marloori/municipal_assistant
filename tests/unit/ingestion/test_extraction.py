"""Structure stage: cleaning, furniture, headings, paragraphs, OCR text and tables."""

import pytest
from municipal_assistant.ingestion.extraction import (
    Element,
    OcrCell,
    PageInput,
    TableRow,
    body_font_size,
    build_content,
    build_table,
    clean_text,
    document_title,
    find_ocr_tables,
    group_tables,
    heading_level,
    heading_sizes,
    is_furniture,
    join_lines,
    looks_like_header,
    merge_continuation_rows,
    native_elements,
    ocr_elements,
    ocr_rows,
    ocr_table,
    repeated_margin_keys,
    table_markdown,
)
from municipal_assistant.ingestion.layout import RawTable, TextLine
from municipal_assistant.ingestion.ocr import OcrLine
from municipal_assistant.ingestion.text_layer import Box

SOFT_HYPHEN = chr(0x00AD)
NO_BREAK_SPACE = chr(0x00A0)
ZERO_WIDTH_SPACE = chr(0x200B)
ICON = chr(0xF0E0)
HEIGHT = 842.0


def text_line(text, y, *, x0=40.0, x1=500.0, size=12.0, bold=False, block=0):
    return TextLine(text=text, bbox=(x0, y, x1, y + size), size=size, bold=bold, block=block)


# ---------------------------------------------------------------- cleaning and joining


def test_clean_text():
    raw = f"Registration{NO_BREAK_SPACE}No: LT{SOFT_HYPHEN}PF00361 {ICON}{ZERO_WIDTH_SPACE}  ok"
    assert clean_text(raw) == "Registration No: LT-PF00361 ok"


def test_join_lines_rules():
    hyphenated = [text_line(f"co{SOFT_HYPHEN}", 100), text_line("ordinating works", 114)]
    assert join_lines(hyphenated) == "coordinating works"
    compound = [text_line("a long-term well-", 100), text_line("being plan", 114)]
    assert join_lines(compound) == "a long-term well-being plan"
    list_like = [
        text_line("size", 100, x1=70),
        text_line("weight", 114, x1=80),
        text_line("difficulty in recycling", 128),
    ]
    assert join_lines(list_like) == "size\nweight\ndifficulty in recycling"
    clauses = [
        text_line("small projects and improvement works.", 100),
        text_line("7.3 Recharging is cost based", 114),
    ]
    assert (
        join_lines(clauses) == "small projects and improvement works.\n7.3 Recharging is cost based"
    )


# ---------------------------------------------------------------- furniture


def test_browser_band_is_always_furniture():
    assert is_furniture("06/10/26, 15:29", (40, 15, 120, 24), HEIGHT, set())
    assert is_furniture("Latentia workshop scenario", (40, 830, 300, 838), HEIGHT, set())


def test_margin_lines_repeated_across_pages_are_furniture():
    pages: dict[int, list[tuple[str, Box]]] = {
        1: [("2", (290, 36, 300, 46)), ("Property Factor No: LT-PF00361", (40, 795, 300, 805))],
        2: [("3", (290, 36, 300, 46)), ("Property Factor No: LT-PF00361", (40, 795, 300, 805))],
        3: [("4", (290, 36, 300, 46)), ("A heading near the top", (40, 40, 300, 52))],
    }
    repeated = repeated_margin_keys(pages, dict.fromkeys(pages, HEIGHT))
    assert is_furniture(
        "4", (290, 36, 300, 46), HEIGHT, repeated
    )  # page numbers differ only in digits
    assert is_furniture("Property Factor No: LT-PF00361", (40, 795, 300, 805), HEIGHT, repeated)
    assert not is_furniture(
        "A heading near the top", (40, 40, 300, 52), HEIGHT, repeated
    )  # seen once
    assert not is_furniture(
        "Property Factor No: LT-PF00361", (40, 400, 300, 410), HEIGHT, repeated
    )  # not in a margin


# ---------------------------------------------------------------- headings and paragraphs


def test_heading_levels_follow_font_sizes():
    lines = [
        text_line("Body " * 20, 100),
        text_line("Title", 50, size=27),
        text_line("Section", 80, size=19.5),
    ]
    body = body_font_size(lines)
    sizes = heading_sizes(lines, body)
    assert body == 12.0
    assert sizes == [27.0, 19.5]
    assert heading_level(lines[1], alone=True, body=body, sizes=sizes) == 1
    assert heading_level(lines[2], alone=True, body=body, sizes=sizes) == 2


def test_bold_heading_rules():
    sizes: list[float] = []
    assert (
        heading_level(text_line("6.9 How to report a repair", 100, bold=True), True, 12.0, sizes)
        == 1
    )
    assert (
        heading_level(text_line("You can book 18 units.", 100, bold=True), True, 12.0, sizes) == 0
    )  # a sentence
    assert heading_level(text_line("Not alone", 100, bold=True), False, 12.0, sizes) == 0


def test_lone_bold_line_inside_a_block_becomes_a_heading():
    lines = [
        text_line("*Targets are from the time of consent", 100, block=1),
        text_line("6.9 How to report a communal repair", 114, bold=True, block=1),
    ]
    elements = native_elements(lines, 5, body=12.0, sizes=[])
    assert [(e.kind, e.text) for e in elements] == [
        ("paragraph", "*Targets are from the time of consent"),
        ("heading", "6.9 How to report a communal repair"),
    ]


def test_paragraph_split_across_blocks_is_joined():
    lines = [
        text_line(
            "7.1 Civic Services has a framework through the Housing Maintenance and", 100, block=1
        ),
        text_line("Investment Partnership to deliver best value.", 114, block=2),
        text_line("7.2 A new clause starts here.", 130, block=3),
    ]
    elements = native_elements(lines, 5, body=12.0, sizes=[])
    assert [e.text for e in elements] == [
        "7.1 Civic Services has a framework through the Housing Maintenance and "
        "Investment Partnership to deliver best value.",
        "7.2 A new clause starts here.",
    ]


def test_numbered_items_in_separate_blocks_are_not_joined():
    lines = [
        text_line("1. Overview", 100, block=1),
        text_line("2. Alternative options", 114, block=2),
    ]
    assert len(native_elements(lines, 1, body=12.0, sizes=[])) == 2


# ---------------------------------------------------------------- OCR text


def test_ocr_rows_mark_column_gaps():
    lines = [
        OcrLine("Cars", 0.99, (40, 100, 70, 110)),
        OcrLine("Yes", 0.99, (300, 101, 320, 111)),
        OcrLine("and vans", 0.99, (75, 100, 120, 110)),
    ]
    [(box, text)] = ocr_rows(lines)
    assert text == "Cars and vans | Yes"
    assert box == (40, 100, 320, 111)


def test_ocr_paragraphs_split_on_large_gaps():
    rows: list[tuple[Box, str]] = [
        ((40, 100, 300, 110), "first line"),
        ((40, 112, 300, 122), "second line"),
        ((40, 160, 300, 170), "new block"),
    ]
    elements = ocr_elements(rows, 3, "paragraph")
    assert [e.text for e in elements] == ["first line\nsecond line", "new block"]
    assert all(e.source == "ocr" for e in elements)


# ---------------------------------------------------------------- tables


def test_header_detection():
    assert looks_like_header(("Item", "Notes", "Units"))
    assert not looks_like_header(("Direct Debit", "Tel: +000 55 11 55"))  # figures: data
    assert not looks_like_header(("Item", ""))


def test_row_split_by_a_page_break_is_merged():
    rows = [
        TableRow((1,), ("Black bags - household waste only", "Liftable to shoulder height", "9")),
        TableRow(
            (2,),
            ("(maximum size is 70 litres per bag)", "Never put batteries in this collection", ""),
        ),
        TableRow((2,), ("BBQ", "Must be empty", "6")),
    ]
    merged = merge_continuation_rows(rows)
    assert len(merged) == 2
    assert merged[0].pages == (1, 2)
    assert merged[0].cells == (
        "Black bags - household waste only (maximum size is 70 litres per bag)",
        "Liftable to shoulder height Never put batteries in this collection",
        "9",
    )


def test_tables_continue_across_pages_and_drop_the_repeated_header():
    page1 = RawTable(
        (40, 694, 556, 814), (("Item", "Notes", "Units"), ("Armchair", "Tape up", "6"))
    )
    page2 = RawTable(
        (40, 29, 556, 600), (("Item", "Notes", "Units"), ("BBQ", "Must be empty", "6"))
    )
    elsewhere = RawTable(
        (40, 300, 556, 400), (("Emergency", "24 hours", "Fix now"), ("Urgent", "5 days", "Soon"))
    )
    groups = group_tables(
        {1: [page1], 2: [page2], 4: [elsewhere]}, {1: HEIGHT, 2: HEIGHT, 4: HEIGHT}
    )
    assert [(group_id, [page for page, _ in parts]) for group_id, parts in groups] == [
        ("p1.table1", [1, 2]),
        ("p4.table1", [4]),
    ]
    table = build_table("p1.table1", groups[0][1], "Bulky uplift item list")
    assert table.header == ("Item", "Notes", "Units") and not table.header_generated
    assert [row.cells[0] for row in table.rows] == ["Armchair", "BBQ"]
    data_first = build_table("p4.table1", groups[1][1], "6.8 Repair Target Times")
    assert data_first.header_generated
    assert data_first.header == ("Column 1", "Column 2", "Column 3")
    assert [row.cells[0] for row in data_first.rows] == ["Emergency", "Urgent"]


def test_table_markdown_escapes_pipes():
    markdown = table_markdown(("A", "B"), [TableRow((1,), ("x | y", "z"))])
    assert markdown.splitlines() == ["| A | B |", "| --- | --- |", "| x \\| y | z |"]


# ---------------------------------------------------------------- document


@pytest.mark.parametrize(
    ("hint", "expected"),
    [
        ("Items we collect - Latentia", "Items we collect - Latentia"),
        ("Microsoft Word - Written Statement", "Written Statement"),
        ("", "Free bulky uplifts"),
        ("scan0001.pdf", "Free bulky uplifts"),
    ],
)
def test_document_title(hint, expected):
    elements = {1: [Element("heading", 1, "Free bulky uplifts", 40.0, 1)]}
    assert document_title(hint, elements, "fallback") == expected


def test_build_content_end_to_end():
    def page(number, lines, tables=()):
        return PageInput(number, "native", HEIGHT, lines, list(tables), None, [], [])

    header = text_line("06/10/26, 15:29", 15, size=8)
    footer = text_line("1/2", 819, size=8)
    pages = [
        page(
            1,
            [
                header,
                text_line("Free bulky uplifts", 50, size=27, block=1),
                text_line("Book online today, it is free.", 120, block=2),
                footer,
            ],
            [RawTable((40, 690, 556, 814), (("Item", "Units"), ("Sofa", "6")))],
        ),
        page(
            2,
            [header, text_line("2/2", 819, size=8)],
            [RawTable((40, 30, 556, 200), (("Item", "Units"), ("Chair", "3")))],
        ),
    ]
    content = build_content(pages, "", "fallback name")
    assert content.title == "Free bulky uplifts"
    assert content.furniture_removed == 4
    assert [e.kind for e in content.elements[1]] == ["heading", "paragraph", "table"]
    [table] = content.tables
    assert table.title == "Free bulky uplifts"
    assert [row.cells for row in table.rows] == [("Sofa", "6"), ("Chair", "3")]
    assert "| Chair | 3 |" in content.page_text(2)
    assert content.markdown().startswith("# Free bulky uplifts")


# ---------------------------------------------------------------- tables rebuilt from OCR


def cell(text: str, x0: float, y: float, x1: float) -> OcrCell:
    return OcrCell((x0, y, x1, y + 10.0), text)


def test_ocr_table_rebuilds_rows_columns_and_continuations():
    rows = [
        [
            cell("Type of vehicle", 30, 100, 110),
            cell("Is it", 200, 100, 225),
            cell("Booking", 300, 100, 340),
        ],
        [cell("allowed?", 195, 112, 240), cell("required?", 295, 112, 345)],  # centred header words
        [
            cell("Hire vehicles - if you hire", 30, 130, 180),
            cell("Yes", 205, 130, 225),
            cell("Yes", 305, 130, 325),
        ],
        [cell("van, bring with you", 30, 142, 140)],  # the first cell continues on the next line
        [cell("Small vans", 30, 160, 90), cell("Yes", 205, 160, 225), cell("Yes", 305, 160, 325)],
    ]
    assert find_ocr_tables(rows) == [(0, 4)]
    assert ocr_table(rows).rows == (
        ("Type of vehicle", "Is it allowed?", "Booking required?"),
        ("Hire vehicles - if you hire van, bring with you", "Yes", "Yes"),
        ("Small vans", "Yes", "Yes"),
    )


def test_bullet_lines_continue_the_cell_above():
    bullet = chr(0x2022)
    rows = [
        [cell("Paint", 30, 100, 60), cell("Check with charities.", 200, 100, 330)],
        [cell(f"{bullet} mix it with sand", 200, 112, 300)],
        [cell("Oil", 30, 130, 50), cell("Take it to a centre.", 200, 130, 300)],
    ]
    assert ocr_table(rows).rows[0] == ("Paint", f"Check with charities. {bullet} mix it with sand")


def test_two_multi_cell_rows_are_not_a_table():
    rows = [[cell("LATENTIA", 30, 30, 90), cell("Menu", 500, 30, 530)], [cell("Home", 30, 60, 60)]]
    assert find_ocr_tables(rows) == []


def test_ocr_text_at_the_page_edge_is_kept():
    # The band rule is for browser headers on native pages; scans keep a row at 2 % of the height.
    assert is_furniture("Mattresses", (30, 18, 90, 26), HEIGHT, set())
    assert not is_furniture("Mattresses", (30, 18, 90, 26), HEIGHT, set(), band=False)
