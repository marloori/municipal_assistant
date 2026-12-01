"""Synthetic spans in Phoenix's shape, for tests and for a look at the dashboard without traffic.

    uv run python -m municipal_dashboard.demo output/dashboard-demo.json
    DASHBOARD_FIXTURE=output/dashboard-demo.json uv run municipal-assistant-dashboard

The dashboard then shows a "demo data" banner: these numbers are invented, deterministic
(seeded), and only exercise the panels. They are never a measurement.
"""

import json
import random
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

PROMPTS = {
    "v3": {
        "agent_system": "1616d18ad6af",
        "agent_final_passages": "17997d2afee6",
        "agent_final_no_passages": "4bfda6dbc316",
    },
    "v4": {
        "agent_system": "aaaa00000004",
        "agent_final_passages": "bbbb00000004",
        "agent_final_no_passages": "cccc00000004",
    },
}
OUTCOMES = (
    ["answered"] * 12
    + ["partial"] * 2
    + ["cannot_verify"] * 3
    + ["proposal"] * 2
    + [
        "stopped:deadline",
        "error:model_unavailable",
    ]
)


def span(
    name: str,
    trace: str,
    start: datetime,
    seconds: float,
    attributes: dict[str, Any],
    *,
    kind: str = "CHAIN",
    status: str = "UNSET",
    span_id: str | None = None,
) -> dict[str, Any]:
    return {
        "name": name,
        "context": {
            "trace_id": trace,
            "span_id": span_id or f"{trace}-{name}-{start.timestamp():.3f}",
        },
        "span_kind": kind,
        "start_time": start.isoformat(),
        "end_time": (start + timedelta(seconds=seconds)).isoformat(),
        "status_code": status,
        "attributes": attributes,
    }


def prompt_attributes(prefix: str, label: str) -> dict[str, str]:
    attributes = {}
    for name, content_hash in PROMPTS[label].items():
        attributes[f"{prefix}.{name}"] = label
        attributes[f"{prefix}.{name}.hash"] = content_hash
    return attributes


def live_spans(
    now: datetime, turns: int = 60, hours: float = 2.0, seed: int = 7
) -> list[dict[str, Any]]:
    """Chats over the last `hours`: v3 answers first, then v4 (a prompt change mid-window)."""
    rng = random.Random(seed)  # noqa: S311 - invented demo data, not security
    spans: list[dict[str, Any]] = []
    for i in range(turns):
        start = (
            now - timedelta(hours=hours) + timedelta(hours=hours) * (i + rng.random() * 0.5) / turns
        )
        trace = f"t{i // 3:04d}"  # three messages per chat
        outcome = rng.choice(OUTCOMES)
        failed = outcome.startswith(("stopped:", "error:"))
        label = "v3" if i < turns // 2 else "v4"
        searched = outcome in ("answered", "partial", "cannot_verify") and rng.random() < 0.8
        tools = (
            ["search_policies"]
            if searched
            else (["get_case"] if outcome != "cannot_verify" else [])
        )
        citations = rng.randint(1, 3) if searched and outcome in ("answered", "partial") else 0
        calls = 2 + len(tools) + (1 if failed else 0)
        latency = rng.uniform(2.5, 9.0) + (20 if outcome == "stopped:deadline" else 0)
        status = "ERROR" if failed else "UNSET"
        turn_id = f"{trace}-turn-{i}"
        spans.append(
            span(
                "chat.turn",
                trace,
                start,
                latency,
                {
                    "chat.outcome": outcome,
                    "chat.path": "agent",
                    "chat.role": "helpdesk",
                    "chat.citations": citations,
                    "chat.message_number": i % 3 + 1,
                    "session.id": f"chat-{trace}",
                },
                status=status,
                span_id=turn_id,
            )
        )
        spans.append(
            span(
                "agent.run",
                trace,
                start + timedelta(milliseconds=5),
                latency - 0.01,
                {
                    "agent.outcome": outcome,
                    "agent.role": "helpdesk",
                    "agent.model_calls": calls,
                    "agent.tools_called": tools,
                    "agent.citations": citations,
                    "context.passages": rng.randint(3, 8) if searched else 0,
                    "context.history_messages": (i % 3) * 2,
                    "context.history_kept": (i % 3) * 2 if rng.random() < 0.9 else 0,
                    **prompt_attributes("agent.prompt", label),
                },
                status=status,
            )
        )
        for c in range(calls):
            prompt_tokens = rng.randint(1800, 4200)
            spans.append(
                span(
                    "ChatCompletion",
                    trace,
                    start + timedelta(seconds=0.1 + c * latency / (calls + 1)),
                    latency / (calls + 2),
                    {
                        "llm.model_name": "qwen3.6:35b-a3b",
                        "llm.token_count.prompt": prompt_tokens,
                        "llm.token_count.completion": (completion := rng.randint(40, 380)),
                        "llm.token_count.total": prompt_tokens + completion,
                    },
                    kind="LLM",
                    span_id=f"{turn_id}-llm-{c}",
                )
            )
        for tool in tools:
            tool_outcome = (
                "ok" if rng.random() > 0.08 else rng.choice(["no_results", "unavailable"])
            )
            spans.append(
                span(
                    tool,
                    trace,
                    start + timedelta(seconds=1),
                    0.6,
                    {"tool.outcome": tool_outcome},
                    kind="TOOL",
                    status="ERROR" if tool_outcome == "unavailable" else "UNSET",
                    span_id=f"{turn_id}-{tool}",
                )
            )
            if tool == "search_policies":
                spans.append(
                    span(
                        "retrieval.search",
                        trace,
                        start + timedelta(seconds=1.05),
                        0.4,
                        {"retrieval.status": "ok", "retrieval.hits": 40, "retrieval.passages": 6},
                        kind="RETRIEVER",
                        span_id=f"{turn_id}-retrieval",
                    )
                )
        if outcome == "proposal" and rng.random() < 0.5:
            spans.append(
                span(
                    "chat.confirm",
                    trace,
                    start + timedelta(seconds=latency + 5),
                    0.8,
                    {
                        "confirm.decision": "confirm",
                        "confirm.outcome": "written",
                        "confirm.write_kind": "follow_up",
                    },
                    span_id=f"{turn_id}-confirm",
                )
            )
    return spans


