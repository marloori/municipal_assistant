"""Run the acceptance cases against a deployed app.

    uv run python -m municipal_assistant.acceptance --app-url http://127.0.0.1:8000
    uv run python -m municipal_assistant.acceptance --suite smoke      # needs an empty index

The case service is read from CASE_SERVICE_URL and CASE_SERVICE_TOKEN (environment or .env):
the runner reads it to verify writes and, with the dummy, to simulate an outage.
Exit code: 0 GO, 1 NO-GO, 2 configuration error. Results go to tests/acceptance/results/.

With `--trace`, the run is one Phoenix trace (PHOENIX_* settings, docs/tracing.md):
`acceptance.run`, one `acceptance.case AT-xx` per case, and under each case the app's
own spans (chat turns, uploads) when the app traces too.
"""

import argparse
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import httpx
from opentelemetry import trace
from opentelemetry.context import Context
from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from municipal_assistant.acceptance.cases import CaseSetError, Suite, load_suite
from municipal_assistant.acceptance.clients import (
    AppClient,
    CaseServiceClient,
    CaseServiceError,
    Recorder,
)
from municipal_assistant.acceptance.report import RunResult, write_results
from municipal_assistant.acceptance.runner import (
    CaseResult,
    GateResult,
    Runner,
    judge_gates,
    verdict,
)
from municipal_assistant.config import get_settings
from municipal_assistant.log_redaction import install_log_redaction, secret_values
from municipal_assistant.tracing import (
    get_tracer,
    mark_failed,
    set_attributes,
    set_chain_kind,
    setup_tracing,
    shutdown_tracing,
)

DEFAULT_CASES = Path("tests/acceptance/cases/v1")
DEFAULT_CORPUS = Path("data/corpus")
DEFAULT_RESULTS = Path("tests/acceptance/results")


class RunnerSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", env_ignore_empty=True
    )

    case_service_url: str = "http://127.0.0.1:8001"
    case_service_token: SecretStr = SecretStr("")


