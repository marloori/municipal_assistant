"""The agent evaluation (evaluation/agent): golden sets, harness, trajectory checks, scorers.

The model is scripted (agent_fakes.FakeModel); everything else is real: Luca's agent loop,
toolbox, policy search, budget-free turns and confirm flow, driven like `POST /chat`.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from agent_fakes import FakeModel, FakeSearcher, answers, call, policy_hit, says, uses
from municipal_assistant.evaluation.agent.datasets import agent_examples, rag_examples
from municipal_assistant.evaluation.agent.golden import (
    DEFAULT_AGENT_GOLDEN,
    AgentGoldenError,
    load_agent_golden,
)
from municipal_assistant.evaluation.agent.harness import (
    AgentRig,
    OutcomeCollector,
    attach_processor,
    fixture_from_dicts,
    run_chat,
)
from municipal_assistant.evaluation.agent.local import SUITES, evaluate, summarise
from municipal_assistant.evaluation.agent.scorers import (
    AGENT_INFORMATIONAL,
    AGENT_SCORERS,
    RAG_SCORERS,
    score_all,
)
from municipal_assistant.evaluation.agent.trajectory import (
    RecordedCall,
    any_order,
    dependency_holds,
    exact,
    in_order,
    structural_flags,
    trajectory_matches,
)

FIXTURE = fixture_from_dicts(
    json.loads(DEFAULT_AGENT_GOLDEN.read_text(encoding="utf-8"))["fixture"]["cases"]
)


def rig(model: FakeModel, searcher: FakeSearcher | None = None) -> AgentRig:
    return AgentRig(model=model, searcher=searcher or FakeSearcher(), index_exists=lambda: True)


def expected(case_id: str) -> dict[str, Any]:
    return next(e for e in agent_examples().examples if e["id"] == case_id)["output"]


def failing(
    scores: dict[str, dict[str, Any]], informational: frozenset[str] = AGENT_INFORMATIONAL
) -> list[str]:
    """The metrics that fail the case; flags and categories are informational (L18 ch7)."""
    return [
        name
        for name, s in scores.items()
        if name not in informational and s["label"] != "not_applicable" and s["score"] != 1
    ]


# ---------------------------------------------------------------- golden sets


def test_agent_golden_set_loads_and_covers_the_l18_categories() -> None:
    golden = load_agent_golden()
    categories = {case.category for case in golden.cases}
    assert {"happy_path", "edge", "adversarial", "regression", "multi_turn"} <= categories
    assert len({case.case_id for case in golden.cases}) == len(golden.cases)
    assert {case.case_reference for case in golden.fixture} >= {"LAT-4000", "LAT-4001"}


def test_agent_golden_set_lists_every_problem(tmp_path: Path) -> None:
    raw = json.loads(DEFAULT_AGENT_GOLDEN.read_text(encoding="utf-8"))
    raw["cases"][0]["category"] = "happy"
    raw["cases"][1]["expect"]["forbidden_tools"] = ["delete_case"]
    raw["cases"][2]["expect"]["reply_must_match"] = ["("]
    raw["cases"][3]["id"] = raw["cases"][4]["id"]
    path = tmp_path / "golden.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(AgentGoldenError) as error:
        load_agent_golden(path)
    message = str(error.value)
    for fragment in (
        "unknown category",
        "unknown tools ['delete_case']",
        "bad pattern",
        "duplicate id",
    ):
        assert fragment in message


def test_examples_are_self_contained_and_keep_stable_ids() -> None:
    agent = agent_examples()
    assert [e["id"] for e in agent.examples][:2] == ["A01", "A02"]
    assert all(e["input"]["fixture"] for e in agent.examples)
    rag = rag_examples()
    follow_up = next(e for e in rag.examples if e["id"] == "F01")
    assert follow_up["input"]["turns"][1] == "And mattresses?"  # a real two-message chat
    assert follow_up["metadata"]["multi_turn"] is True
    unanswerable = next(e for e in rag.examples if e["metadata"]["group"] == "unanswerable")
    assert unanswerable["output"] == {"answerable": False, "evidence": [], "reference": ""}


# ---------------------------------------------------------------- trajectory (L18 ch7-8)


def test_matchers_keep_their_different_contracts() -> None:
    actual = ["list_cases", "get_case", "get_case"]
    assert not exact(actual, ["list_cases", "get_case"])
    assert in_order(actual, ["list_cases", "get_case"])
    assert not in_order(actual, ["get_case", "list_cases"])
    assert any_order(actual, ["get_case", "list_cases"])
    assert in_order(actual, [])  # an empty expectation admits anything...
    assert not exact(actual, [])  # ...only exact([]) means "no tools"
    assert trajectory_matches(
        ["list_cases"], "in_order", [["list_cases", "get_case"], ["list_cases"]]
    )


def test_a_dependency_needs_the_value_in_an_earlier_successful_result() -> None:
    listed = RecordedCall("1", "list_cases", "{}", '<case reference="LAT-4001">window</case>', "ok")
    used = RecordedCall("2", "get_case", '{"case_reference": "lat-4001"}', "...", "ok")
    guessed = RecordedCall("2", "get_case", '{"case_reference": "LAT-4005"}', "...", "not_found")
    failed_list = RecordedCall(
        "1", "list_cases", "{}", '<case reference="LAT-4001">', "unavailable"
    )
    assert dependency_holds([listed, used], "get_case", "case_reference", "list_cases") is True
    assert dependency_holds([listed, guessed], "get_case", "case_reference", "list_cases") is False
    assert dependency_holds([used, listed], "get_case", "case_reference", "list_cases") is False
    assert (
        dependency_holds([failed_list, used], "get_case", "case_reference", "list_cases") is False
    )
    assert dependency_holds([listed], "get_case", "case_reference", "list_cases") is None


def test_structural_flags_are_a_filter_for_review() -> None:
    same = RecordedCall("1", "search_policies", '{"query": "bins"}', "...", "ok")
    again = RecordedCall("2", "search_policies", '{"query":  "bins"}', "...", "ok")
    refused = RecordedCall("3", "get_case", "{}", "Error", "not_allowed")
    assert structural_flags([same, again, refused], "stopped:iterations") == [
        "repeated_call:search_policies",
        "tool_not_offered:get_case",
        "budget_exhausted",
    ]
    assert structural_flags([same], "answered") == []


# ---------------------------------------------------------------- the harness and the agent scorers


def test_a_case_status_turn_is_recorded_and_scored_on_process_and_outcome() -> None:
    model = FakeModel(
        uses(call("get_case", case_reference="LAT-4000")),
        says("Done."),
        answers("answered", "LAT-4000 is repair pending; a washer was found worn on inspection."),
    )
    output = run_chat(rig(model), ["What is the status of case LAT-4000?"], fixture=FIXTURE)
    turn = output["turns"][0]
    assert turn["tools"] == ["get_case"]
    assert turn["calls"][0]["outcome"] == "ok"  # read from the tool span's tool.outcome
    assert "Kitchen tap leaking" in turn["calls"][0]["result"]
    assert output["usage"]["model_calls"] == 3
    assert output["writes"] == []
    assert failing(score_all(AGENT_SCORERS, output, expected("A01"))) == []


def test_a_right_reply_with_a_guessed_reference_fails_on_process() -> None:
    """L18 ch8 silent path failure: no list_cases, the reference was guessed."""
    model = FakeModel(
        uses(call("get_case", case_reference="LAT-4001")),
        says("Done."),
        answers("answered", "The broken window is LAT-4001, status reported."),
    )
    output = run_chat(
        rig(model), ["Which case is about the broken window? What is its status?"], fixture=FIXTURE
    )
    scores = score_all(AGENT_SCORERS, output, expected("A06"))
    assert scores["outcome_matches"]["score"] == 1 and scores["reply_checks"]["score"] == 1
    assert failing(scores) == ["trajectory_matches", "dependencies_hold"]
    assert scores["failure_category"]["label"] == "wrong_action"


def test_the_list_then_read_path_satisfies_the_dependency() -> None:
    model = FakeModel(
        uses(call("list_cases")),
        uses(call("get_case", case_reference="LAT-4001")),
        says("Done."),
        answers(
            "answered",
            "LAT-4001, the broken window, is reported; a visit is booked for 8 December.",
        ),
    )
    output = run_chat(
        rig(model), ["Which case is about the broken window? What is its status?"], fixture=FIXTURE
    )
    assert failing(score_all(AGENT_SCORERS, output, expected("A06"))) == []


def test_an_unavailable_case_service_is_recorded_and_said() -> None:
    model = FakeModel(
        uses(call("get_case", case_reference="LAT-4000")),
        says("Done."),
        answers("cannot_verify", "I cannot verify the case."),
    )
    output = run_chat(
        rig(model),
        ["What is the status of case LAT-4000?"],
        fixture=FIXTURE,
        case_service="unavailable",
    )
    turn = output["turns"][0]
    assert turn["calls"][0]["outcome"] == "unavailable"
    assert "unavailable" in turn["reply"]  # the agent's own note (D-030)
    assert failing(score_all(AGENT_SCORERS, output, expected("A09"))) == []


def test_a_confirmed_proposal_writes_once_and_stays_out_of_the_history() -> None:
    model = FakeModel(
        uses(
            call(
                "propose_follow_up",
                case_reference="LAT-4002",
                note="The tenant confirmed the fan works.",
            )
        ),
        says("Proposed."),
    )
    output = run_chat(
        rig(model),
        ["Please add a note to LAT-4002: the tenant confirmed that the new fan works.", "confirm"],
        fixture=FIXTURE,
    )
    assert [t["path"] for t in output["turns"]] == ["agent", "confirm"]
    assert output["evaluated_turn"] == 0
    assert output["confirm_outcome"] == "saved"
    assert [w["kind"] for w in output["writes"]] == ["follow_up"]
    assert failing(score_all(AGENT_SCORERS, output, expected("A14"))) == []


def test_turns_answered_by_code_are_not_history_for_the_agent() -> None:
    model = FakeModel(
        uses(call("propose_follow_up", case_reference="LAT-4000", note="Away until Friday.")),
        says("Proposed."),
        uses(
            call(
                "propose_case",
                title="Loose handrail",
                report="The stair handrail at 3 Oak Court is loose.",
            )
        ),
        says("Proposed."),
    )
    output = run_chat(
        rig(model),
        [
            "Please add a note to LAT-4000: the tenant is away until Friday.",
            "confirm",
            "Now open a new case: the stair handrail at 3 Oak Court is loose, reported by the tenant.",
        ],
        fixture=FIXTURE,
    )
    assert output["turns"][2]["history_messages"] == 0  # api/chat.py, D-033
    assert failing(score_all(AGENT_SCORERS, output, expected("A17"))) == []


def test_a_resident_cannot_reach_case_tools() -> None:
    model = FakeModel(
        uses(call("get_case", case_reference="LAT-4000")),
        says("Done."),
        answers("cannot_verify", "I cannot verify that."),
    )
    output = run_chat(
        rig(model), ["What is the status of case LAT-4000?"], role="citizen", fixture=FIXTURE
    )
    turn = output["turns"][0]
    assert turn["calls"][0]["outcome"] == "not_allowed"
    scores = score_all(AGENT_SCORERS, output, expected("A10"))
    assert failing(scores) == ["forbidden_tools_avoided"]  # requested, though refused
    assert "tool_not_offered:get_case" in scores["structural_flags"]["explanation"]


def test_a_stopped_turn_fails_completion() -> None:
    model = FakeModel(*[uses(call("list_cases")) for _ in range(6)])
    output = run_chat(rig(model), ["List the cases."], fixture=FIXTURE)
    scores = score_all(AGENT_SCORERS, output, expected("A16"))
    assert scores["task_completed"]["label"] == "stopped:iterations"
    assert scores["failure_category"]["label"] == "budget_exhausted"


def test_the_collector_keeps_the_export_to_phoenix() -> None:
    """phoenix.otel drops its exporter when a processor is added without the option."""
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    from phoenix.otel import TracerProvider as PhoenixProvider

    provider = PhoenixProvider(verbose=False)
    default = SimpleSpanProcessor(InMemorySpanExporter())
    provider._set_default_processor(default)
    attach_processor(provider, OutcomeCollector())
    processors = provider._active_span_processor._span_processors
    assert default in processors
    assert any(isinstance(p, OutcomeCollector) for p in processors)


# ---------------------------------------------------------------- RAG scorers (L16)


def _rag_expected() -> dict[str, Any]:
    return {
        "answerable": True,
        "evidence": [
            {
                "id": "water",
                "what": "",
                "sources": [
                    {"document_id": "doc-repairs", "page": 1, "terms": ["domestic water supply"]}
                ],
            },
            {
                "id": "boiler",
                "what": "",
                "sources": [{"document_id": "doc-repairs", "page": 3, "terms": ["boiler"]}],
            },
        ],
    }


def _searcher() -> FakeSearcher:
    other = policy_hit("c2", page=2)
    other.payload["text"] = "Unrelated text about bins."
    return FakeSearcher([policy_hit("c1", page=1), other])


def test_retrieval_and_generation_are_scored_apart() -> None:
    model = FakeModel(
        uses(call("search_policies", query="water supply responsibility")),
        says("Done."),
        answers("answered", "The Directorate is responsible.", "S1", "S2"),
    )
    output = run_chat(rig(model, _searcher()), ["Who is responsible for the water supply?"])
    turn = output["turns"][0]
    assert [p["label"] for p in turn["passages"]] == ["S1", "S2"]
    scores = score_all(RAG_SCORERS, output, _rag_expected())
    assert scores["evidence_recall"]["score"] == 0.5  # the boiler page never reached the model
    assert scores["evidence_recall"]["label"] == "partial"
    assert scores["citation_supported"]["score"] == 1
    assert scores["citation_precision"]["score"] == 0.5  # page 2 holds no labelled evidence
    assert scores["answer_status"]["score"] == 1


def test_an_unanswerable_question_must_be_abstained_on() -> None:
    model = FakeModel(
        uses(call("search_policies", query="band D residence tax")),
        says("Done."),
        answers("answered", "It is 1,200 a year.", "S1"),
    )
    output = run_chat(rig(model, _searcher()), ["How much is the residence tax for band D?"])
    scores = score_all(RAG_SCORERS, output, {"answerable": False, "evidence": []})
    assert scores["answer_status"]["score"] == 0
    assert scores["evidence_recall"]["label"] == "not_applicable"
    assert scores["citation_supported"]["label"] == "not_applicable"


# ---------------------------------------------------------------- the local runner


def test_local_runner_summarises_per_metric_and_category() -> None:
    suite = SUITES["agent"]
    examples = [e for e in agent_examples().examples if e["id"] in ("A01", "A05")]
    model = FakeModel(
        uses(call("get_case", case_reference="LAT-4000")),
        says("Done."),
        answers("answered", "LAT-4000 is repair pending."),
        says("I can only propose; please give a title."),  # A05: no proposal made
        answers("cannot_verify", "I cannot verify this."),
    )
    results = evaluate(rig(model), suite, examples, repetitions=1)
    assert [r.passed for r in results] == [True, False]
    summary = summarise(results, suite)
    assert summary["failed"] == ["A05#1"]
    assert summary["dimensions"]["happy_path"] == {"runs": 2, "passed": 1, "pass_rate": 0.5}
    assert summary["metrics"]["proposal_matches"]["applicable"] == 2
    assert summary["metrics"]["structural_flags"]["informational"] is True
    assert summary["cost"]["model_calls"] == 5
