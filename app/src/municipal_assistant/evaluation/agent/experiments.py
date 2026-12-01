"""The agent and RAG suites as Phoenix experiments ("Datasets & Experiments" tab).

The same flow as the first terminal chat's evaluation (removed, D-037), reusing
its parts:

- the dataset is uploaded with stable example ids, and a new Phoenix version is made
  only when a case changed (`phoenix_registry.upload_examples`);
- each prompt file the agent uses (`prompts/agent_*_vN.txt`, D-038) is stored in
  Phoenix's Prompts section, one version per file, tagged with its label
  (`phoenix_registry.sync_prompt`); the tool specs are recorded by content hash;
- every run is pinned to a dataset version and records its provenance (model, prompt,
  retrieval, budget, git commit) as experiment metadata (L16 ch6);
- the agent's own spans (`agent.run`, tools, `retrieval.search`, LLM calls) are attached
  to each experiment run, so a score opens the trace of the turn it judged;
- the scores run under one `evaluation.run` trace in the `evaluators` project
  (`run_trace.score_experiment`), with informational metrics that never fail a case.
"""

import asyncio
import hashlib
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

from municipal_assistant.agent.prompt import PROMPT_DESCRIPTIONS, PROMPT_ROLES, AgentPrompts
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
    PromptSync,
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
from municipal_assistant.retrieval.search import RetrievalConfig
from municipal_assistant.tracing import (
    record_error,
    set_attributes,
    set_chain_kind,
    setup_tracing,
    shutdown_tracing,
)

TASK_TIMEOUT_S = 900  # a multi-turn chat on a local model; each turn has its own deadline


def tools_version() -> str:
    """Content hash of the tool specs the model reads (their descriptions are in code)."""
    specs = json.dumps(tool_specs(STAFF_TOOLS), sort_keys=True)
    return hashlib.sha256(specs.encode("utf-8")).hexdigest()[:12]


async def sync_agent_prompts(
    client: AsyncClient, settings: Settings, prompts: AgentPrompts, *, create: bool
) -> dict[str, PromptSync]:
    """Each prompt file in use, in Phoenix's Prompts section (D-038)."""
    return {
        prompt.name: await sync_prompt(
            client,
            prompt,
            create=create,
            model_name=settings.llm_model,
            prompt_description=PROMPT_DESCRIPTIONS[prompt.name],
            role=PROMPT_ROLES[prompt.name],
        )
        for prompt in prompts.all()
    }


def agent_provenance(settings: Settings, prompts: AgentPrompts) -> dict[str, Any]:
    """What a run was made of (L16 ch5-6): change any of these and scores may move.

    Each prompt's label and hash are separate keys, so Phoenix can filter on them (L5 ch6:
    the version belongs in the metadata, not only in the experiment name).
    """
    from datetime import UTC, datetime

    return {
        "prompt_label": prompts.label,
        **{f"prompt_{p.name}": p.label for p in prompts.all()},
        **{f"prompt_{p.name}_hash": p.version for p in prompts.all()},
        "tools_version": tools_version(),
        "model": settings.llm_model,
        "model_base_url": settings.llm_base_url,
        "chat_extra_body": settings.chat_extra_body,
        "chat_max_iterations": settings.chat_max_iterations,
        "chat_deadline_s": settings.chat_deadline_s,
        "context_window": settings.context_window,
        "max_output_tokens": settings.max_output_tokens,
        "retrieved_context_budget": settings.retrieved_context_budget,
        "embedding_model": settings.embedding_model,
        "retrieval": json.dumps(asdict(RetrievalConfig.from_settings(settings)), default=str),
        **code_state(),
        "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def phoenix_evaluators(scorers: Mapping[str, Scorer]) -> list[Any]:
    """Each pure scorer as a Phoenix CODE evaluator with the same name."""

    def wrap(name: str, scorer: Scorer) -> Any:
        @create_evaluator(name=name, kind="CODE")
        def evaluate(output: Mapping[str, Any], expected: Mapping[str, Any]) -> dict[str, Any]:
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
        "evaluation.agent.model_calls_mean": round(statistics.fmean(calls), 3) if calls else None,
        "evaluation.agent.tool_calls": sum(int(u.get("tool_calls") or 0) for u in usage),
        "evaluation.agent.total_tokens": (
            None if not tokens or any(t is None for t in tokens) else sum(t for t in tokens if t)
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
        attributes[f"evaluation.dimension.{name}.pass_rate"] = round(sum(passed) / len(passed), 4)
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
    prompts = AgentPrompts.from_settings(settings)  # the files named in .env (D-038)
    # A dry run leaves no records behind. A file edited after it was stored stops the run.
    prompt_syncs = await sync_agent_prompts(client, settings, prompts, create=not dry_run)
    dataset = await client.datasets.get_dataset(
        dataset=dataset_name,
        version_id=None if dataset_version in (None, "latest") else dataset_version,
    )
    provenance = agent_provenance(settings, prompts)
    model_slug = settings.llm_model.split("/")[-1].replace(".", "").replace(":", "-")
    name = experiment_name or f"{suite.key}-prompts-{prompts.label}-{model_slug}-{purpose}"
    metadata = provenance | {
        "suite": suite.key,
        "purpose": purpose,
        "notes": notes,
        "repetitions": repetitions,
        "dataset_name": dataset_name,
        "dataset_version_id": dataset.version_id,
        **{f"phoenix_prompt_{n}": sync.version_id for n, sync in prompt_syncs.items()},
    }

    # Agent spans: global provider (the app's project), attached to each experiment run.
    # Before the rig: the OpenAI clients it creates are then instrumented.
    provider = setup_tracing(settings)
    outcome_collector()
    rig = rig_from_settings(settings)
    eval_provider = None if dry_run else evaluators_tracer_provider(settings)
    tracer = eval_provider.get_tracer(TRACER_NAME) if eval_provider else trace.NoOpTracer()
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
            **prompts.attributes("evaluation.prompt"),
            **{
                f"evaluation.prompt.{n}.phoenix_version_id": sync.version_id
                for n, sync in prompt_syncs.items()
            },
            "evaluation.tools_version": provenance["tools_version"],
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
                f"{suite.key} suite, {purpose}: prompts "
                f"{', '.join(p.ref for p in prompts.all())}, {settings.llm_model}, "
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
        f"prompts {meta['prompt_label']} (system, final with/without passages), "
        f"model {meta['model']}"
    )
    print(f"  runs passed: {summary.passed}/{len(summary.cases)}", end="")
    print(f" (failed: {', '.join(summary.failed_cases)})" if summary.failed_cases else "")
    for name, counts in summary.evaluators.items():
        print(f"    {name}: {counts['passed']}/{counts['applicable']}")
    dimensions = sorted({k.split(".")[2] for k in a if k.startswith("evaluation.dimension.")})
    print(
        "  by category: "
        + ", ".join(f"{d} {a[f'evaluation.dimension.{d}.pass_rate']:.0%}" for d in dimensions)
    )
    print(
        f"  {a.get('evaluation.agent.model_calls')} model calls, "
        f"{a.get('evaluation.agent.tool_calls')} tool calls, "
        f"tokens {a.get('evaluation.agent.total_tokens') or 'unknown'}, "
        f"chat latency p50 {a.get('evaluation.task.latency_p50_seconds')}s, "
        f"run {result.duration_seconds}s"
    )
    if result.trace_id:
        print(f"  evaluation trace: project '{EVALUATORS_PROJECT}', trace {result.trace_id}")
