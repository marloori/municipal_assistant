"""The agent and RAG suites as Phoenix experiments ("Datasets & Experiments" tab).

The same flow as the terminal chat's evaluation (`evaluation/phoenix_cli.py`), reusing
its parts:

- the dataset is uploaded with stable example ids, and a new Phoenix version is made
  only when a case changed (`phoenix_registry.upload_examples`);
- the agent's prompt (system prompt, both final instructions and the tool specs) is
  stored in the prompt hub as `municipal-assistant-agent`, versioned by content hash;
- every run is pinned to a dataset version and records its provenance (model, prompt,
  retrieval, budget, git commit) as experiment metadata (L16 ch6);
- the agent's own spans (`agent.run`, tools, `retrieval.search`, LLM calls) are attached
  to each experiment run, so a score opens the trace of the turn it judged;
- the scores run under one `evaluation.run` trace in the `evaluators` project
  (`run_trace.score_experiment`), with informational metrics that never fail a case.
"""

import asyncio
import json
import statistics
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from time import perf_counter
from typing import Any

import httpx
from openinference.semconv.trace import SpanAttributes
from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.trace import Status, StatusCode
from phoenix.client import AsyncClient
from phoenix.client.experiments import create_evaluator

from municipal_assistant.agent.prompt import (
    FINAL_INSTRUCTION,
    FINAL_INSTRUCTION_NO_PASSAGES,
    PROMPT_VERSION,
    SYSTEM_PROMPT,
)
from municipal_assistant.agent.tools import STAFF_TOOLS, tool_specs
from municipal_assistant.config import Settings
from municipal_assistant.evaluation.agent.datasets import Examples
from municipal_assistant.evaluation.agent.harness import (
    outcome_collector,
    rig_from_settings,
)
from municipal_assistant.evaluation.agent.local import Suite, run_example
from municipal_assistant.evaluation.agent.scorers import Scorer
from municipal_assistant.evaluation.phoenix_registry import (
    DatasetSync,
    sync_prompt,
    upload_examples,
)
from municipal_assistant.evaluation.provenance import code_state
from municipal_assistant.evaluation.run_trace import (
    EVALUATORS_PROJECT,
    TRACER_NAME,
    RunSummary,
    evaluators_tracer_provider,
    score_experiment,
    summary_attributes,
    task_latency_attributes,
    trace_id_hex,
)
from municipal_assistant.prompts.loader import PromptTemplate
from municipal_assistant.retrieval.search import RetrievalConfig
from municipal_assistant.tracing import (
    record_error,
    set_attributes,
    set_chain_kind,
    setup_tracing,
    shutdown_tracing,
)

AGENT_PROMPT_IDENTIFIER = "municipal-assistant-agent"
AGENT_PROMPT_SOURCE = "app/src/municipal_assistant/agent/prompt.py + agent/tools.py"
TASK_TIMEOUT_S = (
    900  # a multi-turn chat on a local model; each turn has its own deadline
)


def agent_prompt() -> PromptTemplate:
    """Everything the agent is told, as one text; its content hash is the version.

    `PROMPT_VERSION` (agent-v3) is Luca's label; the hash also changes when only a tool
    description changes, which the label may not.
    """
    text = "\n\n".join(
        [
            SYSTEM_PROMPT,
            "--- final instruction (with passages) ---\n" + FINAL_INSTRUCTION,
            "--- final instruction (no passages) ---\n" + FINAL_INSTRUCTION_NO_PASSAGES,
            "--- tools ---\n"
            + json.dumps(tool_specs(STAFF_TOOLS), indent=1, sort_keys=True),
        ]
    )
    return PromptTemplate(name=PROMPT_VERSION, text=text)


