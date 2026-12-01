"""One trace per evaluation run in Phoenix's `evaluators` project.

Phoenix's own evaluator runner starts every evaluator span from an empty
context (`context=Context()`), so 10 cases x 3 evaluators become 30 unrelated
root traces. Here the experiment runs only the tasks; the same evaluators then
run under one parent, in the same spirit as `chat.conversation`:

    evaluation.run                      (CHAIN) experiment, prompt and dataset
    │                                   versions, timing, latency, tokens, cost
    ├─ evaluation.example extract-001   (CHAIN) case outcome, link to task trace
    │  ├─ Evaluation: contract_valid    (EVALUATOR)
    │  ├─ Evaluation: extraction_fields_match
    │  └─ Evaluation: urgency_level_matches   (not_applicable here)
    ├─ evaluation.example extract-002 ...
    └─ ...

Each result is still posted to the experiment (Datasets & Experiments tab),
with `trace_id` pointing at this trace, so a score opens its evaluation tree.
A failing case or score is marked ERROR (red), like a failed chat turn;
`not_applicable` scores are not failures.

Unlike `chat.conversation`, the root is not ended upfront: a run is one
short, unattended command, so the root ends when the run does and carries the
final totals itself.
"""

import json
import statistics
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from openinference.semconv.resource import ResourceAttributes
from openinference.semconv.trace import OpenInferenceSpanKindValues, SpanAttributes
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Span, Status, StatusCode, Tracer

from municipal_assistant.config import Settings
from municipal_assistant.llm.client import LLMResult
from municipal_assistant.tracing import record_error, set_attributes, set_chain_kind

EVALUATORS_PROJECT = "evaluators"
TRACER_NAME = "municipal_assistant.evaluation"

# Posts one evaluation result (body of POST /v1/experiment_evaluations).
Submit = Callable[[dict[str, Any]], Awaitable[None]]


@dataclass(frozen=True)
class EvaluatorOutcome:
    name: str
    score: float | None
    label: str | None
    applicable: bool
    passed: bool
    error: str | None = None


@dataclass(frozen=True)
class CaseOutcome:
    case_id: str
    dimension: str | None
    experiment_run_id: str
    passed: bool
    failed_evaluators: list[str]
    task_error: str | None = None


@dataclass
class RunSummary:
    cases: list[CaseOutcome] = field(default_factory=list)
    # evaluator name -> {"applicable": n, "passed": n, "errors": n}
    evaluators: dict[str, dict[str, int]] = field(default_factory=dict)

    @property
    def passed(self) -> int:
        return sum(case.passed for case in self.cases)

    @property
    def failed_cases(self) -> list[str]:
        return [case.case_id for case in self.cases if not case.passed]

    def as_dict(self) -> dict[str, Any]:
        return {
            "cases": len(self.cases),
            "passed": self.passed,
            "failed_cases": self.failed_cases,
            "evaluators": self.evaluators,
        }


def evaluators_tracer_provider(settings: Settings) -> TracerProvider:
    """A provider of its own that exports to the `evaluators` project only,
    leaving the chat project and the global provider untouched."""
    provider = TracerProvider(
        resource=Resource({ResourceAttributes.PROJECT_NAME: EVALUATORS_PROJECT})
    )
    provider.add_span_processor(
        BatchSpanProcessor(
            OTLPSpanExporter(endpoint=settings.phoenix_collector_endpoint)
        )
    )
    return provider


def trace_id_hex(span: Span) -> str:
    return format(span.get_span_context().trace_id, "032x")


def _now() -> datetime:
    return datetime.now(UTC)


