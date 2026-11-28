"""Results of an acceptance run: `results.json`, `report.md` and one evidence file per case.

Chat and ingestion times are reported separately, with request counts, errors, the model
configuration and the test load, as the Delivery Pack asks.
"""

import json
import statistics
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from municipal_assistant.acceptance.clients import Exchange
from municipal_assistant.acceptance.runner import CaseResult, GateResult, StepResult


@dataclass
class RunResult:
    suite: str
    cases_version: str
    started_at: str
    finished_at: str
    app_url: str
    case_service_url: str
    model_config: str
    runner_commit: str
    health: Any
    preflight_problems: list[str]
    cases: list[CaseResult]
    gates: list[GateResult]
    verdict: str
    exchanges: list[Exchange] = field(default_factory=list)


def write_results(run: RunResult, folder: Path) -> Path:
    """Write every output file into `folder` (created) and return the report path."""
    evidence = folder / "evidence"
    evidence.mkdir(parents=True, exist_ok=True)
    data = asdict(run)
    (folder / "results.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    for case in data["cases"]:
        path = evidence / f"{case['id']}.json"
        path.write_text(json.dumps(case, indent=2), encoding="utf-8")
    report = folder / "report.md"
    report.write_text(render_report(run), encoding="utf-8")
    return report


def timing_summary(exchanges: list[Exchange], kind: str) -> dict[str, Any]:
    """Count, errors and latency (seconds) of one kind of request."""
    selected = [e for e in exchanges if e.kind == kind]
    times = sorted(e.seconds for e in selected)
    errors = [e for e in selected if e.error or e.status is None or e.status >= 400]
    summary: dict[str, Any] = {"requests": len(selected), "errors": len(errors)}
    if times:
        summary |= {
            "total_s": round(sum(times), 2),
            "p50_s": round(statistics.median(times), 2),
            "p95_s": round(times[min(len(times) - 1, int(0.95 * len(times)))], 2),
            "max_s": round(times[-1], 2),
        }
    return summary


def render_report(run: RunResult) -> str:
    lines = [
        f"# Acceptance run: {run.verdict}",
        "",
        f"- Suite: `{run.suite}`, cases `{run.cases_version}`",
        f"- Started {run.started_at}, finished {run.finished_at}",
        f"- App: {run.app_url}; case service: {run.case_service_url}",
        f"- Model configuration: {run.model_config or 'not given (use --model-config)'}",
        f"- Runner commit: {run.runner_commit}",
        "",
    ]
    if run.preflight_problems:
        lines += ["## Pre-flight problems", ""]
        lines += [f"- {problem}" for problem in run.preflight_problems]
        lines.append("")
    lines += [
        "## Release gates",
        "",
        "An average score never overrides a failed gate. GO needs every gate to pass and no failed case.",
        "",
        "| Gate | Status | Detail |",
        "| --- | --- | --- |",
    ]
    lines += [f"| {g.name} | **{g.status}** | {g.detail} |" for g in run.gates]
    lines += [
        "",
        "## Cases",
        "",
        "| Case | Covers | Outcome | Completeness | Citation support | Time (s) | Problems |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for case in run.cases:
        lines.append(
            f"| {case.id} {case.title} | {', '.join(case.covers)} | **{case.outcome}** "
            f"| {_levels(case, 'completeness')} | {_levels(case, 'citation_support')} "
            f"| {case.seconds} | {_problems(case)} |"
        )
    lines += [
        "",
        "## Timing, requests and load",
        "",
        "| Requests | Count | Errors | Total (s) | p50 (s) | p95 (s) | Max (s) |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for kind, label in (
        ("upload", "Ingestion (POST /documents)"),
        ("chat", "Chat (POST /chat)"),
        ("case_read", "Case service reads (verification)"),
        ("case_control", "Case service test controls"),
        ("health", "Health"),
    ):
        s = timing_summary(run.exchanges, kind)
        lines.append(
            f"| {label} | {s['requests']} | {s['errors']} | {s.get('total_s', '-')} "
            f"| {s.get('p50_s', '-')} | {s.get('p95_s', '-')} | {s.get('max_s', '-')} |"
        )
    lines += [
        "",
        f"Test load: sequential, one client, {len(run.exchanges)} requests in total.",
        "Chat time includes the model; ingestion time includes OCR, embedding and indexing.",
        "",
    ]
    example = _evidence_example(run.cases)
    if example is not None:
        lines += ["## Evidence example", "", *_transcript(example), ""]
    lines += [
        "## Files",
        "",
        "- `results.json`: everything above, plus every request (no headers, no token).",
        "- `evidence/<case>.json`: each case's steps, replies, citations and observed writes.",
        "- Rubric definitions and one example per level: `tests/acceptance/rubric.md`.",
        "",
    ]
    return "\n".join(lines)


def _levels(case: CaseResult, name: str) -> str:
    levels = [getattr(step, name).level for step in case.steps if getattr(step, name) is not None]
    return ", ".join(levels) if levels else "-"


def _problems(case: CaseResult) -> str:
    if case.skipped_reason:
        return f"skipped: {case.skipped_reason}"
    problems = [*case.problems]
    for step in [*case.setup, *case.steps]:
        problems += [f"step {step.number}: {p}" for p in step.problems]
    text = "; ".join(problems) if problems else "-"
    return text.replace("|", "\\|")


def _evidence_example(cases: list[CaseResult]) -> CaseResult | None:
    """Prefer a case with a verified confirmed write, then any case that has a reply."""
    for case in cases:
        if any(step.write_verified for step in case.steps):
            return case
    for case in cases:
        if any(step.reply for step in case.steps):
            return case
    return cases[0] if cases else None


def _transcript(case: CaseResult) -> list[str]:
    lines = [f"{case.id} {case.title} ({case.outcome}):", ""]
    if case.case_reference:
        lines += [f"- Case picked through GET /cases: `{case.case_reference}`"]
    for step in case.steps:
        lines += _step_lines(step)
    return lines


def _step_lines(step: StepResult) -> list[str]:
    if step.kind != "chat":
        return [
            f"- Step {step.number}, upload `{step.sent}`: {step.status}, document_id `{step.document_id}`"
        ]
    lines = [f'- Step {step.number}, message: "{step.sent}" (HTTP {step.status}, {step.seconds} s)']
    if step.reply is not None:
        reply = step.reply if len(step.reply) <= 600 else step.reply[:600] + " [...]"
        lines.append(f"  - Reply: {reply}")
        lines.append(f"  - Citations: {step.citations}")
    if step.observed_writes is not None:
        lines.append(f"  - Case service after this message: {step.observed_writes}")
    if step.record_id:
        lines.append(f"  - Record id: `{step.record_id}`")
    lines += [f"  - Problem: {problem}" for problem in step.problems]
    return lines