def agent_provenance(settings: Settings, prompt: PromptTemplate) -> dict[str, Any]:
    """What a run was made of (L16 ch5-6): change any of these and scores may move."""
    from datetime import UTC, datetime

    return {
        "prompt_name": PROMPT_VERSION,
        "prompt_version": prompt.version,
        "model": settings.llm_model,
        "model_base_url": settings.llm_base_url,
        "chat_extra_body": settings.chat_extra_body,
        "chat_max_iterations": settings.chat_max_iterations,
        "chat_deadline_s": settings.chat_deadline_s,
        "context_window": settings.context_window,
        "max_output_tokens": settings.max_output_tokens,
        "retrieved_context_budget": settings.retrieved_context_budget,
        "embedding_model": settings.embedding_model,
        "retrieval": json.dumps(
            asdict(RetrievalConfig.from_settings(settings)), default=str
        ),
        **code_state(),
        "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def phoenix_evaluators(scorers: Mapping[str, Scorer]) -> list[Any]:
    """Each pure scorer as a Phoenix CODE evaluator with the same name."""

    def wrap(name: str, scorer: Scorer) -> Any:
        @create_evaluator(name=name, kind="CODE")
        def evaluate(
            output: Mapping[str, Any], expected: Mapping[str, Any]
        ) -> dict[str, Any]:
            return scorer(output or {}, expected or {})

        return evaluate

    return [wrap(name, scorer) for name, scorer in scorers.items()]


async def upload(settings: Settings, examples: Examples) -> DatasetSync:
    client = AsyncClient(base_url=settings.phoenix_base_url)
    return await upload_examples(
        client, examples.name, examples.examples, description=examples.description
    )


@dataclass(frozen=True)
class ExperimentResult:
    experiment_id: str
    experiment_url: str | None
    metadata: dict[str, Any]
    summary: RunSummary
    attributes: dict[str, Any]
    duration_seconds: float
    trace_id: str | None


def usage_totals(task_runs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Cost counters over the runs, kept apart (L18 ch8); tokens unknown if any are."""
    usage = [(r.get("output") or {}).get("usage") or {} for r in task_runs]
    tokens = [u.get(k) for u in usage for k in ("prompt_tokens", "completion_tokens")]
    calls = [int(u.get("model_calls") or 0) for u in usage]
    return {
        "evaluation.agent.model_calls": sum(calls),
        "evaluation.agent.model_calls_mean": round(statistics.fmean(calls), 3)
        if calls
        else None,
        "evaluation.agent.tool_calls": sum(
            int(u.get("tool_calls") or 0) for u in usage
        ),
        "evaluation.agent.total_tokens": (
            None
            if not tokens or any(t is None for t in tokens)
            else sum(t for t in tokens if t)
        ),
        "evaluation.agent.model_seconds": round(
            sum(float(u.get("model_seconds") or 0) for u in usage), 3
        ),
    }


def dimension_attributes(summary: RunSummary) -> dict[str, Any]:
    """Pass rate per category (L16 ch3: a good mean can hide a failing category)."""
    groups: dict[str, list[bool]] = defaultdict(list)
    for case in summary.cases:
        groups[case.dimension or "none"].append(case.passed)
    attributes: dict[str, Any] = {}
    for name, passed in sorted(groups.items()):
        attributes[f"evaluation.dimension.{name}.runs"] = len(passed)
        attributes[f"evaluation.dimension.{name}.pass_rate"] = round(
            sum(passed) / len(passed), 4
        )
    return attributes


async def run_experiment(
    settings: Settings,
    suite: Suite,
    *,
    dataset_name: str,
    dataset_version: str | None,
    purpose: str,
    experiment_name: str | None,
    notes: str | None = None,
    dry_run: bool | int,
    concurrency: int,
    repetitions: int,
) -> ExperimentResult:
    client = AsyncClient(base_url=settings.phoenix_base_url)
    prompt = agent_prompt()
    prompt_sync = await sync_prompt(
        client,
        prompt,
        settings,
        create=not dry_run,  # a dry run leaves no records behind
        identifier=AGENT_PROMPT_IDENTIFIER,
        model_name=settings.llm_model,
        prompt_description="The chat agent's instructions and tool specs (POST /chat).",
        source=AGENT_PROMPT_SOURCE,
    )
    dataset = await client.datasets.get_dataset(
        dataset=dataset_name,
        version_id=None if dataset_version in (None, "latest") else dataset_version,
    )
    provenance = agent_provenance(settings, prompt)
    model_slug = settings.llm_model.split("/")[-1].replace(".", "").replace(":", "-")
    name = experiment_name or f"{suite.key}-{PROMPT_VERSION}-{model_slug}-{purpose}"
    metadata = provenance | {
        "suite": suite.key,
        "purpose": purpose,
        "notes": notes,
        "repetitions": repetitions,
        "dataset_name": dataset_name,
        "dataset_version_id": dataset.version_id,
        "phoenix_prompt": prompt_sync.identifier,
        "phoenix_prompt_version_id": prompt_sync.version_id,
    }

    # Agent spans: global provider (the app's project), attached to each experiment run.
    # Before the rig: the OpenAI clients it creates are then instrumented.
    provider = setup_tracing(settings)
    outcome_collector()
    rig = rig_from_settings(settings)
    eval_provider = None if dry_run else evaluators_tracer_provider(settings)
    tracer = (
        eval_provider.get_tracer(TRACER_NAME) if eval_provider else trace.NoOpTracer()
    )
    http = httpx.AsyncClient(base_url=settings.phoenix_base_url, timeout=30)

    async def task(input: Mapping[str, Any]) -> dict[str, Any]:
        # The agent is synchronous, as in the API (FastAPI runs it in a worker thread).
        return await asyncio.to_thread(run_example, rig, input)

    async def submit(body: dict[str, Any]) -> None:
        response = await http.post("/v1/experiment_evaluations", json=body)
        response.raise_for_status()

    root = tracer.start_span("evaluation.run", context=Context())
    set_chain_kind(root)
    set_attributes(
        root,
        {
            "evaluation.suite": suite.key,
            "evaluation.experiment.name": name,
            "evaluation.purpose": purpose,
            "evaluation.notes": notes,
            "evaluation.dataset.name": dataset_name,
            "evaluation.dataset.id": dataset.id,
            "evaluation.dataset.version_id": dataset.version_id,
            "evaluation.dataset.examples": len(dataset.examples),
            "evaluation.repetitions": repetitions,
            "evaluation.prompt.name": PROMPT_VERSION,
            "evaluation.prompt.version": prompt.version,
            "evaluation.prompt.phoenix_identifier": prompt_sync.identifier,
            "evaluation.prompt.phoenix_version_id": prompt_sync.version_id,
            "evaluation.model": settings.llm_model,
            "evaluation.git_commit": provenance["git_commit"],
            "evaluation.git_dirty": provenance["git_dirty"],
        },
    )
    root.set_attribute(
        SpanAttributes.METADATA, json.dumps(metadata, ensure_ascii=False, default=str)
    )
    started = perf_counter()
    experiment_id, experiment_url, trace_id = "", None, None
    try:
        experiment = await client.experiments.run_experiment(
            dataset=dataset,
            task=task,
            evaluators=None,  # scored below, under the evaluation.run span
            experiment_name=name,
            experiment_description=(
                f"{suite.key} suite, {purpose}: prompt {PROMPT_VERSION} "
                f"({prompt.version}), {settings.llm_model}, "
                f"dataset version {dataset.version_id}, {repetitions} repetition(s), "
                f"commit {(provenance['git_commit'] or 'unknown')[:12]}"
                f"{' (dirty)' if provenance['git_dirty'] else ''}."
                f"{f' Notes: {notes}' if notes else ''}"
            ),
            experiment_metadata=metadata,
            dry_run=dry_run,
            concurrency=concurrency,
            repetitions=repetitions,
            timeout=TASK_TIMEOUT_S,
            retries=0,  # a failed chat is reported, never silently re-run
            print_summary=False,
        )
        experiment_id = str(experiment["experiment_id"])
        if not dry_run:
            experiment_url = (
                f"{settings.phoenix_base_url.rstrip('/')}/datasets/"
                f"{experiment['dataset_id']}/compare?experimentId={experiment_id}"
            )
        root.set_attribute("evaluation.experiment.id", experiment_id)
        if experiment_url:
            root.set_attribute("evaluation.experiment.url", experiment_url)
        task_runs = experiment["task_runs"]
        summary = await score_experiment(
            task_runs=task_runs,
            examples=dataset.examples,
            evaluators=phoenix_evaluators(suite.scorers),
            tracer=tracer,
            root=root,
            submit=None if dry_run else submit,
            informational=suite.informational,
        )
        attributes = (
            summary_attributes(summary)
            | dimension_attributes(summary)
            | usage_totals(task_runs)
            | task_latency_attributes(task_runs)
        )
        set_attributes(root, attributes)
        root.set_attribute(
            SpanAttributes.OUTPUT_VALUE,
            json.dumps(summary.as_dict(), ensure_ascii=False),
        )
        if summary.failed_cases:
            root.set_status(
                Status(
                    StatusCode.ERROR,
                    f"{len(summary.failed_cases)} of {len(summary.cases)} runs failed",
                )
            )
        if not dry_run:
            trace_id = trace_id_hex(root)
            metadata |= {
                "evaluation_trace_id": trace_id,
                "evaluation_project": EVALUATORS_PROJECT,
            }
            response = await http.patch(
                f"/v1/experiments/{experiment_id}", json={"metadata": metadata}
            )
            response.raise_for_status()
    except BaseException as exc:
        record_error(root, exc, type(exc).__name__)
        raise
    finally:
        duration = round(perf_counter() - started, 3)
        root.set_attribute("evaluation.duration_seconds", duration)
        root.end()
        if eval_provider is not None:
            eval_provider.shutdown()
        await http.aclose()
        shutdown_tracing(provider)
    return ExperimentResult(
        experiment_id, experiment_url, metadata, summary, attributes, duration, trace_id
    )


def print_result(result: ExperimentResult) -> None:
    summary, a, meta = result.summary, result.attributes, result.metadata
    print(f"Experiment {result.experiment_id}: {result.experiment_url or '(dry run)'}")
    print(
        f"  {meta['suite']} suite, "
        f"dataset {meta['dataset_name']}@{meta['dataset_version_id']}, "
        f"prompt {meta['prompt_name']} ({meta['prompt_version']}), "
        f"model {meta['model']}"
    )
    print(f"  runs passed: {summary.passed}/{len(summary.cases)}", end="")
    print(
        f" (failed: {', '.join(summary.failed_cases)})" if summary.failed_cases else ""
    )
    for name, counts in summary.evaluators.items():
        print(f"    {name}: {counts['passed']}/{counts['applicable']}")
    dimensions = sorted(
        {k.split(".")[2] for k in a if k.startswith("evaluation.dimension.")}
    )
    print(
        "  by category: "
        + ", ".join(
            f"{d} {a[f'evaluation.dimension.{d}.pass_rate']:.0%}" for d in dimensions
        )
    )
    print(
        f"  {a.get('evaluation.agent.model_calls')} model calls, "
        f"{a.get('evaluation.agent.tool_calls')} tool calls, "
        f"tokens {a.get('evaluation.agent.total_tokens') or 'unknown'}, "
        f"chat latency p50 {a.get('evaluation.task.latency_p50_seconds')}s, "
        f"run {result.duration_seconds}s"
    )
    if result.trace_id:
        print(
            f"  evaluation trace: project '{EVALUATORS_PROJECT}', "
            f"trace {result.trace_id}"
        )
