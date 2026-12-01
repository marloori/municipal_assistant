"""Shape of the evaluation-run trace (`evaluators` project) and the results
posted to the experiment. Own in-memory tracer: nothing leaves the process."""

from typing import Any

import pytest
from municipal_assistant.evaluation.run_trace import (
    score_experiment,
    summary_attributes,
    task_latency_attributes,
    trace_id_hex,
)
from opentelemetry.context import Context
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from phoenix.client.experiments import create_evaluator

# Ten cases in two dimensions, five each, as Phoenix returns examples (node ids).
EXAMPLES = [
    {
        "id": f"{dimension}-{i:03d}",
        "node_id": f"node-{dimension}-{i:03d}",
        "input": {"text": f"question {dimension} {i}"},
        "output": {"fields": {"amount": str(i)}, "urgency_level": "routine"},
        "metadata": {"case_id": f"{dimension}-{i:03d}", "dimension": dimension},
    }
    for dimension in ("extract", "urgency")
    for i in range(1, 6)
]


def _not_applicable() -> dict[str, Any]:
    return {"score": None, "label": "not_applicable", "explanation": "other dimension"}


@create_evaluator(name="contract_valid", kind="CODE")
def contract_valid(output: Any) -> bool:
    return isinstance(output, dict) and output.get("_contract_valid") is True


@create_evaluator(name="extraction_fields_match", kind="CODE")
def extraction_fields_match(
    output: Any, expected: Any, metadata: Any = None, **kwargs: object
) -> bool | dict[str, Any]:
    if (metadata or {}).get("dimension") != "extract":
        return _not_applicable()
    return isinstance(output, dict) and output.get("fields") == expected["fields"]


@create_evaluator(name="urgency_level_matches", kind="CODE")
def urgency_level_matches(
    output: Any, expected: Any, metadata: Any = None, **kwargs: object
) -> bool | dict[str, Any]:
    if (metadata or {}).get("dimension") != "urgency":
        return _not_applicable()
    return isinstance(output, dict) and output.get("urgency_level") == expected["urgency_level"]


EVALUATORS = [contract_valid, extraction_fields_match, urgency_level_matches]


def reference_output(example: dict[str, Any], **changes: Any) -> dict[str, Any]:
    return example["output"] | {"_contract_valid": True} | changes


def task_run(example: dict[str, Any], output: Any, error: str | None = None) -> dict:
    return {
        "id": f"run-{example['id']}",
        "dataset_example_id": example["node_id"],
        "output": output,
        "error": error,
        "trace_id": f"task-trace-{example['id']}",
        "start_time": "2026-11-28T10:00:00+00:00",
        "end_time": "2026-11-28T10:00:02+00:00",
    }


@pytest.fixture
def tracer_and_spans() -> tuple[Any, InMemorySpanExporter]:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return provider.get_tracer("test"), exporter


async def run_scoring(
    tracer_and_spans: tuple[Any, InMemorySpanExporter],
    runs: list[dict],
) -> tuple[Any, list[ReadableSpan], list[dict], str]:
    tracer, exporter = tracer_and_spans
    submitted: list[dict] = []

    async def submit(body: dict) -> None:
        submitted.append(body)

    root = tracer.start_span("evaluation.run", context=Context())
    summary = await score_experiment(
        task_runs=runs,
        examples=EXAMPLES,
        evaluators=EVALUATORS,
        tracer=tracer,
        root=root,
        submit=submit,
    )
    trace_id = trace_id_hex(root)
    root.end()
    return summary, list(exporter.get_finished_spans()), submitted, trace_id


def children(spans: list[ReadableSpan], parent: ReadableSpan) -> list[ReadableSpan]:
    return [s for s in spans if s.parent and s.parent.span_id == parent.context.span_id]


