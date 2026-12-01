"""Run a suite in process, without Phoenix, and summarise it.

The same examples, task and scorers as the Phoenix experiments (`experiments.py`); use
it for a quick check, or where no Phoenix is running. Results go to
`output/agent-eval/<timestamp>/<suite>.json` (git-ignored).

Metrics are reported per category as well as overall, because a good mean can hide a
failing category (L16 ch3), and each repetition is a separate run: one green run proves
little (D-030, D-033).
"""

import json
import statistics
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from municipal_assistant.config import REPO_ROOT
from municipal_assistant.evaluation.agent.datasets import (
    Examples,
    agent_examples,
    rag_examples,
)
from municipal_assistant.evaluation.agent.harness import (
    AgentRig,
    fixture_from_dicts,
    run_chat,
)
from municipal_assistant.evaluation.agent.scorers import (
    AGENT_INFORMATIONAL,
    AGENT_SCORERS,
    RAG_INFORMATIONAL,
    RAG_SCORERS,
    Result,
    Scorer,
    score_all,
)

OUTPUT_DIR = REPO_ROOT / "output" / "agent-eval"


@dataclass(frozen=True)
class Suite:
    key: str  # "agent" or "rag"
    examples: Callable[[], Examples]
    scorers: Mapping[str, Scorer]
    informational: frozenset[str]


SUITES: dict[str, Suite] = {
    "agent": Suite("agent", agent_examples, AGENT_SCORERS, AGENT_INFORMATIONAL),
    "rag": Suite("rag", rag_examples, RAG_SCORERS, RAG_INFORMATIONAL),
}


def run_example(rig: AgentRig, example_input: Mapping[str, Any]) -> dict[str, Any]:
    """The task of one example: its chat, through the real agent."""
    return run_chat(
        rig,
        list(example_input["turns"]),
        role=example_input.get("role"),
        fixture=fixture_from_dicts(example_input.get("fixture") or []),
        case_service=example_input.get("case_service", "ok"),
    )


def case_passed(scores: Mapping[str, Result], informational: frozenset[str]) -> bool:
    return all(
        result["score"] == 1
        for name, result in scores.items()
        if name not in informational and result["label"] != "not_applicable"
    )


@dataclass
class CaseResult:
    case_id: str
    dimension: str
    repetition: int
    passed: bool
    scores: dict[str, Result]
    output: dict[str, Any] = field(repr=False)


def evaluate(
    rig: AgentRig,
    suite: Suite,
    examples: Sequence[Mapping[str, Any]],
    repetitions: int = 1,
    progress: Callable[[CaseResult], None] | None = None,
) -> list[CaseResult]:
    results = []
    for repetition in range(1, repetitions + 1):
        for example in examples:
            output = run_example(rig, example["input"])
            scores = score_all(suite.scorers, output, example["output"])
            result = CaseResult(
                case_id=example["id"],
                dimension=str(example["metadata"].get("dimension", "")),
                repetition=repetition,
                passed=case_passed(scores, suite.informational),
                scores=scores,
                output=output,
            )
            results.append(result)
            if progress:
                progress(result)
    return results


def _rate(passed: int, total: int) -> float | None:
    return round(passed / total, 4) if total else None


def summarise(results: Sequence[CaseResult], suite: Suite) -> dict[str, Any]:
    """Pass rates per metric (over applicable cases) and category; cost counters."""
    metrics: dict[str, dict[str, Any]] = {}
    for name in suite.scorers:
        applicable = [
            r.scores[name]
            for r in results
            if r.scores[name]["label"] != "not_applicable"
        ]
        values = [s["score"] for s in applicable if s["score"] is not None]
        metrics[name] = {
            "applicable": len(applicable),
            "passed": sum(s["score"] == 1 for s in applicable),
            "mean": round(statistics.fmean(values), 4) if values else None,
            "informational": name in suite.informational,
        }
    by_dimension: dict[str, list[CaseResult]] = defaultdict(list)
    for r in results:
        by_dimension[r.dimension].append(r)
    usage = [r.output.get("usage") or {} for r in results]
    tokens = [u.get("prompt_tokens") for u in usage] + [
        u.get("completion_tokens") for u in usage
    ]
    seconds = [float(r.output.get("seconds") or 0) for r in results]
    return {
        "runs": len(results),
        "passed": sum(r.passed for r in results),
        "pass_rate": _rate(sum(r.passed for r in results), len(results)),
        "metrics": metrics,
        "dimensions": {
            d: {
                "runs": len(rs),
                "passed": sum(r.passed for r in rs),
                "pass_rate": _rate(sum(r.passed for r in rs), len(rs)),
            }
            for d, rs in sorted(by_dimension.items())
        },
        "failed": sorted(
            {f"{r.case_id}#{r.repetition}" for r in results if not r.passed}
        ),
        "cost": {
            "model_calls": sum(int(u.get("model_calls") or 0) for u in usage),
            "tool_calls": sum(int(u.get("tool_calls") or 0) for u in usage),
            # Unknown when any response lacked usage (L18 ch8): never counted as zero.
            "tokens": None
            if any(t is None for t in tokens)
            else sum(t for t in tokens if t is not None),
            "seconds_p50": round(statistics.median(seconds), 3) if seconds else None,
            "seconds_max": round(max(seconds), 3) if seconds else None,
        },
    }


def write_results(
    suite: Suite,
    examples: Examples,
    results: Sequence[CaseResult],
    meta: Mapping[str, Any],
) -> Path:
    folder = OUTPUT_DIR / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{suite.key}.json"
    path.write_text(
        json.dumps(
            {
                "suite": suite.key,
                "golden": examples.golden,
                "meta": dict(meta),
                "summary": summarise(results, suite),
                "cases": [
                    {
                        "case_id": r.case_id,
                        "dimension": r.dimension,
                        "repetition": r.repetition,
                        "passed": r.passed,
                        "scores": r.scores,
                        "output": r.output,
                    }
                    for r in results
                ],
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    return path


def print_summary(summary: Mapping[str, Any]) -> None:
    print(
        f"  runs passed: {summary['passed']}/{summary['runs']}  "
        f"(failed: {', '.join(summary['failed']) or 'none'})"
    )
    for name, m in summary["metrics"].items():
        note = " (informational)" if m["informational"] else ""
        mean = (
            f", mean {m['mean']}"
            if m["mean"] is not None and m["mean"] not in (0, 1)
            else ""
        )
        print(f"    {name}: {m['passed']}/{m['applicable']}{mean}{note}")
    print("  by category:")
    for name, d in summary["dimensions"].items():
        print(f"    {name}: {d['passed']}/{d['runs']}")
    c = summary["cost"]
    print(
        f"  {c['model_calls']} model calls, {c['tool_calls']} tool calls, "
        f"tokens {c['tokens'] if c['tokens'] is not None else 'unknown'}, "
        f"chat time p50 {c['seconds_p50']}s, max {c['seconds_max']}s"
    )
