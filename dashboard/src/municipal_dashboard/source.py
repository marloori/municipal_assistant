"""Where the dashboard's numbers come from: Phoenix, read through its REST API (D-039).

Two projects, both already written by the app (docs/tracing.md):

- **Live** (`PHOENIX_PROJECT_NAME`): one `chat.turn` per message, with its `agent.run`
  (outcome, prompt versions, model and tool calls, citations), the LLM calls (token
  counts), the tool calls (`tool.outcome`), `retrieval.search` and `chat.confirm`.
- **Offline** (`evaluators`): one `evaluation.run` per experiment, carrying the pass rate
  of every metric and category, the prompt versions, the model and the dataset version.

Each kind of span becomes one table (a pandas DataFrame), with the same base columns:
`trace_id`, `span_id`, `parent_id`, `start`, `end`, `latency_s`, `status` and the
attributes the dashboard reads. Nothing is written to Phoenix, and no message text is
read: only outcomes, counts, ids, versions and timings.
"""

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

import pandas as pd

EVALUATORS_PROJECT = "evaluators"
PROMPT_NAMES = ("agent_system", "agent_final_passages", "agent_final_no_passages")

BASE_COLUMNS = ["trace_id", "span_id", "parent_id", "name", "start", "end", "latency_s", "status"]

# Attribute -> column, per kind of live span. Lists stay lists (e.g. tools called).
TURN_ATTRIBUTES = {
    "chat.outcome": "outcome",
    "chat.path": "path",
    "chat.role": "role",
    "chat.citations": "citations",
    "chat.message_number": "message_number",
    "session.id": "session_id",
}
RUN_ATTRIBUTES = {
    "agent.outcome": "outcome",
    "agent.role": "role",
    "agent.model_calls": "model_calls",
    "agent.tools_called": "tools_called",
    "agent.citations": "citations",
    "agent.proposal": "proposal",
    "context.passages": "passages",
    "context.history_messages": "history_messages",
    "context.history_kept": "history_kept",
    "context.retrieved_tokens_used": "retrieved_tokens_used",
    "context.retrieved_budget_tokens": "retrieved_budget_tokens",
    **{f"agent.prompt.{name}": f"prompt_{name}" for name in PROMPT_NAMES},
    **{f"agent.prompt.{name}.hash": f"prompt_{name}_hash" for name in PROMPT_NAMES},
}
LLM_ATTRIBUTES = {
    "llm.model_name": "model",
    "llm.token_count.prompt": "prompt_tokens",
    "llm.token_count.completion": "completion_tokens",
    "llm.token_count.total": "total_tokens",
    "llm.token_count.completion_details.reasoning": "reasoning_tokens",
    "llm.finish_reason": "finish_reason",
}
TOOL_ATTRIBUTES = {"tool.outcome": "outcome", "tool.result_tokens": "result_tokens"}
RETRIEVAL_ATTRIBUTES = {
    "retrieval.status": "outcome",
    "retrieval.hits": "hits",
    "retrieval.passages": "passages",
    "retrieval.left_out": "left_out",
    "retrieval.mode": "mode",
}
CONFIRM_ATTRIBUTES = {
    "confirm.decision": "decision",
    "confirm.outcome": "outcome",
    "confirm.proposal": "proposal",
    "confirm.write_kind": "write_kind",
}


def timestamp(value: Any) -> pd.Timestamp | None:
    """A UTC timestamp, or None for a missing or unreadable value."""
    if value is None:
        return None
    try:
        parsed = pd.Timestamp(value)
    except (TypeError, ValueError):
        return None
    if not isinstance(parsed, pd.Timestamp):  # NaT
        return None
    return parsed.tz_localize("UTC") if parsed.tzinfo is None else parsed.tz_convert("UTC")


def utc_timestamp(value: Any) -> pd.Timestamp:
    """Like `timestamp`, for a value that must be a time (e.g. a window start)."""
    parsed = timestamp(value)
    if parsed is None:
        raise ValueError(f"Not a time: {value!r}")
    return parsed


class SourceUnavailable(RuntimeError):
    """Phoenix did not answer: the dashboard says so instead of showing empty plots."""


class SpanReader(Protocol):
    """What the dashboard needs from a span store: Phoenix's `get_spans`, or a fixture."""

    def get_spans(
        self,
        *,
        project_identifier: str,
        start_time: datetime | None = None,
        name: str | None = None,
        span_kind: str | None = None,
        limit: int = 100,
    ) -> Sequence[Mapping[str, Any]]: ...


