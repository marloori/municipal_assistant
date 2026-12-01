"""`municipal-assistant-agent-eval`: evaluate the chat agent, locally or in Phoenix.

From the repository root (`uv run --project app municipal-assistant-agent-eval ...`):

    check                                         # validate both golden sets
    local --suite agent                           # in process, no Phoenix needed
    upload --suite all                            # the datasets, to Phoenix
    run --suite agent --dataset-version latest    # a Phoenix experiment
    run --suite rag --dataset-version latest --repetitions 3
    run --suite agent --dry-run 3                 # wiring check, nothing saved

Needs what the app needs for a chat (.env): the model endpoint (LLM_*), the embedding
endpoint and Qdrant with the corpus indexed. The case service is not needed: the agent
suite uses an in-memory fixture. Every model call is a real, possibly paid, inference.

Exit codes: 0 every run passed, 1 some failed, 2 configuration or golden-set error.
"""

import argparse
import asyncio
import os
import sys
from collections.abc import Sequence

from pydantic import ValidationError

from municipal_assistant.config import get_settings
from municipal_assistant.evaluation.agent.golden import AgentGoldenError
from municipal_assistant.evaluation.agent.local import (
    SUITES,
    evaluate,
    print_summary,
    summarise,
    write_results,
)
from municipal_assistant.evaluation.golden import GoldenSetError


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="municipal-assistant-agent-eval",
        description="Evaluate the chat agent: process and outcome (agent suite), "
        "retrieval and answers (rag suite).",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser(
        "check", help="Validate both golden sets (no model, no Phoenix)"
    )

    def suite_option(
        command: argparse.ArgumentParser, *, all_allowed: bool = False
    ) -> None:
        choices = [*SUITES, "all"] if all_allowed else list(SUITES)
        command.add_argument(
            "--suite", choices=choices, default="all" if all_allowed else "agent"
        )

    local = commands.add_parser("local", help="Run a suite in process, without Phoenix")
    suite_option(local)
    local.add_argument("--only", help="Comma-separated case ids, e.g. A01,A13")
    local.add_argument("--repetitions", type=int, default=1)
    local.add_argument(
        "--trace", action="store_true", help="Send the agent's spans to Phoenix"
    )

    upload = commands.add_parser(
        "upload", help="Create or update the Phoenix dataset(s)"
    )
    suite_option(upload, all_allowed=True)

    run = commands.add_parser("run", help="Run a suite as a Phoenix experiment")
    suite_option(run)
    run.add_argument("--dataset-name", help="Default: the suite's dataset")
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
    run.add_argument(
        "--repetitions",
        type=int,
        default=1,
        help="Runs per example (one green run proves little)",
    )
    run.add_argument(
        "--concurrency",
        type=int,
        default=1,
        help="Parallel chats (1 keeps latencies comparable)",
    )
    run.add_argument(
        "--dry-run",
        nargs="?",
        const=True,
        type=int,
        help="Run N examples (default: all) without saving the experiment",
    )
    return parser


def _check() -> int:
    for key, suite in SUITES.items():
        examples = suite.examples()
        categories: dict[str, int] = {}
        for example in examples.examples:
            dimension = example["metadata"]["dimension"]
            categories[dimension] = categories.get(dimension, 0) + 1
        multi = sum(bool(e["metadata"].get("multi_turn")) for e in examples.examples)
        print(
            f"{key}: {examples.golden}, {len(examples.examples)} cases "
            f"({', '.join(f'{k} {v}' for k, v in sorted(categories.items()))}; "
            f"{multi} multi-turn) "
            f"-> Phoenix dataset '{examples.name}'"
        )
    return 0


def _local(args: argparse.Namespace) -> int:
    from municipal_assistant.evaluation.agent.harness import rig_from_settings
    from municipal_assistant.tracing import setup_tracing, shutdown_tracing

    settings = get_settings()
    suite = SUITES[args.suite]
    examples = suite.examples()
    selected = examples.examples
    if args.only:
        wanted = {item.strip() for item in args.only.split(",") if item.strip()}
        selected = [e for e in selected if e["id"] in wanted]
        unknown = wanted - {e["id"] for e in selected}
        if unknown:
            print(f"Error: unknown case ids {sorted(unknown)}", file=sys.stderr)
            return 2
    provider = setup_tracing(settings) if args.trace else None
    try:
        rig = rig_from_settings(settings)
        print(
            f"{suite.key} suite: {examples.golden}, "
            f"{len(selected)} case(s) x {args.repetitions}"
        )
        results = evaluate(
            rig,
            suite,
            selected,
            args.repetitions,
            progress=lambda r: print(
                f"  {r.case_id}#{r.repetition} {'pass' if r.passed else 'FAIL'}"
                + (
                    ""
                    if r.passed
                    else ": "
                    + "; ".join(
                        f"{n} ({s['label']})"
                        for n, s in r.scores.items()
                        if n not in suite.informational and s["score"] not in (None, 1)
                    )
                ),
                flush=True,
            ),
        )
    finally:
        if provider is not None:
            shutdown_tracing(provider)
    summary = summarise(results, suite)
    print_summary(summary)
    meta = {"model": settings.llm_model, "embedding_model": settings.embedding_model}
    print(f"  results: {write_results(suite, examples, results, meta)}")
    return 0 if summary["passed"] == summary["runs"] else 1


def _upload(suite_key: str) -> int:
    from municipal_assistant.evaluation.agent.experiments import upload

    settings = get_settings()
    for key in SUITES if suite_key == "all" else [suite_key]:
        examples = SUITES[key].examples()
        sync = asyncio.run(upload(settings, examples))
        state = "new version" if sync.created_version else "unchanged, latest version"
        print(
            f"Phoenix dataset '{sync.name}' ({examples.golden}): "
            f"{sync.examples} examples, {state} {sync.version_id}"
        )
    return 0


def _run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    from municipal_assistant.evaluation.agent.experiments import (
        print_result,
        run_experiment,
    )

    if args.dataset_version is None and args.dry_run is None:
        parser.error(
            "--dataset-version (or PHOENIX_DATASET_VERSION) is required for a "
            "persistent experiment; use 'latest' to pin the current version, or "
            "--dry-run to test the wiring."
        )
    suite = SUITES[args.suite]
    result = asyncio.run(
        run_experiment(
            get_settings(),
            suite,
            dataset_name=args.dataset_name or suite.examples().name,
            dataset_version=args.dataset_version,
            purpose=args.purpose,
            notes=args.notes,
            experiment_name=args.experiment_name,
            dry_run=args.dry_run if args.dry_run is not None else False,
            concurrency=args.concurrency,
            repetitions=args.repetitions,
        )
    )
    print_result(result)
    return 0 if not result.summary.failed_cases else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            return _check()
        if args.command == "local":
            return _local(args)
        if args.command == "upload":
            return _upload(args.suite)
        return _run(args, parser)
    except (AgentGoldenError, GoldenSetError) as error:
        print(f"Error [golden set]: {error}", file=sys.stderr)
        return 2
    except ValidationError as error:
        print(f"Error [configuration]: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
