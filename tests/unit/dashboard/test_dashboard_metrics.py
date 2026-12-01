"""The dashboard's data layer and measures (D-039), on spans shaped like Phoenix's."""

import math
from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest
from municipal_dashboard import metrics
from municipal_dashboard.demo import demo_fixture, span
from municipal_dashboard.metrics import Prices, Rate
from municipal_dashboard.source import (
    PhoenixSource,
    SourceUnavailable,
    evaluation_runs_frame,
    spans_to_frame,
)

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
PRICES = Prices(input_per_mtok=0.25, output_per_mtok=2.0)


class ListReader:
    """Phoenix's `get_spans`, over a dict of projects (name and kind filters, start time)."""

    def __init__(self, projects: dict[str, list[dict]]) -> None:
        self.projects = projects
        self.calls: list[dict] = []

    def get_spans(
        self, *, project_identifier, start_time=None, name=None, span_kind=None, limit=100
    ):
        self.calls.append({"project": project_identifier, "name": name, "kind": span_kind})
        spans = self.projects.get(project_identifier, [])
        spans = [s for s in spans if name is None or s["name"] == name]
        spans = [s for s in spans if span_kind is None or s["span_kind"] == span_kind]
        return [
            s for s in spans if start_time is None or pd.Timestamp(s["start_time"]) >= start_time
        ]


def small_chat() -> list[dict]:
    """One chat, two turns: an answered search (2 model calls), then a stopped turn."""
    t0 = NOW - timedelta(minutes=10)
    return [
        span(
            "chat.turn",
            "c1",
            t0,
            4.0,
            {"chat.outcome": "answered", "chat.path": "agent"},
            span_id="turn1",
        ),
        span(
            "agent.run",
            "c1",
            t0,
            3.9,
            {
                "agent.outcome": "answered",
                "agent.model_calls": 2,
                "agent.tools_called": ["search_policies"],
                "agent.citations": 2,
                "context.passages": 5,
                "context.history_messages": 0,
                "context.history_kept": 0,
                "agent.prompt.agent_system": "v5",
                "agent.prompt.agent_system.hash": "h5",
                "agent.prompt.agent_final_passages": "v4",
                "agent.prompt.agent_final_passages.hash": "f4",
                "agent.prompt.agent_final_no_passages": "v4",
                "agent.prompt.agent_final_no_passages.hash": "n4",
            },
        ),
        span(
            "ChatCompletion",
            "c1",
            t0 + timedelta(seconds=1),
            1,
            {
                "llm.token_count.prompt": 1_000_000,
                "llm.token_count.completion": 0,
                "llm.token_count.total": 1_000_000,
            },
            kind="LLM",
            span_id="l1",
        ),
        span(
            "ChatCompletion",
            "c1",
            t0 + timedelta(seconds=3),
            1,
            {
                "llm.token_count.prompt": 0,
                "llm.token_count.completion": 500_000,
                "llm.token_count.total": 500_000,
            },
            kind="LLM",
            span_id="l2",
        ),
        span(
            "search_policies",
            "c1",
            t0 + timedelta(seconds=2),
            0.5,
            {"tool.outcome": "ok"},
            kind="TOOL",
        ),
        span(
            "retrieval.search",
            "c1",
            t0 + timedelta(seconds=2),
            0.4,
            {"retrieval.status": "ok"},
            kind="RETRIEVER",
        ),
        # Second turn of the same chat (same trace): stopped, one model call.
        span(
            "chat.turn",
            "c1",
            t0 + timedelta(minutes=2),
            30.0,
            {"chat.outcome": "stopped:deadline", "chat.path": "agent"},
            status="ERROR",
            span_id="turn2",
        ),
        span(
            "agent.run",
            "c1",
            t0 + timedelta(minutes=2),
            30.0,
            {
                "agent.outcome": "stopped:deadline",
                "agent.model_calls": 1,
                "agent.tools_called": [],
                "context.history_messages": 2,
                "context.history_kept": 0,
            },
            status="ERROR",
        ),
        span(
            "ChatCompletion",
            "c1",
            t0 + timedelta(minutes=2, seconds=1),
            25,
            {
                "llm.token_count.prompt": 2_000_000,
                "llm.token_count.completion": 0,
                "llm.token_count.total": 2_000_000,
            },
            kind="LLM",
            span_id="l3",
        ),
    ]


@pytest.fixture
def live():
    source = PhoenixSource(
        "http://phoenix",
        "municipal-assistant",
        reader=ListReader({"municipal-assistant": small_chat()}),
    )
    return source.live(NOW - timedelta(hours=1))


