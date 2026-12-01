"""Phoenix-backed evaluation: versioned dataset, prompt and experiment runs.

    uv run phoenix serve                                 # Phoenix at :6006
    uv run municipal-assistant-phoenix-eval upload       # sync the dataset
    uv run municipal-assistant-phoenix-eval run --dataset-version VERSION_ID
    uv run municipal-assistant-phoenix-eval run --dataset-version latest
    uv run municipal-assistant-phoenix-eval run --dry-run 3

Every persistent run is an experiment pinned to a concrete dataset version
("latest" is resolved and recorded as its id) and linked to the prompt version
in Phoenix's prompt hub. Experiment metadata records prompt hash, model,
decoding settings, git commit and start time. Each example's chat and LLM
spans are attached to the experiment run, so a score opens its trace.
"""

import argparse
import asyncio
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from typing import Any

import httpx
from openinference.semconv.trace import SpanAttributes
from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.trace import Status, StatusCode
from phoenix.client import AsyncClient
from pydantic import ValidationError

from municipal_assistant.chat.service import ChatError, ChatService
from municipal_assistant.config import Settings, get_settings
from municipal_assistant.evaluation.dataset import DATASET_NAME, DEFAULT_DATASET_PATH
from municipal_assistant.evaluation.phoenix_registry import (
    PromptSync,
    sync_prompt,
    upload_dataset,
)
from municipal_assistant.evaluation.provenance import RunProvenance, collect_provenance
from municipal_assistant.evaluation.run_trace import (
    EVALUATORS_PROJECT,
    TRACER_NAME,
    RunSummary,
    evaluators_tracer_provider,
    score_experiment,
    summary_attributes,
    task_latency_attributes,
    trace_id_hex,
    usage_attributes,
)
from municipal_assistant.evaluation.scorers import (
    phoenix_extraction_fields_match,
    phoenix_output_contract_valid,
    phoenix_urgency_level_matches,
)
from municipal_assistant.evaluation.task import EvaluationTask
from municipal_assistant.llm.client import LLMConfigurationError
from municipal_assistant.prompts.loader import load_prompt
from municipal_assistant.tracing import (
    record_error,
    set_attributes,
    set_chain_kind,
    setup_tracing,
    shutdown_tracing,
)

EVALUATORS = [
    phoenix_output_contract_valid,
    phoenix_extraction_fields_match,
    phoenix_urgency_level_matches,
]


async def _upload(settings: Settings, dataset_name: str, path: Path) -> int:
    client = AsyncClient(base_url=settings.phoenix_base_url)
    sync = await upload_dataset(client, dataset_name, path)
    state = "new version" if sync.created_version else "unchanged, latest version"
    print(
        f"Phoenix dataset '{sync.name}': {sync.examples} examples, "
        f"{state} {sync.version_id}"
    )
    return 0


@dataclass(frozen=True)
class EvaluationRunResult:
    experiment_id: str
    experiment_url: str | None
    metadata: dict[str, Any]
    summary: RunSummary
    usage: dict[str, Any]
    duration_seconds: float
    trace_id: str | None  # the evaluation.run trace (None on a dry run)