def run_suite(
    app: AppClient,
    case_service: CaseServiceClient,
    recorder: Recorder,
    *,
    cases_dir: Path,
    corpus_dir: Path,
    suite: Suite,
    only: set[str],
    app_url: str,
    case_service_url: str,
    model_config: str,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> RunResult:
    """Pre-flight checks, then every selected case in id order, then gates and verdict."""
    config, specs = load_suite(cases_dir)
    specs = [s for s in specs if s.suite == suite and (not only or s.id in only)]
    started = clock()
    preflight: list[str] = []
    health = app.health()
    if health.status != 200:
        preflight.append(f"GET /health answered {health.status or health.error}")
    try:
        case_service.list_cases()
    except CaseServiceError as error:
        preflight.append(f"the case service does not list cases: {error}")
    if not specs:
        preflight.append(f"no `{suite}` case selected in {cases_dir}")

    tracer = get_tracer()
    root = tracer.start_span("acceptance.run", context=Context())
    set_chain_kind(root)
    set_attributes(
        root,
        {"acceptance.suite": suite, "acceptance.cases_version": config.version, "app.url": app_url},
    )
    root.end()  # an anchor, as for chats: each case shows up as soon as it ends
    run_context = trace.set_span_in_context(root, Context())

    results = []
    if not preflight:
        runner = Runner(app, case_service, corpus_dir, config)
        for spec in specs:
            with tracer.start_as_current_span(
                f"acceptance.case {spec.id}", context=run_context
            ) as span:
                set_chain_kind(span)
                result = runner.run_case(spec)
                _record_case(span, result)
            results.append(result)
        gates = judge_gates(specs, results, suite)
    else:
        gates = [GateResult("Pre-flight", "fail", "; ".join(preflight))]
    with tracer.start_as_current_span("acceptance.run.end", context=run_context) as span:
        set_chain_kind(span)
        outcome = verdict(results, gates)
        set_attributes(
            span,
            {
                "acceptance.verdict": outcome,
                "acceptance.cases": len(results),
                "acceptance.failed_cases": [r.id for r in results if r.outcome == "fail"] or None,
                "acceptance.preflight_problems": preflight or None,
            },
        )
        for gate in gates:
            span.add_event(f"gate {gate.status}", {"gate": gate.name, "detail": gate.detail})
        if outcome != "GO":
            mark_failed(span, "acceptance:no_go", outcome)
    return RunResult(
        suite=suite,
        cases_version=config.version,
        started_at=started.isoformat(timespec="seconds"),
        finished_at=clock().isoformat(timespec="seconds"),
        app_url=app_url,
        case_service_url=case_service_url,
        model_config=model_config,
        runner_commit=_git_commit(),
        health=health.body,
        preflight_problems=preflight,
        cases=results,
        gates=gates,
        verdict=outcome,
        exchanges=recorder.exchanges,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="municipal_assistant.acceptance", description=__doc__)
    parser.add_argument("--app-url", default="http://127.0.0.1:8000")
    parser.add_argument("--suite", choices=["acceptance", "smoke"], default="acceptance")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--results", type=Path, default=DEFAULT_RESULTS)
    parser.add_argument("--only", default="", help="comma-separated case ids, e.g. AT-04,AT-05")
    parser.add_argument("--model-config", default="", help="free text recorded in the report")
    parser.add_argument("--chat-timeout", type=float, default=180.0)
    parser.add_argument("--upload-timeout", type=float, default=600.0)
    parser.add_argument(
        "--trace",
        action="store_true",
        help="send the run's spans to Phoenix (PHOENIX_COLLECTOR_ENDPOINT); start the app "
        "with tracing too to see its spans under each case",
    )
    args = parser.parse_args(argv)
    provider = None
    if args.trace:
        try:
            provider = setup_tracing(get_settings())
        except ValidationError as error:
            print(f"Configuration error (tracing settings):\n{error}", file=sys.stderr)
            return 2
    try:
        return _main(args)
    finally:
        if provider is not None:
            shutdown_tracing(provider)


def _main(args: argparse.Namespace) -> int:

    settings = RunnerSettings()
    install_log_redaction(secret_values(settings))  # the case token never reaches a log
    token = settings.case_service_token.get_secret_value()
    if not token:
        print("CASE_SERVICE_TOKEN is not set (environment or .env).", file=sys.stderr)
        return 2
    recorder = Recorder()
    app = AppClient(
        lambda: httpx.Client(base_url=args.app_url, timeout=30.0),
        recorder,
        upload_timeout_s=args.upload_timeout,
        chat_timeout_s=args.chat_timeout,
    )
    case_service = CaseServiceClient(
        httpx.Client(
            base_url=settings.case_service_url,
            headers={"Authorization": f"Bearer {token}"},
        ),
        recorder,
    )
    try:
        run = run_suite(
            app,
            case_service,
            recorder,
            cases_dir=args.cases,
            corpus_dir=args.corpus,
            suite=args.suite,
            only={i.strip() for i in args.only.split(",") if i.strip()},
            app_url=args.app_url,
            case_service_url=settings.case_service_url,
            model_config=args.model_config,
        )
    except CaseSetError as error:
        print(f"Invalid cases: {error}", file=sys.stderr)
        return 2
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    report = write_results(run, args.results / f"{stamp}-{args.suite}")
    for case in run.cases:
        print(f"{case.id} {case.outcome:8} {case.title}")
    for gate in run.gates:
        print(f"gate {gate.status:13} {gate.name}: {gate.detail}")
    print(f"{run.verdict}. Report: {report}")
    return 0 if run.verdict == "GO" else 1


def _record_case(span: trace.Span, result: CaseResult) -> None:
    set_attributes(
        span,
        {
            "acceptance.case": result.id,
            "acceptance.title": result.title,
            "acceptance.covers": list(result.covers),
            "acceptance.outcome": result.outcome,
            "acceptance.seconds": result.seconds,
            "acceptance.skipped_reason": result.skipped_reason,
            "case.reference": result.case_reference,
        },
    )
    problems = [*result.problems, *(p for step in result.steps for p in step.problems)]
    for problem in problems:
        span.add_event("problem", {"detail": problem})
    if result.outcome == "fail":
        mark_failed(span, "acceptance:fail", "; ".join(problems)[:500])


def _git_commit() -> str:
    """Short commit of the runner and cases, with a dirty flag, for provenance."""
    try:
        # Fixed arguments, no user input: the subprocess warnings do not apply.
        commit = subprocess.run(  # noqa: S603
            ["git", "rev-parse", "--short", "HEAD"],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        ).stdout.strip()
        dirty = subprocess.run(  # noqa: S603
            ["git", "status", "--porcelain"],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return f"{commit}{' (dirty)' if dirty else ''}"


if __name__ == "__main__":
    sys.exit(main())
