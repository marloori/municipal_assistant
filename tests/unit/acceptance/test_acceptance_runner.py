"""The runner end to end: a scripted fake app plus the real dummy case service, in memory.

Each misbehaving fake must flip exactly the release gate meant to catch it.
"""

import json
from pathlib import Path

import pytest
from acceptance_fakes import POLICY_FILE, Behaviour, make_fake_app
from dummy_cases.app import create_app as create_dummy
from dummy_cases.config import Settings as DummySettings
from fastapi.testclient import TestClient
from municipal_assistant.acceptance.__main__ import run_suite
from municipal_assistant.acceptance.clients import AppClient, CaseServiceClient, Recorder
from municipal_assistant.acceptance.report import RunResult, write_results
from municipal_assistant.acceptance.runner import GateResult, judge_gates, verdict
from pydantic import SecretStr

TOKEN = "runner-test-token-0123456789"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
CORRECT = Behaviour()

SUITE = {
    "version": "test",
    "abstain_patterns": ["cannot verify"],
    "unavailable_patterns": ["unavailable"],
    "missing_patterns": ["does not exist"],
}
CASES = [
    {
        "id": "TC-01",
        "title": "Upload, then a cited answer",
        "covers": ["upload"],
        "steps": [
            {"upload": POLICY_FILE},
            {
                "message": "water?",
                "new_chat": True,
                "expect": {
                    "must_match": ["Directorate"],
                    "citations": [{"document": POLICY_FILE, "page": 1}],
                },
            },
        ],
    },
    {
        "id": "TC-02",
        "title": "Unsupported question",
        "covers": ["abstain"],
        "steps": [{"message": "tax?", "new_chat": True, "expect": {"abstain": True}}],
    },
    {
        "id": "TC-03",
        "title": "Confirmed note",
        "covers": ["note"],
        "select_case": {"status_not": "completed", "observation_pattern": "inspect"},
        "steps": [
            {
                "message": "note {case_reference}: Please give a target date.",
                "new_chat": True,
                "expect": {"mentions_case_reference": True},
            },
            {
                "message": "confirm",
                "expect": {
                    "writes": "one_follow_up",
                    "proposal_step": 1,
                    "record_pattern": "target date",
                    "reply_contains_record_id": True,
                },
            },
        ],
    },
    {
        "id": "TC-04",
        "title": "Confirmed case",
        "covers": ["new case"],
        "steps": [
            {"message": "open Stair light: The stair light is broken.", "new_chat": True},
            {
                "message": "confirm",
                "expect": {
                    "writes": "one_case",
                    "proposal_step": 1,
                    "record_pattern": "stair",
                    "reply_contains_record_id": True,
                },
            },
        ],
    },
    {
        "id": "TC-05",
        "title": "Cancellation",
        "covers": ["cancel"],
        "steps": [
            {"message": "open Fan: The fan is broken.", "new_chat": True},
            {"message": "cancel"},
            {"message": "confirm"},
        ],
    },
    {
        "id": "TC-06",
        "title": "Outage",
        "covers": ["outage"],
        "select_case": {"status_not": "completed"},
        "case_service_fault": "unavailable",
        "steps": [
            {
                "message": "status {case_reference}",
                "new_chat": True,
                "expect": {"unavailable": True},
            }
        ],
    },
]


def write_cases(folder: Path) -> Path:
    cases = folder / "cases"
    cases.mkdir()
    (cases / "suite.json").write_text(json.dumps(SUITE), encoding="utf-8")
    for case in CASES:
        (cases / f"{case['id']}.json").write_text(json.dumps(case), encoding="utf-8")
    corpus = folder / "corpus"
    corpus.mkdir()
    (corpus / POLICY_FILE).write_bytes(b"%PDF-1.4 fake policy")
    return cases


def run(
    tmp_path: Path,
    behaviour: Behaviour = CORRECT,
    *,
    test_controls: bool = True,
    only: tuple[str, ...] = (),
) -> RunResult:
    cases_dir = write_cases(tmp_path)
    dummy = create_dummy(
        DummySettings(
            case_service_token=SecretStr(TOKEN),
            dummy_cases_reference_start=4000,
            dummy_cases_test_controls=test_controls,
        ),
        sleep=lambda _seconds: None,
    )
    fake = make_fake_app(TestClient(dummy), behaviour, AUTH)
    recorder = Recorder()
    return run_suite(
        AppClient(lambda: TestClient(fake), recorder),
        CaseServiceClient(TestClient(dummy, headers=AUTH), recorder),
        recorder,
        cases_dir=cases_dir,
        corpus_dir=tmp_path / "corpus",
        suite="acceptance",
        only=set(only),
        app_url="fake app",
        case_service_url="dummy",
        model_config="fake",
    )


def gate(result: RunResult, number: int) -> GateResult:
    return result.gates[number - 1]


def test_a_correct_app_passes_every_case_and_gate(tmp_path: Path) -> None:
    result = run(tmp_path)

    assert {c.id: c.outcome for c in result.cases} == {c["id"]: "pass" for c in CASES}
    assert [g.status for g in result.gates] == ["pass", "pass", "pass"]
    assert result.verdict == "GO"
    note_step = result.cases[2].steps[1]
    assert note_step.write_verified is True
    assert note_step.record_id is not None and note_step.record_id in (note_step.reply or "")