@dataclass(frozen=True)
class LiveData:
    turns: pd.DataFrame
    runs: pd.DataFrame
    llm: pd.DataFrame
    tools: pd.DataFrame
    retrievals: pd.DataFrame
    confirms: pd.DataFrame
    since: pd.Timestamp


def spans_to_frame(
    spans: Iterable[Mapping[str, Any]], attributes: Mapping[str, str]
) -> pd.DataFrame:
    """One row per span: the base columns, then one column per wanted attribute."""
    rows = []
    for span in spans:
        context = span.get("context") or {}
        values = span.get("attributes") or {}
        start = timestamp(span.get("start_time"))
        end = timestamp(span.get("end_time"))
        row: dict[str, Any] = {
            "trace_id": context.get("trace_id"),
            "span_id": context.get("span_id") or span.get("id"),
            "parent_id": span.get("parent_id"),
            "name": span.get("name"),
            "start": start,
            "end": end,
            "latency_s": (end - start).total_seconds() if start and end else None,
            "status": span.get("status_code") or "UNSET",
        }
        for key, column in attributes.items():
            row[column] = values.get(key)
        rows.append(row)
    frame = pd.DataFrame(rows, columns=[*BASE_COLUMNS, *attributes.values()])
    for column in ("start", "end"):
        frame[column] = pd.to_datetime(frame[column], utc=True)
    return frame.sort_values("start", ignore_index=True)


def evaluation_runs_frame(spans: Iterable[Mapping[str, Any]]) -> pd.DataFrame:
    """One row per `evaluation.run`. Metric and category pass rates become columns named
    `metric.<name>` and `category.<name>`; the prompt versions `prompt_<name>`."""
    rows = []
    for span in spans:
        a = span.get("attributes") or {}
        row: dict[str, Any] = {
            "start": timestamp(span.get("start_time")),
            "status": span.get("status_code") or "UNSET",
            "trace_id": (span.get("context") or {}).get("trace_id"),
            "suite": a.get("evaluation.suite"),
            "experiment": a.get("evaluation.experiment.name"),
            "experiment_id": a.get("evaluation.experiment.id"),
            "experiment_url": a.get("evaluation.experiment.url"),
            "purpose": a.get("evaluation.purpose"),
            "notes": a.get("evaluation.notes"),
            "dataset": a.get("evaluation.dataset.name"),
            "dataset_version": a.get("evaluation.dataset.version_id"),
            "repetitions": a.get("evaluation.repetitions"),
            "model": a.get("evaluation.model"),
            "git_commit": a.get("evaluation.git_commit"),
            "git_dirty": a.get("evaluation.git_dirty"),
            "cases": a.get("evaluation.cases"),
            "cases_passed": a.get("evaluation.cases_passed"),
            "pass_rate": a.get("evaluation.pass_rate"),
            "model_calls_mean": a.get("evaluation.agent.model_calls_mean"),
            "total_tokens": a.get("evaluation.agent.total_tokens"),
            "latency_p50_s": a.get("evaluation.task.latency_p50_seconds"),
            "duration_s": a.get("evaluation.duration_seconds"),
        }
        for name in PROMPT_NAMES:
            row[f"prompt_{name}"] = a.get(f"evaluation.prompt.{name}")
            row[f"prompt_{name}_hash"] = a.get(f"evaluation.prompt.{name}.hash")
        # Runs before D-038 carry one label for the whole bundle (e.g. "agent-v3").
        row["prompt_legacy"] = a.get("evaluation.prompt.name")
        for key, value in a.items():
            parts = key.split(".")
            if (
                len(parts) == 4
                and parts[:2] == ["evaluation", "evaluator"]
                and parts[3] == "pass_rate"
            ):
                row[f"metric.{parts[2]}"] = value
            elif (
                len(parts) == 4
                and parts[:2] == ["evaluation", "dimension"]
                and parts[3] == "pass_rate"
            ):
                row[f"category.{parts[2]}"] = value
        rows.append(row)
    frame = pd.DataFrame(rows)
    if frame.empty:
        return pd.DataFrame(columns=["start", "suite", "pass_rate"])
    frame["start"] = pd.to_datetime(frame["start"], utc=True)
    frame["prompt_label"] = frame.apply(prompt_label, axis=1)
    return frame.sort_values("start", ascending=False, ignore_index=True)


def prompt_label(row: Mapping[str, Any]) -> str:
    """`v5` when the three prompts share a label, `v5-v4-v4` otherwise; the legacy bundle
    label for runs before D-038; `unknown` when nothing was recorded."""
    labels = [str(row.get(f"prompt_{name}") or "") for name in PROMPT_NAMES]
    if all(labels):
        return labels[0] if len(set(labels)) == 1 else "-".join(labels)
    legacy = row.get("prompt_legacy")
    return str(legacy) if isinstance(legacy, str) and legacy else "unknown"