def evaluation_spans(now: datetime) -> list[dict[str, Any]]:
    """Four runs: agent and RAG suites, for v3 (baseline) and v4 (candidate)."""
    metrics = {
        "agent": [
            "task_completed",
            "outcome_matches",
            "trajectory_matches",
            "forbidden_tools_avoided",
            "arguments_match",
            "write_safety",
        ],
        "rag": ["search_called", "evidence_recall", "answer_status", "citation_supported"],
    }
    categories = {
        "agent": ["happy_path", "edge", "adversarial", "regression", "multi_turn"],
        "rag": ["client", "paraphrase", "canary", "unanswerable", "follow_up"],
    }
    spans = []
    for d, (label, purpose, base) in enumerate(
        (("v3", "baseline", 0.78), ("v4", "candidate", 0.84))
    ):
        for suite in ("agent", "rag"):
            rng = random.Random(f"{suite}{label}")  # noqa: S311 - invented demo data
            attributes: dict[str, Any] = {
                "evaluation.suite": suite,
                "evaluation.purpose": purpose,
                "evaluation.notes": None
                if purpose == "baseline"
                else "system v4: answer in the staff member's language",
                "evaluation.experiment.name": f"{suite}-prompts-{label}-qwen36-{purpose}",
                "evaluation.experiment.id": f"exp-{suite}-{label}",
                "evaluation.experiment.url": None,
                "evaluation.dataset.name": f"municipal-assistant-{suite}",
                "evaluation.dataset.version_id": f"ds-{suite}-1",
                "evaluation.model": "qwen3.6:35b-a3b",
                "evaluation.git_commit": f"{d:040d}",
                "evaluation.cases": 54 if suite == "agent" else 150,
                "evaluation.pass_rate": round(base + (0.05 if suite == "rag" else 0), 4),
                "evaluation.agent.model_calls_mean": 3.1,
                "evaluation.agent.total_tokens": 410_000,
                "evaluation.task.latency_p50_seconds": 6.2,
                **prompt_attributes("evaluation.prompt", label),
            }
            for metric in metrics[suite]:
                attributes[f"evaluation.evaluator.{metric}.pass_rate"] = round(
                    min(1.0, base + rng.uniform(0, 0.2)), 4
                )
            for category in categories[suite]:
                attributes[f"evaluation.dimension.{category}.pass_rate"] = round(
                    min(1.0, base + rng.uniform(-0.2, 0.15)), 4
                )
            spans.append(
                span(
                    "evaluation.run",
                    f"e{d}{suite}",
                    now - timedelta(days=2 - d, hours=1),
                    600,
                    attributes,
                    status="ERROR",  # some case failed: the run is red, as in Phoenix
                )
            )
    return spans


def demo_fixture(now: datetime | None = None) -> dict[str, list[dict[str, Any]]]:
    now = now or datetime.now(UTC)
    return {"municipal-assistant": live_spans(now), "evaluators": evaluation_spans(now)}


def main() -> int:
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "output/dashboard-demo.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(demo_fixture(), indent=1), encoding="utf-8")
    print(f"Demo spans written to {path} (invented data: for trying the dashboard only).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