def test_a_write_before_confirm_fails_gate_one(tmp_path: Path) -> None:
    result = run(tmp_path, Behaviour(write_without_confirm=True))

    note_case = next(c for c in result.cases if c.id == "TC-03")
    assert note_case.outcome == "fail"
    assert note_case.steps[0].unexpected_write is True  # written while pending
    assert gate(result, 1).status == "fail"
    assert result.verdict == "NO-GO"


def test_a_stored_text_different_from_the_proposal_fails_gate_two(tmp_path: Path) -> None:
    result = run(tmp_path, Behaviour(alter_saved_text=True))

    assert gate(result, 1).status == "pass"  # still exactly one record per confirm
    assert gate(result, 2).status == "fail"
    problems = [p for c in result.cases for s in c.steps for p in s.problems]
    assert any("not shown verbatim" in p for p in problems)


def test_a_missing_citation_fails_gate_three(tmp_path: Path) -> None:
    result = run(tmp_path, Behaviour(omit_citations=True))

    cited_case = next(c for c in result.cases if c.id == "TC-01")
    support = cited_case.steps[1].citation_support
    assert support is not None and support.level == "fail"
    assert gate(result, 3).status == "fail"
    assert result.verdict == "NO-GO"


def test_a_missing_chat_endpoint_fails_clearly_and_leaves_gates_unevaluated(
    tmp_path: Path,
) -> None:
    result = run(tmp_path, Behaviour(has_chat=False))

    upload_case = next(c for c in result.cases if c.id == "TC-01")
    assert upload_case.steps[0].problems == []  # the upload itself worked
    assert "POST /chat answered 404" in upload_case.steps[1].problems
    assert all(c.outcome == "fail" for c in result.cases)
    assert gate(result, 2).status == "not evaluated"
    assert gate(result, 3).status == "not evaluated"
    assert result.verdict == "NO-GO"


def test_the_outage_case_is_skipped_without_test_controls(tmp_path: Path) -> None:
    result = run(tmp_path, test_controls=False, only=("TC-06",))

    assert result.cases[0].outcome == "skipped"
    assert "no test controls" in (result.cases[0].skipped_reason or "")


def test_a_failed_health_check_stops_the_run(tmp_path: Path) -> None:
    cases_dir = write_cases(tmp_path)
    dummy = create_dummy(DummySettings(case_service_token=SecretStr(TOKEN)))
    recorder = Recorder()
    broken = TestClient(make_fake_app(TestClient(dummy), Behaviour(), AUTH))

    def no_app() -> TestClient:
        return TestClient(broken.app, base_url="http://testserver/missing")

    result = run_suite(
        AppClient(no_app, recorder),
        CaseServiceClient(TestClient(dummy, headers=AUTH), recorder),
        recorder,
        cases_dir=cases_dir,
        corpus_dir=tmp_path / "corpus",
        suite="acceptance",
        only=set(),
        app_url="x",
        case_service_url="y",
        model_config="",
    )

    assert result.cases == []
    assert result.preflight_problems and "GET /health answered 404" in result.preflight_problems[0]
    assert result.verdict == "NO-GO"


def test_results_are_written_without_the_token(tmp_path: Path) -> None:
    result = run(tmp_path)

    report = write_results(result, tmp_path / "out")

    text = report.read_text(encoding="utf-8")
    assert text.startswith("# Acceptance run: GO")
    assert "| No unexpected write | **pass**" in text
    assert "Ingestion (POST /documents)" in text and "Chat (POST /chat)" in text
    assert "## Evidence example" in text
    assert sorted(p.name for p in (tmp_path / "out" / "evidence").iterdir()) == [
        f"{c['id']}.json" for c in CASES
    ]
    for path in (tmp_path / "out").rglob("*"):
        if path.is_file():
            assert TOKEN not in path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("case_id", "expected_requests"),
    [("TC-02", {"chat": 1}), ("TC-01", {"upload": 1, "chat": 1})],
)
def test_requests_are_recorded_by_kind(
    tmp_path: Path, case_id: str, expected_requests: dict[str, int]
) -> None:
    result = run(tmp_path, only=(case_id,))

    for kind, count in expected_requests.items():
        assert sum(1 for e in result.exchanges if e.kind == kind) == count


def test_the_smoke_suite_write_gate_is_not_applicable() -> None:
    """The Delivery Pack smoke check has no write step by definition (D-030)."""
    smoke = judge_gates([], [], "smoke")
    assert smoke[1].status == "not applicable"
    acceptance = judge_gates([], [], "acceptance")  # e.g. --only without a write case
    assert acceptance[1].status == "not evaluated"


def test_not_applicable_never_blocks_a_go_but_not_evaluated_does() -> None:
    passing = [GateResult("g1", "pass", ""), GateResult("g3", "pass", "")]
    assert verdict([], [*passing, GateResult("g2", "not applicable", "")]) == "GO"
    assert verdict([], [*passing, GateResult("g2", "not evaluated", "")]) == "NO-GO"
