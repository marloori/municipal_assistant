"""Evaluation helpers: tolerant matching and evidence checks."""

from municipal_assistant.ingestion.evaluate_extraction import (
    check_case,
    check_table_row,
    compact,
    find_term,
    normalise,
)
from municipal_assistant.ingestion.extraction import DocumentContent, Element, Table, TableRow

EN_DASH = chr(0x2013)
RIGHT_QUOTE = chr(0x2019)


def test_normalisation_unifies_dashes_quotes_and_spaces():
    assert (
        normalise(f"General  Enquiries {EN_DASH} Civic{RIGHT_QUOTE}s")
        == "general enquiries - civic's"
    )
    assert compact("9am to 5pm") == "9amto5pm"


def test_find_term_modes():
    assert find_term("Call +000 55 00 00 now", "+000 55 00 00") == "exact"
    assert find_term("Call +00055 0000 now", "+000 55 00 00") == "spacing"
    assert find_term("Call later", "+000 55 00 00") is None


TABLE = Table(
    group_id="p1.table1",
    title="Bulky uplift item list",
    header=("Item", "Notes", "Units"),
    header_generated=False,
    rows=(TableRow((1,), ("E-bikes / e-scooters", "Remove any batteries.", "")),),
)


def test_table_row_strict_match():
    assertion = {
        "kind": "table_row",
        "headers": ["Item", "Notes", "Units"],
        "row_label": "E-bikes / e-scooters",
        "cell_terms": {"1": ["Remove any batteries."]},
        "exact_cells": {"2": ""},
    }
    result = check_table_row(assertion, [TABLE], [1, 2], "")
    assert (result.passed, result.mode) == (True, "exact")


def test_table_row_relaxed_match_on_one_text_line():
    assertion = {"kind": "table_row", "row_label": "Mattresses", "exact_cells": {"1": "Yes"}}
    result = check_table_row(assertion, [], [1], "Mattresses | Yes | Northgate")
    assert (result.passed, result.mode) == (True, "relaxed")


def test_table_row_missing():
    assertion = {"kind": "table_row", "row_label": "Mattresses", "exact_cells": {"1": "Yes"}}
    assert not check_table_row(assertion, [], [1], "Mattresses\nYes").passed  # not on one line


def test_case_status():
    content = DocumentContent(
        "Doc", 1, {1: [Element("paragraph", 1, "Report a missed bin within 2 working days.", 0.0)]}
    )
    passing = {
        "case_id": "c1",
        "page_numbers": [1],
        "assertions": [{"kind": "text", "terms": ["2 working days"]}],
    }
    failing = {
        "case_id": "c2",
        "page_numbers": [1],
        "assertions": [{"kind": "text", "terms": ["5 working days"]}],
    }
    assert check_case(passing, "doc.pdf", content).status == "pass"
    assert check_case(failing, "doc.pdf", content).status == "fail"