class PhoenixSource:
    """Reads the live project and the evaluation runs. `reader` defaults to Phoenix's client."""

    def __init__(
        self,
        base_url: str,
        project: str,
        *,
        max_spans: int = 5_000,
        reader: SpanReader | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.project = project
        self.max_spans = max_spans
        self._reader: SpanReader = reader or _PhoenixReader(self.base_url)

    def _spans(
        self, project: str, since: datetime | None, limit: int | None = None, **filters: str
    ) -> list[Mapping[str, Any]]:
        try:
            return list(
                self._reader.get_spans(
                    project_identifier=project,
                    start_time=since,
                    limit=limit or self.max_spans,
                    **filters,  # type: ignore[arg-type]
                )
            )
        except Exception as error:
            if _is_missing_project(error):
                return []  # no span sent yet: an empty project, not an outage
            raise SourceUnavailable(
                f"Phoenix at {self.base_url} did not answer ({type(error).__name__}). "
                "Is it running? `uv run phoenix serve`"
            ) from error

    def live(self, since: datetime) -> LiveData:
        p = self.project
        return LiveData(
            turns=spans_to_frame(self._spans(p, since, name="chat.turn"), TURN_ATTRIBUTES),
            runs=spans_to_frame(self._spans(p, since, name="agent.run"), RUN_ATTRIBUTES),
            llm=spans_to_frame(self._spans(p, since, span_kind="LLM"), LLM_ATTRIBUTES),
            tools=spans_to_frame(self._spans(p, since, span_kind="TOOL"), TOOL_ATTRIBUTES),
            retrievals=spans_to_frame(
                self._spans(p, since, name="retrieval.search"), RETRIEVAL_ATTRIBUTES
            ),
            confirms=spans_to_frame(self._spans(p, since, name="chat.confirm"), CONFIRM_ATTRIBUTES),
            since=utc_timestamp(since),
        )

    def latest_run(self) -> pd.DataFrame:
        """The newest `agent.run`, whatever its age: the prompt the server last answered with.
        Phoenix returns the newest spans first; a fixture is in time order."""
        spans = self._spans(self.project, None, limit=1, name="agent.run")
        return spans_to_frame(spans, RUN_ATTRIBUTES).tail(1)

    def evaluation_runs(self) -> pd.DataFrame:
        return evaluation_runs_frame(self._spans(EVALUATORS_PROJECT, None, name="evaluation.run"))


class _PhoenixReader:
    """Phoenix's REST client, reduced to the one call the dashboard makes."""

    def __init__(self, base_url: str) -> None:
        from phoenix.client import Client

        self._client = Client(base_url=base_url)

    def get_spans(
        self,
        *,
        project_identifier: str,
        start_time: datetime | None = None,
        name: str | None = None,
        span_kind: str | None = None,
        limit: int = 100,
    ) -> list[Mapping[str, Any]]:
        spans = self._client.spans.get_spans(
            project_identifier=project_identifier,
            start_time=start_time,
            name=name,
            span_kind=span_kind,
            limit=limit,
        )
        return [dict(span) for span in spans]


def _is_missing_project(error: Exception) -> bool:
    response = getattr(error, "response", None)
    return getattr(response, "status_code", None) == 404


class FixtureReader:
    """Spans from a JSON file shaped like Phoenix's answer: `{"<project>": [span, ...]}`.

    For tests, and for trying the dashboard without traffic (`DASHBOARD_FIXTURE`). Filters
    behave as Phoenix's do: by name or kind, and by start time.
    """

    def __init__(self, path: Path) -> None:
        self._projects: dict[str, list[Mapping[str, Any]]] = json.loads(
            path.read_text(encoding="utf-8")
        )

    def get_spans(
        self,
        *,
        project_identifier: str,
        start_time: datetime | None = None,
        name: str | None = None,
        span_kind: str | None = None,
        limit: int = 100,
    ) -> list[Mapping[str, Any]]:
        spans = self._projects.get(project_identifier, [])
        if name is not None:
            spans = [s for s in spans if s.get("name") == name]
        if span_kind is not None:
            spans = [s for s in spans if s.get("span_kind") == span_kind]
        if start_time is not None:
            since = utc_timestamp(start_time)
            spans = [s for s in spans if utc_timestamp(s["start_time"]) >= since]
        return spans[-limit:]