async def run_phoenix_evaluation(
    settings: Settings,
    *,
    dataset_name: str,
    dataset_version: str | None,
    purpose: str,
    experiment_name: str | None,
    dry_run: bool | int,
    concurrency: int,
    notes: str | None = None,
) -> EvaluationRunResult:
    client = AsyncClient(base_url=settings.phoenix_base_url)
    prompt = load_prompt("chat_system")
    # A dry run must not leave records behind, so it only looks the prompt up.
    prompt_sync = await sync_prompt(client, prompt, settings, create=not dry_run)
    dataset = await client.datasets.get_dataset(
        dataset=dataset_name,
        version_id=None if dataset_version in (None, "latest") else dataset_version,
    )
    provenance = collect_provenance(settings, prompt)
    model_slug = settings.model_name.split("/")[-1].replace(".", "")
    name = experiment_name or f"{provenance.prompt_label}-{model_slug}-{purpose}"
    metadata = provenance.as_metadata() | {
        "purpose": purpose,
        "notes": notes,
        "dataset_name": dataset_name,
        "dataset_version_id": dataset.version_id,
        "phoenix_prompt": prompt_sync.identifier,
        "phoenix_prompt_version_id": prompt_sync.version_id,
    }

    # Chat and LLM spans: global provider, attached to each experiment run.
    provider = setup_tracing(settings)
    # Evaluation spans: own provider, `evaluators` project; nothing on a dry run.
    eval_provider = None if dry_run else evaluators_tracer_provider(settings)
    tracer = (
        eval_provider.get_tracer(TRACER_NAME) if eval_provider else trace.NoOpTracer()
    )
    http = httpx.AsyncClient(base_url=settings.phoenix_base_url, timeout=30)
    service = ChatService.from_settings(settings)
    task = EvaluationTask(service)

    async def submit(body: dict[str, Any]) -> None:
        response = await http.post("/v1/experiment_evaluations", json=body)
        response.raise_for_status()

    root = tracer.start_span("evaluation.run", context=Context())
    set_chain_kind(root)
    set_attributes(
        root,
        _run_attributes(name, dataset_name, dataset, prompt_sync, provenance, purpose)
        | {"evaluation.notes": notes},
    )
    root.set_attribute(
        SpanAttributes.METADATA, json.dumps(metadata, ensure_ascii=False)
    )
    root.set_attribute(
        SpanAttributes.INPUT_VALUE,
        json.dumps(
            {
                "dataset": f"{dataset_name}@{dataset.version_id}",
                "prompt": provenance.prompt_label,
                "model": settings.model_name,
                "purpose": purpose,
                "notes": notes,
            }
        ),
    )
    run_start = perf_counter()
    try:
        experiment = await client.experiments.run_experiment(
            dataset=dataset,
            task=task.run_dataset_case,
            evaluators=None,  # scored below, under the evaluation.run span
            experiment_name=name,
            experiment_description=(
                f"{purpose.capitalize()} run: prompt {provenance.prompt_label} "
                f"(Phoenix version {prompt_sync.version_id}), {settings.model_name}, "
                f"dataset version {dataset.version_id}, "
                f"commit {(provenance.git_commit or 'unknown')[:12]}"
                f"{' (dirty)' if provenance.git_dirty else ''}."
                f"{f' Notes: {notes}' if notes else ''}"
            ),
            experiment_metadata=metadata,
            dry_run=dry_run,
            concurrency=concurrency,
            print_summary=False,
        )
        task_seconds = perf_counter() - run_start
        experiment_id = str(experiment["experiment_id"])
        experiment_url = (
            None
            if dry_run
            else f"{settings.phoenix_base_url.rstrip('/')}/datasets/"
            f"{experiment['dataset_id']}/compare?experimentId={experiment_id}"
        )
        set_attributes(
            root,
            {
                "evaluation.experiment.id": experiment_id,
                "evaluation.experiment.url": experiment_url,
                "evaluation.task_phase_seconds": round(task_seconds, 3),
            },
        )
        root.add_event(
            "tasks.completed",
            {"runs": len(experiment["task_runs"]), "seconds": round(task_seconds, 3)},
        )

        eval_start = perf_counter()
        summary = await score_experiment(
            task_runs=experiment["task_runs"],
            examples=dataset.examples,
            evaluators=EVALUATORS,
            tracer=tracer,
            root=root,
            submit=None if dry_run else submit,
        )
        usage = usage_attributes(task.calls) | task_latency_attributes(
            experiment["task_runs"]
        )
        set_attributes(root, usage | summary_attributes(summary))
        root.set_attribute(
            "evaluation.evaluation_phase_seconds", round(perf_counter() - eval_start, 3)
        )
        root.set_attribute(
            SpanAttributes.OUTPUT_VALUE,
            json.dumps(summary.as_dict(), ensure_ascii=False),
        )
        if summary.failed_cases:
            root.set_status(
                Status(
                    StatusCode.ERROR,
                    f"{len(summary.failed_cases)} of {len(summary.cases)} cases failed",
                )
            )
        trace_id = None if dry_run else trace_id_hex(root)
        if not dry_run:
            # Two-way link: the experiment points at its evaluation trace.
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
        duration = perf_counter() - run_start
        root.set_attribute("evaluation.duration_seconds", round(duration, 3))
        root.end()
        if eval_provider is not None:
            eval_provider.shutdown()  # flushes the evaluation trace
        await http.aclose()
        await service.aclose()
        shutdown_tracing(provider)

    return EvaluationRunResult(
        experiment_id=experiment_id,
        experiment_url=experiment_url,
        metadata=metadata,
        summary=summary,
        usage=usage,
        duration_seconds=round(duration, 3),
        trace_id=trace_id,
    )