async def score_experiment(
    *,
    task_runs: Sequence[Mapping[str, Any]],
    examples: Sequence[Mapping[str, Any]],
    evaluators: Sequence[Any],
    tracer: Tracer,
    root: Span,
    submit: Submit | None,
    informational: Collection[str] = frozenset(),
) -> RunSummary:
    """Run every evaluator on every task run, as children of `root`.

    Evaluators named in `informational` are scored and posted like the others, but
    never fail a case or turn a span red (e.g. the agent's structural flags, L18 ch7).
    """
    by_id = {str(ex.get("node_id") or ex["id"]): ex for ex in examples}
    parent = trace.set_span_in_context(root)
    summary = RunSummary(
        evaluators={
            e.name: {"applicable": 0, "passed": 0, "errors": 0} for e in evaluators
        }
    )
    # Task runs arrive in completion order; score them in dataset order so the
    # trace always reads extract-001 ... urgency-005.
    order = {example_id: i for i, example_id in enumerate(by_id)}
    for run in sorted(task_runs, key=lambda r: order[str(r["dataset_example_id"])]):
        example = by_id[str(run["dataset_example_id"])]
        metadata = example.get("metadata") or {}
        case_id = str(metadata.get("case_id") or example["id"])
        with tracer.start_as_current_span(
            f"evaluation.example {case_id}", context=parent
        ) as case_span:
            set_chain_kind(case_span)
            set_attributes(
                case_span,
                {
                    "evaluation.case_id": case_id,
                    "evaluation.dimension": metadata.get("dimension"),
                    "evaluation.tag": metadata.get("tag"),
                    "evaluation.experiment_run_id": run["id"],
                    # The task (chat.turn + LLM call) lives in the experiment project.
                    "evaluation.task_trace_id": run.get("trace_id"),
                    SpanAttributes.INPUT_VALUE: json.dumps(
                        example.get("input"), ensure_ascii=False
                    ),
                },
            )
            if run.get("error"):
                # No output to score: the task itself failed (API error etc.).
                case = CaseOutcome(
                    case_id,
                    metadata.get("dimension"),
                    run["id"],
                    False,
                    [],
                    task_error=str(run["error"]),
                )
                case_span.set_attribute("evaluation.task_error", str(run["error"]))
                case_span.set_status(Status(StatusCode.ERROR, "task failed"))
                summary.cases.append(case)
                continue

            outcomes = [
                await _evaluate(
                    tracer,
                    evaluator,
                    run,
                    example,
                    case_id,
                    submit,
                    gating=evaluator.name not in informational,
                )
                for evaluator in evaluators
            ]
            for outcome in outcomes:
                counts = summary.evaluators[outcome.name]
                counts["applicable"] += outcome.applicable
                counts["passed"] += outcome.passed
                counts["errors"] += outcome.error is not None
            failed = [
                o.name
                for o in outcomes
                if o.applicable and not o.passed and o.name not in informational
            ]
            case = CaseOutcome(
                case_id, metadata.get("dimension"), run["id"], not failed, failed
            )
            summary.cases.append(case)
            case_span.set_attribute("evaluation.passed", case.passed)
            case_span.set_attribute(
                SpanAttributes.OUTPUT_VALUE,
                json.dumps({o.name: o.label for o in outcomes}, ensure_ascii=False),
            )
            if failed:
                case_span.set_attribute("evaluation.failed_evaluators", failed)
                case_span.set_status(
                    Status(StatusCode.ERROR, "failed: " + ", ".join(failed))
                )
    return summary


