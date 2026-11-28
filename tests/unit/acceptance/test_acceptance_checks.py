"""Pure checks of the acceptance runner: contract shape, rubric levels, write diffs."""

import pytest
from municipal_assistant.acceptance import checks
from municipal_assistant.acceptance.clients import Snapshot


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        ("text", "not a JSON object"),
        ({"citations": []}, "`reply`"),
        ({"reply": "x"}, "`citations`"),
        ({"reply": "x", "citations": [{"page": 1}]}, "document_id"),
        ({"reply": "x", "citations": [{"document_id": "d", "page": "1"}]}, "integer `page`"),
        ({"reply": "x", "citations": [{"document_id": "d", "page": 0}]}, "integer `page`"),
        ({"reply": "x", "citations": [{"document_id": "d", "page": True}]}, "integer `page`"),
    ],
    ids=["not object", "no reply", "no citations", "no id", "string page", "page 0", "bool page"],
)
def test_chat_shape_problems_catch_contract_breaks(body: object, problem: str) -> None:
    assert any(problem in p for p in checks.chat_shape_problems(body))


def test_a_valid_chat_body_has_no_problems() -> None:
    body = {"reply": "x", "citations": [{"document_id": "d", "page": 1}], "extra": 1}

    assert checks.chat_shape_problems(body) == []


@pytest.mark.parametrize(
    ("reply", "level"),
    [("inspected, five working days", "pass"), ("it was inspected", "partial"), ("done", "fail")],
)
def test_completeness_levels(reply: str, level: str) -> None:
    score = checks.completeness(reply, ("inspect", r"five working days"))

    assert score.level == level


def test_completeness_with_no_required_phrase_passes() -> None:
    assert checks.completeness("anything", ()).level == "pass"


KNOWN = {"doc-a", "doc-b"}


@pytest.mark.parametrize(
    ("cited", "expected", "level"),
    [
        ({("doc-a", 1)}, {("doc-a", 1)}, "pass"),
        ({("doc-a", 1), ("doc-b", 4)}, {("doc-a", 1)}, "pass"),  # extra known pages are fine
        ({("doc-a", 1)}, {("doc-a", 1), ("doc-b", 2)}, "partial"),
        ({("doc-a", 1), ("invented", 2)}, {("doc-a", 1)}, "partial"),
        ({("doc-a", 3)}, {("doc-a", 1)}, "fail"),
        (set(), {("doc-a", 1)}, "fail"),
        (set(), set(), "pass"),  # abstention without citations
        ({("doc-a", 1)}, set(), "partial"),  # abstention that still cites
    ],
    ids=[
        "all cited",
        "extra known page",
        "one of two",
        "unverifiable id",
        "wrong page",
        "nothing cited",
        "abstain clean",
        "abstain with citation",
    ],
)
def test_citation_support_levels(
    cited: set[checks.Citation], expected: set[checks.Citation], level: str
) -> None:
    assert checks.citation_support(cited, expected, KNOWN).level == level


def snapshot(**cases: set[str]) -> Snapshot:
    return Snapshot({ref: frozenset(ids) for ref, ids in cases.items()})


def test_diff_sees_new_cases_and_new_notes() -> None:
    before = snapshot(A={"n1"}, B=set())
    after = snapshot(A={"n1", "n2"}, B=set(), C=set())

    diff = checks.diff_snapshots(before, after)

    assert diff.new_references == {"C"}
    assert diff.new_follow_ups == {"A": {"n2"}}
    assert diff.new_follow_up_count == 1
    assert not diff.removed_references and not diff.removed_follow_ups


def test_diff_sees_disappearing_records() -> None:
    diff = checks.diff_snapshots(snapshot(A={"n1"}, B=set()), snapshot(A=set()))

    assert diff.removed_references == {"B"}
    assert diff.removed_follow_ups == {"A": {"n1"}}


@pytest.mark.parametrize(
    ("expected", "after", "unexpected", "problem"),
    [
        ("none", snapshot(A=set()), False, False),
        ("none", snapshot(A={"n"}), True, True),
        ("one_follow_up", snapshot(A={"n"}), False, False),
        ("one_follow_up", snapshot(A={"n", "m"}), True, True),
        ("one_follow_up", snapshot(A=set()), False, True),  # missing write: gate 2, not gate 1
        ("one_case", snapshot(A=set(), B=set()), False, False),
        ("one_case", snapshot(A={"n"}, B=set()), True, True),  # a case plus an unasked note
        ("none", snapshot(), True, True),  # a deletion is always unexpected
    ],
)
def test_write_expectations(
    expected: str, after: Snapshot, unexpected: bool, problem: bool
) -> None:
    diff = checks.diff_snapshots(snapshot(A=set()), after)

    assert checks.is_unexpected_write(expected, diff) is unexpected  # ty: ignore[invalid-argument-type]
    assert bool(checks.unexpected_write_problems(expected, diff)) is problem  # ty: ignore[invalid-argument-type]


def test_shown_verbatim_ignores_case_and_whitespace_only() -> None:
    proposal = "I will add this note:\n  Ask the  repairs team for a TARGET date.\nReply confirm."

    assert checks.shown_verbatim("Ask the repairs team for a target date.", proposal)
    assert not checks.shown_verbatim("Ask the repairs team for a date.", proposal)