async def test_one_root_with_examples_and_evaluators_beneath(tracer_and_spans) -> None:
    runs = [task_run(ex, reference_output(ex)) for ex in EXAMPLES]
    runs.reverse()  # Phoenix returns runs in completion order
    summary, spans, submitted, trace_id = await run_scoring(tracer_and_spans, runs)

    roots = [s for s in spans if s.parent is None]
    assert [r.name for r in roots] == ["evaluation.run"]
    root = roots[0]
    assert {format(s.context.trace_id, "032x") for s in spans} == {trace_id}

    cases = children(spans, root)
    assert [c.name for c in cases] == [f"evaluation.example {e['id']}" for e in EXAMPLES]
    for case, example in zip(cases, EXAMPLES, strict=True):
        attrs = dict(case.attributes or {})
        assert attrs["evaluation.case_id"] == example["id"]
        assert attrs["evaluation.experiment_run_id"] == f"run-{example['id']}"
        assert attrs["evaluation.task_trace_id"] == f"task-trace-{example['id']}"
        evaluators = children(spans, case)
        assert [e.name for e in evaluators] == [f"Evaluation: {e.name}" for e in EVALUATORS]
        kinds = {dict(e.attributes or {})["openinference.span.kind"] for e in evaluators}
        assert kinds == {"EVALUATOR"}
        assert all(s.status.is_ok or s.status.is_unset for s in [case, *evaluators])

    assert summary.passed == 10 and summary.failed_cases == []
    # Each case is scored by contract_valid + its own dimension only.
    assert summary.evaluators["contract_valid"] == {
        "applicable": 10,
        "passed": 10,
        "errors": 0,
    }
    assert summary.evaluators["extraction_fields_match"]["applicable"] == 5
    assert summary.evaluators["urgency_level_matches"]["applicable"] == 5


async def test_results_are_posted_with_the_evaluation_trace(tracer_and_spans) -> None:
    runs = [task_run(ex, reference_output(ex)) for ex in EXAMPLES]
    _, _, submitted, trace_id = await run_scoring(tracer_and_spans, runs)

    assert len(submitted) == 30
    first = submitted[0]
    assert first["experiment_run_id"] == "run-extract-001"
    assert first["name"] == "contract_valid"
    assert first["annotator_kind"] == "CODE"
    assert first["result"] == {"score": 1.0, "label": "True"}
    assert first["metadata"] == {"case_id": "extract-001"}
    assert first["start_time"] <= first["end_time"]
    assert {body["trace_id"] for body in submitted} == {trace_id}
    skipped = [b for b in submitted if b["result"]["label"] == "not_applicable"]
    assert len(skipped) == 10  # one off-dimension evaluator per case


async def test_failures_are_red_and_located(tracer_and_spans) -> None:
    wrong, broken = EXAMPLES[5], EXAMPLES[9]  # urgency-001, urgency-005
    runs = [task_run(ex, reference_output(ex)) for ex in EXAMPLES]
    runs[5] = task_run(wrong, reference_output(wrong, urgency_level="urgent"))
    runs[9] = task_run(broken, {"_contract_valid": False, "_errors": ["not JSON"]})
    summary, spans, _, _ = await run_scoring(tracer_and_spans, runs)

    assert summary.failed_cases == ["urgency-001", "urgency-005"]
    case = next(s for s in spans if s.name == "evaluation.example urgency-001")
    assert not case.status.is_ok and not case.status.is_unset
    assert dict(case.attributes or {})["evaluation.failed_evaluators"] == ("urgency_level_matches",)
    failed_eval = next(
        s for s in children(spans, case) if s.name == "Evaluation: urgency_level_matches"
    )
    assert not failed_eval.status.is_unset and not failed_eval.status.is_ok
    # The off-dimension evaluator is not_applicable, not a failure.
    skipped = next(
        s for s in children(spans, case) if s.name == "Evaluation: extraction_fields_match"
    )
    assert skipped.status.is_unset or skipped.status.is_ok
    broken_case = next(s for s in spans if s.name == "evaluation.example urgency-005")
    failed_names = dict(broken_case.attributes or {})["evaluation.failed_evaluators"]
    assert isinstance(failed_names, tuple) and "contract_valid" in failed_names
    attrs = summary_attributes(summary)
    assert attrs["evaluation.cases_failed"] == 2
    assert attrs["evaluation.evaluator.contract_valid.pass_rate"] == 0.9


async def test_task_errors_are_failed_cases_without_scores(tracer_and_spans) -> None:
    runs = [task_run(ex, reference_output(ex)) for ex in EXAMPLES]
    runs[0] = task_run(EXAMPLES[0], None, error="authentication: 401")
    summary, spans, submitted, _ = await run_scoring(tracer_and_spans, runs)

    case = next(s for s in spans if s.name == "evaluation.example extract-001")
    assert children(spans, case) == []
    assert dict(case.attributes or {})["evaluation.task_error"] == "authentication: 401"
    assert "extract-001" in summary.failed_cases
    assert len(submitted) == 27  # nothing posted for the failed task


def test_task_latency_from_run_timestamps() -> None:
    runs = [task_run(ex, None) for ex in EXAMPLES[:3]]
    runs[2]["end_time"] = "2026-11-28T10:00:05+00:00"
    attrs = task_latency_attributes(runs)
    assert attrs["evaluation.task.latency_max_seconds"] == 5.0
    assert attrs["evaluation.task.latency_p50_seconds"] == 2.0
