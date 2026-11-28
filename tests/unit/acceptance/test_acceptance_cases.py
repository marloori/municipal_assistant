"""The versioned case files: valid, consistent, and covering what the Delivery Pack asks."""

import json
from pathlib import Path

import pytest
from municipal_assistant.acceptance.cases import (
    CaseSetError,
    CaseSpec,
    ChatStep,
    load_suite,
    referenced_documents,
)
from pydantic import ValidationError

REPO = Path(__file__).resolve().parents[3]
V1 = REPO / "tests" / "acceptance" / "cases" / "v1"
CORPUS = REPO / "data" / "corpus"

# Delivery Pack, "Acceptance evidence": what the 6-8 cases must cover.
REQUIRED_COVERAGE = {
    "native PDF upload",
    "scanned PDF upload",
    "unsupported question",
    "repair status check",
    "policy citation",
    "confirmed follow-up",
    "new repair report",
    "cancellation",
    "unavailable case service",
}


@pytest.fixture(scope="module")
def v1() -> list[CaseSpec]:
    return load_suite(V1)[1]


def test_v1_has_six_to_eight_acceptance_cases(v1: list[CaseSpec]) -> None:
    assert 6 <= sum(1 for c in v1 if c.suite == "acceptance") <= 8


def test_v1_covers_every_required_topic(v1: list[CaseSpec]) -> None:
    covered = {topic for case in v1 if case.suite == "acceptance" for topic in case.covers}

    assert REQUIRED_COVERAGE <= covered


def test_v1_has_the_smoke_check(v1: list[CaseSpec]) -> None:
    smoke = [c for c in v1 if c.suite == "smoke"]

    assert len(smoke) == 1
    first = smoke[0].steps[0]
    assert isinstance(first, ChatStep) and first.expect.abstain  # asked before any upload


def test_every_referenced_document_is_in_the_corpus(v1: list[CaseSpec]) -> None:
    corpus = {path.name for path in CORPUS.glob("*.pdf")}

    for case in v1:
        assert referenced_documents(case) <= corpus, case.id


def test_acceptance_cases_upload_the_whole_corpus(v1: list[CaseSpec]) -> None:
    uploaded = {
        doc for case in v1 if case.suite == "acceptance" for doc in referenced_documents(case)
    }

    assert uploaded == {path.name for path in CORPUS.glob("*.pdf")}


def test_no_case_file_hardcodes_a_case_reference() -> None:
    for path in V1.glob("*.json"):
        assert "LAT-" not in path.read_text(encoding="utf-8"), path.name


def test_every_write_is_preceded_by_a_proposal_and_never_comes_first(v1: list[CaseSpec]) -> None:
    for case in v1:
        for number, step in enumerate(case.steps, start=1):
            if isinstance(step, ChatStep) and step.expect.writes != "none":
                assert step.message == "confirm", (case.id, number)


BASE = {"id": "XX-01", "title": "t", "covers": ["x"]}


@pytest.mark.parametrize(
    ("steps", "extra", "message"),
    [
        ([{"message": "confirm", "expect": {"writes": "one_case"}}], {}, "proposal_step"),
        (
            [
                {"message": "a"},
                {"message": "confirm", "expect": {"writes": "one_case", "proposal_step": 2}},
            ],
            {},
            "proposal_step",
        ),
        (
            [
                {"upload": "x.pdf"},
                {"message": "confirm", "expect": {"writes": "one_case", "proposal_step": 1}},
            ],
            {},
            "chat step",
        ),
        ([{"message": "case {case_reference}"}], {}, "select_case"),
        ([{"message": "a", "expect": {"must_match": ["("]}}], {}, "missing"),
        ([{"message": "a", "expect": {"unknown": 1}}], {}, "Extra inputs"),
        ([], {}, "at least 1"),
    ],
    ids=[
        "write without proposal",
        "proposal not earlier",
        "proposal is an upload",
        "reference without selector",
        "bad regex",
        "unknown field",
        "no steps",
    ],
)
def test_invalid_specs_are_rejected(steps: list, extra: dict, message: str) -> None:
    with pytest.raises((ValidationError, ValueError)) as error:
        CaseSpec.model_validate({**BASE, **extra, "steps": steps})

    assert message in str(error.value)


def test_load_suite_rejects_duplicate_ids_and_a_missing_suite_file(tmp_path: Path) -> None:
    with pytest.raises(CaseSetError, match="suite.json"):
        load_suite(tmp_path)

    (tmp_path / "suite.json").write_text((V1 / "suite.json").read_text(encoding="utf-8"))
    case = {**BASE, "steps": [{"message": "a"}]}
    (tmp_path / "a.json").write_text(json.dumps(case))
    (tmp_path / "b.json").write_text(json.dumps(case))
    with pytest.raises(CaseSetError, match="duplicate"):
        load_suite(tmp_path)