# ---------------------------------------------------------------- source


def test_spans_become_rows_with_base_columns_and_attributes() -> None:
    frame = spans_to_frame(small_chat()[:1], {"chat.outcome": "outcome"})
    row = frame.iloc[0]
    assert (row["trace_id"], row["span_id"], row["outcome"], row["latency_s"]) == (
        "c1",
        "turn1",
        "answered",
        4.0,
    )
    assert str(row["start"].tz) == "UTC"


def test_the_source_asks_phoenix_for_each_kind_of_span(live) -> None:
    assert len(live.turns) == 2 and len(live.runs) == 2 and len(live.llm) == 3
    assert list(live.tools["outcome"]) == ["ok"] and len(live.retrievals) == 1


def test_an_unreachable_phoenix_is_an_error_and_a_missing_project_is_empty() -> None:
    class Down:
        def get_spans(self, **_):
            raise ConnectionError("refused")

    class NotFound(RuntimeError):
        response = type("Response", (), {"status_code": 404})()

    class Missing:
        def get_spans(self, **_):
            raise NotFound("404: no such project")

    with pytest.raises(SourceUnavailable, match="phoenix serve"):
        PhoenixSource("http://x", "p", reader=Down()).live(NOW)
    assert PhoenixSource("http://x", "p", reader=Missing()).live(NOW).turns.empty


# ---------------------------------------------------------------- live measures


def test_model_calls_are_assigned_to_their_turn_within_one_chat_trace(live) -> None:
    owners = metrics.assign_to_turns(live.llm, live.turns)
    assert list(owners) == ["turn1", "turn1", "turn2"]


def test_cost_is_estimated_per_turn_from_tokens_and_prices(live) -> None:
    table = metrics.turn_table(live, PRICES)
    by_turn = table.set_index("span_id")
    assert by_turn.loc["turn1", "cost"] == pytest.approx(0.25 + 1.0)  # 1M in + 0.5M out
    assert by_turn.loc["turn2", "cost"] == pytest.approx(0.5)
    summary = metrics.summarise_live(table, live.llm, PRICES)
    assert summary.cost == pytest.approx(1.75)
    assert summary.cost_per_answer == pytest.approx(1.75 / 2)
    assert (summary.success.hits, summary.success.n) == (1, 2)  # explicit numerator/denominator
    assert summary.chats == 1


def test_without_prices_there_is_no_cost_not_a_zero_cost(live) -> None:
    unknown = Prices(None, None)
    table = metrics.turn_table(live, unknown)
    summary = metrics.summarise_live(table, live.llm, unknown)
    assert summary.cost is None and summary.cost_per_answer is None
    assert summary.prompt_tokens == 3_000_000 and summary.tokens_per_answer == pytest.approx(
        1_750_000
    )
    series = metrics.time_series(
        table, live.llm, unknown, NOW - timedelta(hours=1), "1min", now=NOW
    )
    assert series["cumulative_cost"].isna().all()


def test_time_series_keep_quiet_buckets_and_accumulate_cost(live) -> None:
    table = metrics.turn_table(live, PRICES)
    since = NOW - timedelta(minutes=30)
    series = metrics.time_series(table, live.llm, PRICES, since, "1min", now=NOW)
    assert series["turns"].sum() == 2 and series["turns_failed"].sum() == 1
    assert (series["turns"] == 0).sum() > 20  # quiet minutes are zeros, not gaps
    assert series["cumulative_cost"].iloc[-1] == pytest.approx(1.75)
    assert series["cumulative_cost"].is_monotonic_increasing


def test_rates_without_a_denominator_are_none_not_zero() -> None:
    assert Rate(0, 0).value is None and Rate(1, 4).value == 0.25
    empty = metrics.rag_health(PhoenixSource("x", "p", reader=ListReader({})).live(NOW))
    assert empty.grounded.value is None and empty.passages_mean is None


def test_rag_and_agent_health(live) -> None:
    rag = metrics.rag_health(live)
    assert (rag.search_turns.hits, rag.search_turns.n) == (1, 2)
    assert rag.grounded.value == 1.0 and rag.abstained.value == 0.0 and rag.passages_mean == 5
    agent = metrics.agent_health(live)
    assert (agent.completed.hits, agent.completed.n) == (1, 2)
    assert agent.model_calls_max == 2 and agent.history_trimmed.value == 1.0  # 2 sent, 0 kept
    assert list(metrics.stop_reasons(live.runs)["reason"]) == ["stopped:deadline"]