def _run_attributes(
    name: str,
    dataset_name: str,
    dataset: Any,
    prompt_sync: PromptSync,
    provenance: RunProvenance,
    purpose: str,
) -> dict[str, str | bool | int | None]:
    return {
        "evaluation.experiment.name": name,
        "evaluation.purpose": purpose,
        "evaluation.started_at": provenance.started_at,
        "evaluation.dataset.name": dataset_name,
        "evaluation.dataset.id": dataset.id,
        "evaluation.dataset.version_id": dataset.version_id,
        "evaluation.dataset.examples": len(dataset.examples),
        # Prompts tab: prompt identifier + version id; hash = chat.prompt.version.
        "evaluation.prompt.name": provenance.prompt_name,
        "evaluation.prompt.version": provenance.prompt_version,
        "evaluation.prompt.phoenix_identifier": prompt_sync.identifier,
        "evaluation.prompt.phoenix_version_id": prompt_sync.version_id,
        "evaluation.model": provenance.model,
        "evaluation.reasoning_effort": provenance.reasoning_effort,
        "evaluation.max_output_tokens": provenance.max_output_tokens,
        "evaluation.git_commit": provenance.git_commit,
        "evaluation.git_dirty": provenance.git_dirty,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="municipal-assistant-phoenix-eval",
        description="Manage the golden-set dataset and evaluations in Phoenix.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    upload = commands.add_parser("upload", help="Create or update the dataset")
    upload.add_argument("--dataset-name", default=DATASET_NAME)
    upload.add_argument("--dataset-path", type=Path, default=DEFAULT_DATASET_PATH)

    run = commands.add_parser("run", help="Run an evaluation experiment")
    run.add_argument("--dataset-name", default=DATASET_NAME)
    run.add_argument(
        "--dataset-version",
        default=os.getenv("PHOENIX_DATASET_VERSION"),
        help="Dataset version id to pin, or 'latest' (resolved and recorded)",
    )
    run.add_argument("--purpose", default="baseline", help="e.g. baseline, candidate")
    run.add_argument("--experiment-name")
    run.add_argument(
        "--notes",
        help="What changed since the baseline, e.g. 'k=8 instead of 5'. Stored in "
        "the experiment's description and metadata",
    )
    run.add_argument("--concurrency", type=int, default=3)
    run.add_argument(
        "--dry-run",
        nargs="?",
        const=True,
        type=int,
        help="Run on N examples (default: all) without saving the experiment",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        settings = get_settings()
    except ValidationError as exc:
        print(f"Error [configuration]: {exc}", file=sys.stderr)
        return 2

    if args.command == "upload":
        return asyncio.run(_upload(settings, args.dataset_name, args.dataset_path))

    if args.dataset_version is None and args.dry_run is None:
        parser.error(
            "--dataset-version (or PHOENIX_DATASET_VERSION) is required for a "
            "persistent evaluation; use 'latest' to pin the current version, or "
            "--dry-run to test the wiring."
        )
    try:
        result = asyncio.run(
            run_phoenix_evaluation(
                settings,
                dataset_name=args.dataset_name,
                dataset_version=args.dataset_version,
                purpose=args.purpose,
                notes=args.notes,
                experiment_name=args.experiment_name,
                dry_run=args.dry_run if args.dry_run is not None else False,
                concurrency=args.concurrency,
            )
        )
    except LLMConfigurationError as exc:
        print(f"Error [configuration]: {exc}", file=sys.stderr)
        return 2
    except ChatError as exc:
        print(f"Error [{exc.kind}]: {exc.user_message}", file=sys.stderr)
        return 2

    _print_result(result)
    return 0


def _print_result(result: EvaluationRunResult) -> None:
    summary, usage, meta = result.summary, result.usage, result.metadata
    print(f"Experiment {result.experiment_id}: {result.experiment_url or '(dry run)'}")
    print(
        f"  dataset {meta['dataset_name']}@{meta['dataset_version_id']}, prompt "
        f"{meta['prompt_name']}@{meta['prompt_version']} "
        f"(Phoenix version {meta['phoenix_prompt_version_id']}), {meta['model']}"
    )
    print(f"  cases passed: {summary.passed}/{len(summary.cases)}", end="")
    print(
        f" (failed: {', '.join(summary.failed_cases)})" if summary.failed_cases else ""
    )
    for name, counts in summary.evaluators.items():
        print(f"    {name}: {counts['passed']}/{counts['applicable']}")
    print(
        f"  {usage.get('evaluation.llm.calls')} model calls, "
        f"{usage.get('evaluation.llm.total_tokens')} tokens, "
        f"cost {usage.get('evaluation.llm.cost')}, "
        f"task latency mean {usage.get('evaluation.task.latency_mean_seconds')}s, "
        f"run {result.duration_seconds}s"
    )
    if result.trace_id:
        print(
            f"  evaluation trace: project '{EVALUATORS_PROJECT}', "
            f"trace {result.trace_id}"
        )


if __name__ == "__main__":
    raise SystemExit(main())