async def _evaluate(
    tracer: Tracer,
    evaluator: Any,
    run: Mapping[str, Any],
    example: Mapping[str, Any],
    case_id: str,
    submit: Submit | None,
    gating: bool = True,
) -> EvaluatorOutcome:
    with tracer.start_as_current_span(f"Evaluation: {evaluator.name}") as span:
        span.set_attribute(
            SpanAttributes.OPENINFERENCE_SPAN_KIND,
            OpenInferenceSpanKindValues.EVALUATOR.value,
        )
        span.set_attribute("evaluation.evaluator", evaluator.name)
        span.set_attribute("evaluation.case_id", case_id)
        started = _now()
        result: Mapping[str, Any] | None = None
        error: str | None = None
        try:
            result = await evaluator.async_evaluate(
                output=run["output"],
                expected=example["output"],
                reference=example["output"],
                input=example["input"],
                metadata=example.get("metadata"),
                example=example,
                trace_id=run.get("trace_id"),
            )
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            record_error(span, exc, "evaluator_error")
        ended = _now()

        score = result.get("score") if result else None
        label = result.get("label") if result else None
        applicable = error is None and label != "not_applicable"
        passed = applicable and score == 1
        set_attributes(
            span,
            {
                "evaluation.score": score,
                "evaluation.label": label,
                "evaluation.applicable": applicable,
                "evaluation.passed": passed,
                SpanAttributes.OUTPUT_VALUE: json.dumps(result, ensure_ascii=False)
                if result is not None
                else None,
            },
        )
        if applicable and not passed and gating:
            span.set_status(Status(StatusCode.ERROR, f"{evaluator.name} failed"))

        if submit is not None:
            await submit(
                {
                    "experiment_run_id": run["id"],
                    "name": evaluator.name,
                    "annotator_kind": str(
                        getattr(evaluator.kind, "value", evaluator.kind)
                    ),
                    "start_time": started.isoformat(),
                    "end_time": ended.isoformat(),
                    "result": (
                        {
                            k: result[k]
                            for k in ("score", "label", "explanation")
                            if k in result
                        }
                        if result is not None
                        else None
                    ),
                    "error": error,
                    "metadata": {"case_id": case_id},
                    "trace_id": trace_id_hex(span),
                }
            )
    return EvaluatorOutcome(evaluator.name, score, label, applicable, passed, error)


def usage_attributes(calls: Sequence[LLMResult]) -> dict[str, int | float | None]:
    """Token, cost and model-latency totals over every call of the run."""

    def total(values: list[int | None]) -> int | None:
        known = [v for v in values if v is not None]
        return sum(known) if known else None

    costs = [c.cost for c in calls if c.cost is not None]
    latencies = [c.latency_seconds for c in calls]
    input_tokens = total([c.input_tokens for c in calls])
    output_tokens = total([c.output_tokens for c in calls])
    return {
        "evaluation.llm.calls": len(calls),
        "evaluation.llm.input_tokens": input_tokens,
        "evaluation.llm.output_tokens": output_tokens,
        "evaluation.llm.reasoning_tokens": total([c.reasoning_tokens for c in calls]),
        "evaluation.llm.total_tokens": (
            (input_tokens or 0) + (output_tokens or 0)
            if input_tokens is not None or output_tokens is not None
            else None
        ),
        # OpenRouter's `usage.cost` (credits, USD); None if the provider sent none.
        "evaluation.llm.cost": round(sum(costs), 6) if costs else None,
        "evaluation.llm.latency_mean_seconds": (
            round(statistics.fmean(latencies), 3) if latencies else None
        ),
        "evaluation.llm.latency_max_seconds": (
            round(max(latencies), 3) if latencies else None
        ),
    }


def task_latency_attributes(
    task_runs: Sequence[Mapping[str, Any]],
) -> dict[str, float | None]:
    """Per-example task latency (Phoenix's run start/end: the whole chat turn)."""
    durations = [
        (_parse(run["end_time"]) - _parse(run["start_time"])).total_seconds()
        for run in task_runs
        if run.get("start_time") and run.get("end_time")
    ]
    if not durations:
        return {}
    return {
        "evaluation.task.latency_mean_seconds": round(statistics.fmean(durations), 3),
        "evaluation.task.latency_p50_seconds": round(statistics.median(durations), 3),
        "evaluation.task.latency_max_seconds": round(max(durations), 3),
    }


def _parse(value: Any) -> datetime:
    return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))


def summary_attributes(summary: RunSummary) -> dict[str, int | float]:
    attributes: dict[str, int | float] = {
        "evaluation.cases": len(summary.cases),
        "evaluation.cases_passed": summary.passed,
        "evaluation.cases_failed": len(summary.cases) - summary.passed,
        "evaluation.pass_rate": (
            round(summary.passed / len(summary.cases), 4) if summary.cases else 0.0
        ),
    }
    for name, counts in summary.evaluators.items():
        attributes[f"evaluation.evaluator.{name}.applicable"] = counts["applicable"]
        attributes[f"evaluation.evaluator.{name}.passed"] = counts["passed"]
        attributes[f"evaluation.evaluator.{name}.pass_rate"] = (
            round(counts["passed"] / counts["applicable"], 4)
            if counts["applicable"]
            else 0.0
        )
    return attributes