def test_the_bucket_size_follows_the_window() -> None:
    assert metrics.bucket_size(timedelta(minutes=15)) == "30s"
    assert metrics.bucket_size(timedelta(days=7)) == "6h"


# ---------------------------------------------------------------- offline and the deployed prompt


def test_evaluation_runs_become_rows_with_metric_and_category_columns() -> None:
    runs = evaluation_runs_frame(demo_fixture(NOW)["evaluators"])
    assert list(runs["suite"].unique()) == ["agent", "rag"] or set(runs["suite"]) == {
        "agent",
        "rag",
    }
    assert runs["start"].is_monotonic_decreasing
    assert "metric.write_safety" in runs and "category.happy_path" in runs
    assert set(runs["prompt_label"]) == {"v3", "v4"}
    legacy = evaluation_runs_frame(
        [span("evaluation.run", "e", NOW, 1, {"evaluation.prompt.name": "agent-v3"})]
    )
    assert legacy.iloc[0]["prompt_label"] == "agent-v3"


def test_the_deployed_prompt_is_the_newest_live_one_else_the_local_selection(live) -> None:
    deployed = metrics.deployed_prompt(live.runs, {"agent_system": ("v9", "x")})
    assert deployed["source"] == "live"
    assert deployed["versions"]["agent_system"] == ("v5", "h5")
    local = metrics.deployed_prompt(live.runs.iloc[0:0], {"agent_system": ("v9", "x")})
    assert local == {"source": "local", "seen": None, "versions": {"agent_system": ("v9", "x")}}


def test_the_scorecard_compares_with_another_prompt_on_the_same_dataset_version() -> None:
    evaluations = evaluation_runs_frame(demo_fixture(NOW)["evaluators"])
    v4 = {
        name: ("v4", h)
        for name, h in __import__("municipal_dashboard.demo", fromlist=["PROMPTS"])
        .PROMPTS["v4"]
        .items()
    }
    agent, rag = metrics.prompt_scorecard(evaluations, v4)
    assert agent.run is not None and agent.run["prompt_label"] == "v4"
    assert agent.reference is not None and agent.reference["prompt_label"] == "v3"
    assert agent.delta("pass_rate") == pytest.approx(0.06)
    nothing = metrics.prompt_scorecard(evaluations, {"agent_system": ("v99", "zz")})
    assert all(score.run is None and score.delta("pass_rate") is None for score in nothing)


def test_the_demo_fixture_feeds_every_live_panel() -> None:
    fixture = demo_fixture(NOW)
    live = PhoenixSource("x", "municipal-assistant", reader=ListReader(fixture)).live(
        NOW - timedelta(hours=3)
    )
    table = metrics.turn_table(live, PRICES)
    summary = metrics.summarise_live(table, live.llm, PRICES)
    assert summary.turns == 60 and summary.cost and not math.isnan(summary.cost)
    traffic = metrics.prompts_in_traffic(live.runs)
    assert set(traffic["prompt_agent_system"]) == {"v3", "v4"}


def test_no_known_prompt_matches_no_run() -> None:
    evaluations = evaluation_runs_frame(demo_fixture(NOW)["evaluators"])
    assert metrics.runs_for_prompt(evaluations, {}).empty
    assert all(score.run is None for score in metrics.prompt_scorecard(evaluations, {}))


def test_the_changelog_entry_of_a_version_is_found() -> None:
    from municipal_dashboard.prompts import changelog_entry, short_versions

    changelog = "# Log\n\n### agent_system v4\n\n- Language rule.\n\n### agent_system v3\n\n- Old.\n\n## chat_system\n"
    assert changelog_entry(changelog, "agent_system", "v4") == "- Language rule."
    assert changelog_entry(changelog, "agent_system", "v3") == "- Old."
    assert changelog_entry(changelog, "agent_system", "v9") is None
    assert short_versions({"agent_system": ("v5", "h"), "agent_final_passages": ("v4", "f")}) == (
        "system v5 · final v4"
    )


def test_the_local_selection_reports_a_missing_version_instead_of_raising() -> None:
    from municipal_assistant.config import Settings
    from municipal_dashboard.prompts import local_selection

    good = local_selection(Settings(_env_file=None))
    assert good.error is None and set(good.versions) == {
        "agent_system",
        "agent_final_passages",
        "agent_final_no_passages",
    }
    bad = local_selection(Settings(_env_file=None, PROMPT_AGENT_SYSTEM="v999"))
    assert bad.versions == {} and "v999" in (bad.error or "")
