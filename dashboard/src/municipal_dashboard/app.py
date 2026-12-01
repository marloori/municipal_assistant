"""The monitoring dashboard (D-039). Start it with `uv run municipal-assistant-dashboard`.

- Header: the prompt in production and how it scored, at a glance.
- Live: the traffic of the window, refreshed every DASHBOARD_REFRESH_S seconds without
  reloading the page.
- Offline: the evaluation runs (agent and RAG suites), their trend and a run-to-run
  comparison on the same dataset version.
- Prompts: the prompt files, their versions and changelog entries.

Read-only: it never writes to Phoenix, the app or the database.
"""

import html
import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st
from municipal_assistant.config import Settings, get_settings

from municipal_dashboard import charts, metrics, prompts, theme
from municipal_dashboard.metrics import Prices, Rate
from municipal_dashboard.source import (
    FixtureReader,
    LiveData,
    PhoenixSource,
    SourceUnavailable,
)

WINDOWS = {
    "15 minutes": timedelta(minutes=15),
    "1 hour": timedelta(hours=1),
    "6 hours": timedelta(hours=6),
    "24 hours": timedelta(days=1),
    "7 days": timedelta(days=7),
}
FIXTURE = os.getenv("DASHBOARD_FIXTURE")  # demo or test spans instead of Phoenix


def fixture_key() -> str:
    """Part of every cache key: a rewritten fixture file is read again."""
    if not FIXTURE:
        return ""
    path = Path(FIXTURE)
    return f"{path.resolve()}:{path.stat().st_mtime_ns}" if path.exists() else FIXTURE


# ---------------------------------------------------------------- formatting


def missing(value: object) -> bool:
    """None, NaN or NaT: a value Phoenix did not record."""
    return value is None or bool(pd.isna(value))  # type: ignore[arg-type]


def number(value: float | int | None, digits: int = 0) -> str:
    if missing(value):
        return "—"
    return f"{value:,.{digits}f}".replace(",", " ")  # thin space: 12 345


def percent(rate: Rate) -> tuple[str, str]:
    """`93%` and its explicit fraction `56 of 60` (L20 ch6), or a dash without data."""
    if rate.value is None:
        return "—", "no data in this window"
    return f"{rate.value:.0%}", f"{rate.hits} of {rate.n}"


def money(value: float | None, currency: str) -> str:
    if value is None or missing(value):
        return "—"
    symbol = {"USD": "$", "EUR": "€", "GBP": "£"}.get(currency.upper())
    amount = f"{value:,.4f}" if value >= 0.01 else f"{value:.6f}"
    return f"{symbol}{amount}" if symbol else f"{amount} {currency}"


def local_time(times: pd.Series) -> pd.Series:
    """UTC times (as Phoenix stores them) in this machine's time zone, for the axes."""
    zone = datetime.now().astimezone().tzinfo
    return times.dt.tz_convert(zone) if zone is not None else times


def seconds(value: float | None) -> str:
    return "—" if value is None or missing(value) else f"{value:.1f}s"


def ago(moment: datetime | None) -> str:
    if moment is None:
        return "never"
    delta = datetime.now(UTC) - moment
    if delta < timedelta(minutes=1):
        return "just now"
    if delta < timedelta(hours=1):
        return f"{int(delta.total_seconds() // 60)} min ago"
    if delta < timedelta(days=1):
        return f"{int(delta.total_seconds() // 3600)} h ago"
    return f"{delta.days} d ago"


@dataclass(frozen=True)
class Card:
    label: str
    value: str
    detail: str = ""
    tone: str = ""  # "", "accent", "warn", "bad"


def cards(items: list[Card]) -> None:
    """A row of number cards. Every dynamic text is escaped: it may come from Phoenix."""
    body = "".join(
        f'<div class="md-card {item.tone}"><div class="label">{html.escape(item.label)}</div>'
        f'<div class="value">{html.escape(item.value)}</div>'
        f'<div class="detail">{html.escape(item.detail)}</div></div>'
        for item in items
    )
    st.markdown(f'<div class="md-cards">{body}</div>', unsafe_allow_html=True)


def eyebrow(text: str) -> None:
    st.markdown(f'<div class="md-eyebrow">{html.escape(text)}</div>', unsafe_allow_html=True)


def rate_card(
    label: str, rate: Rate, *, good_high: bool = True, warn_at: float | None = None
) -> Card:
    value, detail = percent(rate)
    tone = ""
    if warn_at is not None and rate.value is not None:
        worse = rate.value < warn_at if good_high else rate.value > warn_at
        tone = "warn" if worse else ""
    return Card(label, value, detail, tone)


def plot(figure: object) -> None:
    st.plotly_chart(figure, width="stretch", config={"displayModeBar": False})


# ---------------------------------------------------------------- data


SETTINGS: Settings = get_settings()


@st.cache_resource(show_spinner=False)
def source(fixture: str = "") -> PhoenixSource:
    """`fixture`: `fixture_key()`, so each fixture file version gets its own reader."""
    reader = FixtureReader(Path(FIXTURE)) if FIXTURE else None
    return PhoenixSource(
        SETTINGS.phoenix_base_url,
        SETTINGS.phoenix_project_name,
        max_spans=SETTINGS.dashboard_max_spans,
        reader=reader,
    )


@st.cache_data(ttl=SETTINGS.dashboard_refresh_s, show_spinner=False)
def live_data(window: str, fixture: str = "") -> LiveData:
    return source(fixture).live(datetime.now(UTC) - WINDOWS[window])


EVALUATIONS_TTL_S = 60  # evaluation runs change only when someone runs one


@st.cache_data(ttl=EVALUATIONS_TTL_S, show_spinner=False)
def evaluation_runs(fixture: str = "") -> pd.DataFrame:
    return source(fixture).evaluation_runs()


@st.cache_data(ttl=SETTINGS.dashboard_refresh_s, show_spinner=False)
def latest_run(fixture: str = "") -> pd.DataFrame:
    return source(fixture).latest_run()


def prices() -> Prices:
    return Prices(
        SETTINGS.dashboard_price_input_per_mtok,
        SETTINGS.dashboard_price_output_per_mtok,
        SETTINGS.dashboard_currency,
    )


# ---------------------------------------------------------------- live


def live(window: str) -> None:
    """Everything from the live project, for one window. Reruns on its own timer."""
    try:
        data = live_data(window, fixture_key())
    except SourceUnavailable as error:
        st.error(str(error))
        return
    price = prices()
    table = metrics.turn_table(data, price)
    summary = metrics.summarise_live(table, data.llm, price)
    span = WINDOWS[window]
    series = metrics.time_series(table, data.llm, price, data.since, metrics.bucket_size(span))
    series["bucket"] = local_time(series["bucket"])  # the axis reads like the caption
    currency = price.currency

    st.caption(
        f"Last {window} · project `{SETTINGS.phoenix_project_name}` · updated "
        f"{datetime.now().astimezone():%H:%M:%S} · every {SETTINGS.dashboard_refresh_s}s"
    )
    success_value, success_detail = percent(summary.success)
    cards(
        [
            Card("Chat turns", number(summary.turns), f"{number(summary.chats)} chats", "accent"),
            Card(
                "Task success",
                success_value,
                success_detail,
                "bad" if summary.success.value is not None and summary.success.value < 0.9 else "",
            ),
            Card(
                "Latency p50",
                seconds(summary.latency_p50_s),
                f"p95 {seconds(summary.latency_p95_s)}",
            ),
            Card(
                "Tokens",
                number(summary.prompt_tokens + summary.completion_tokens),
                f"{number(summary.prompt_tokens)} in · {number(summary.completion_tokens)} out",
            ),
            Card(
                "Cost",
                money(summary.cost, currency),
                "estimate from token prices" if price.known else "no prices set",
                "" if price.known else "warn",
            ),
            Card(
                "Cost per answer",
                money(summary.cost_per_answer, currency),
                f"{number(summary.tokens_per_answer)} tokens per answer",
            ),
        ]
    )

    left, right = st.columns(2)
    with left:
        plot(charts.traffic(series))
    with right:
        plot(charts.tokens(series))
    left, right = st.columns(2)
    with left:
        plot(charts.cumulative_cost(series, currency))
    with right:
        plot(charts.cost_per_answer(series, currency))
    left, right = st.columns(2)
    with left:
        plot(charts.latency(series))
    with right:
        plot(charts.outcomes(metrics.outcome_counts(table)))

    eyebrow("RAG · live proxies (labelled metrics: Offline tab)")
    rag = metrics.rag_health(data)
    cards(
        [
            rate_card("Turns that searched", rag.search_turns),
            rate_card("Retrieval failures", rag.retrieval_failures, good_high=False, warn_at=0.02),
            rate_card("Searches with no result", rag.empty_searches, good_high=False, warn_at=0.2),
            Card("Passages shown", number(rag.passages_mean, 1), "per searching turn"),
            rate_card("Grounded answers", rag.grounded, warn_at=0.9),
            rate_card("Abstentions", rag.abstained),
            Card("Citations", number(rag.citations_mean, 1), "per answered search"),
        ]
    )

    eyebrow("Agent · live process")
    agent = metrics.agent_health(data)
    cards(
        [
            rate_card("Turns completed", agent.completed, warn_at=0.9),
            Card(
                "Model calls",
                number(agent.model_calls_mean, 1),
                f"per turn · max {number(agent.model_calls_max)}",
            ),
            Card("Tool calls", number(agent.tool_calls_mean, 1), "per turn"),
            rate_card("Tool faults", agent.tool_faults, good_high=False, warn_at=0.05),
            Card(
                "Proposals",
                number(agent.proposals),
                f"{number(agent.confirmed_writes)} confirmed writes",
            ),
            rate_card("History trimmed", agent.history_trimmed, good_high=False, warn_at=0.3),
        ]
    )
    left, right = st.columns(2)
    with left:
        plot(
            charts.stacked_counts(
                metrics.tool_outcomes(data.tools),
                "tool",
                "outcome",
                "calls",
                "Tool calls · by outcome",
                metrics.FAILED_TOOL_OUTCOMES,
            )
        )
    with right:
        plot(
            charts.bars(
                metrics.stop_reasons(data.runs),
                "reason",
                "turns",
                "Stopped or failed turns · by reason",
            )
        )

    eyebrow("Prompt versions that answered in this window")
    versions = metrics.prompts_in_traffic(data.runs)
    if versions.empty:
        st.caption("No agent turn in this window.")
    else:
        st.dataframe(
            versions.rename(
                columns={
                    "prompt_agent_system": "system",
                    "prompt_agent_system_hash": "system hash",
                    "prompt_agent_final_passages": "final (passages)",
                    "prompt_agent_final_passages_hash": "hash ",
                    "prompt_agent_final_no_passages": "final (no passages)",
                    "prompt_agent_final_no_passages_hash": "hash  ",
                    "last_seen": "last seen",
                }
            ),
            hide_index=True,
            width="stretch",
        )


# ---------------------------------------------------------------- header: the deployed prompt

SUITES = {"agent": "Agent suite", "rag": "RAG suite"}


def score_card(score: metrics.SuiteScore) -> Card:
    title = f"{SUITES.get(score.suite, score.suite)} · pass rate"
    if score.run is None:
        return Card(
            title,
            "not evaluated",
            f"municipal-assistant-agent-eval run --suite {score.suite}",
            "warn",
        )
    rate = score.run.get("pass_rate")
    value = "—" if rate is None or pd.isna(rate) else f"{rate:.0%}"
    delta = score.delta("pass_rate")
    when = ago(score.run["start"].to_pydatetime()) if pd.notna(score.run.get("start")) else ""
    if delta is None:
        detail = f"no other prompt on this dataset version · {when}"
    else:
        detail = f"{delta * 100:+.1f} pts vs {score.reference.get('prompt_label') if score.reference is not None else '?'} · {when}"
    tone = "bad" if delta is not None and delta < 0 else "accent"
    return Card(title, value, detail, tone)


def deployed_header() -> None:
    """The prompt in production, and the scores of its latest evaluation, per suite."""
    local = prompts.local_selection(SETTINGS)
    try:
        newest = latest_run(fixture_key())
        evaluations = evaluation_runs(fixture_key())
    except SourceUnavailable as error:
        st.error(str(error))
        return
    deployed = metrics.deployed_prompt(newest, local.versions)
    versions = deployed["versions"]
    if deployed["source"] == "live":
        seen = deployed["seen"].to_pydatetime() if deployed["seen"] is not None else None
        origin = f"served live · last turn {ago(seen)}"
    else:
        origin = "selected in .env · no live turn yet"
    items = [
        Card(
            "Prompt in production",
            prompts.short_versions(versions) or "unknown",
            origin,
            "accent",
        )
    ]
    if local.error:
        items.append(Card(".env selection", "invalid", local.error, "bad"))
    elif deployed["source"] == "live" and local.versions and local.versions != versions:
        items.append(
            Card(
                "Not deployed yet",
                prompts.short_versions(local.versions),
                "selected in .env here; restart the API to serve it",
                "warn",
            )
        )
    scores = metrics.prompt_scorecard(evaluations, versions, tuple(SUITES))
    items.extend(score_card(score) for score in scores)
    evaluated = [s.run for s in scores if s.run is not None]
    if evaluated:
        latest = max(evaluated, key=lambda run: run["start"])
        items.append(
            Card(
                "Evaluated with",
                str(latest.get("model") or "unknown model"),
                f"dataset {str(latest.get('dataset_version') or '?')[:18]}",
            )
        )
    cards(items)
    if any(s.run is not None for s in scores):
        with st.expander("Scorecard of the prompt in production · every metric and category"):
            for score in scores:
                if score.run is None:
                    continue
                left, right = st.columns(2)
                name = SUITES.get(score.suite, score.suite)
                with left:
                    plot(
                        charts.metric_comparison(
                            score.run,
                            score.reference,
                            metrics.metric_columns(evaluations, "metric."),
                            f"{name} · metrics",
                        )
                    )
                with right:
                    plot(
                        charts.metric_comparison(
                            score.run,
                            score.reference,
                            metrics.metric_columns(evaluations, "category."),
                            f"{name} · by category",
                        )
                    )
            st.caption(
                "Grey: the latest run of another prompt on the same dataset version (L5 ch5: "
                "same frozen dataset, one change). Informational metrics never fail a case."
            )


# ---------------------------------------------------------------- offline


def run_title(run: pd.Series) -> str:
    start = (
        run["start"].tz_convert(datetime.now().astimezone().tzinfo)
        if pd.notna(run.get("start"))
        else None
    )
    when = f"{start:%d %b %H:%M}" if start is not None else "?"
    return (
        f"{when} · {run.get('experiment') or run.get('suite')} · prompt {run.get('prompt_label')}"
    )


def offline() -> None:
    try:
        evaluations = evaluation_runs(fixture_key())
    except SourceUnavailable as error:
        st.error(str(error))
        return
    if evaluations.empty or "suite" not in evaluations:
        st.info(
            "No evaluation run in Phoenix yet. Run `uv run municipal-assistant-agent-eval run "
            "--suite agent` (docs/evaluation.md)."
        )
        return
    suite = st.radio(
        "Suite",
        [s for s in SUITES if s in set(evaluations["suite"])]
        or list(evaluations["suite"].unique()),
        format_func=lambda key: SUITES.get(key, key),
        horizontal=True,
    )
    runs = evaluations[evaluations["suite"] == suite].reset_index(drop=True)
    trend = runs.assign(start=local_time(runs["start"]))
    plot(charts.pass_rate_trend(trend, f"{SUITES.get(suite, suite)} · pass rate per run"))

    titles = [run_title(row) for _, row in runs.iterrows()]
    left, right = st.columns(2)
    with left:
        chosen = st.selectbox("Run", range(len(runs)), format_func=lambda i: titles[i])
    run = runs.iloc[chosen]
    same_dataset = [
        i
        for i in range(len(runs))
        if i != chosen and runs.iloc[i]["dataset_version"] == run["dataset_version"]
    ]
    with right:
        options = [None, *same_dataset]
        default = next(
            (i for i in same_dataset if runs.iloc[i]["prompt_label"] != run["prompt_label"]), None
        )
        compared = st.selectbox(
            "Compare with (same dataset version)",
            options,
            index=options.index(default),
            format_func=lambda i: "nothing" if i is None else titles[i],
        )
    reference = runs.iloc[compared] if compared is not None else None

    def delta(column: str) -> str:
        if reference is None or pd.isna(run.get(column)) or pd.isna(reference.get(column)):
            return ""
        return f"{(run[column] - reference[column]) * 100:+.1f} pts vs compared run"

    cases, passed = run.get("cases"), run.get("cases_passed")
    cards(
        [
            Card(
                "Pass rate",
                "—" if pd.isna(run.get("pass_rate")) else f"{run['pass_rate']:.0%}",
                delta("pass_rate")
                or (f"{number(passed)} of {number(cases)} runs" if pd.notna(cases) else ""),
                "accent",
            ),
            Card("Prompt", str(run.get("prompt_label")), str(run.get("purpose") or "")),
            Card(
                "Model",
                str(run.get("model") or "—"),
                f"dataset {str(run.get('dataset_version') or '?')[:18]}",
            ),
            Card("Model calls", number(run.get("model_calls_mean"), 1), "per chat"),
            Card("Tokens", number(run.get("total_tokens")), "whole run"),
            Card("Latency p50", seconds(run.get("latency_p50_s")), "per chat"),
        ]
    )
    if run.get("notes"):
        st.markdown(f"**Notes** · {html.escape(str(run['notes']))}")
    if run.get("experiment_url"):
        st.markdown(f"[Open the experiment in Phoenix]({run['experiment_url']})")
    left, right = st.columns(2)
    with left:
        plot(
            charts.metric_comparison(
                run, reference, metrics.metric_columns(runs, "metric."), "Metrics"
            )
        )
    with right:
        plot(
            charts.metric_comparison(
                run, reference, metrics.metric_columns(runs, "category."), "By category"
            )
        )
    st.caption(
        "A metric that does not apply to a case is not scored, never 0 (L16 ch2). Read RAG "
        "metrics in pipeline order: evidence recall first, then the citations (docs/evaluation.md)."
    )

    eyebrow("All runs of this suite")
    table = runs[
        [
            "start",
            "experiment",
            "purpose",
            "prompt_label",
            "model",
            "dataset_version",
            "pass_rate",
            "cases",
            "notes",
            "experiment_url",
        ]
    ].assign(start=local_time(runs["start"]), pass_rate=runs["pass_rate"] * 100)
    st.dataframe(
        table,
        hide_index=True,
        width="stretch",
        column_config={
            "start": st.column_config.DatetimeColumn("when", format="D MMM HH:mm"),
            "prompt_label": "prompt",
            "dataset_version": "dataset version",
            "pass_rate": st.column_config.ProgressColumn(
                "pass rate", min_value=0, max_value=100, format="%.0f%%"
            ),
            "experiment_url": st.column_config.LinkColumn("Phoenix", display_text="open"),
        },
    )


# ---------------------------------------------------------------- prompts


def prompt_files() -> None:
    local = prompts.local_selection(SETTINGS)
    try:
        newest = latest_run(fixture_key())
    except SourceUnavailable:
        newest = pd.DataFrame()
    live = metrics.deployed_prompt(newest, {})["versions"] if not newest.empty else {}
    changelog = prompts.read_changelog()
    if local.error:
        st.error(f".env selects a prompt that does not exist: {local.error}")
    st.caption(
        "Files in app/src/municipal_assistant/prompts/, selected by PROMPT_AGENT_* in .env "
        "(empty: the latest). A used file never changes; a new text is a new version (D-038)."
    )
    for name, title in (
        ("agent_system", "System prompt"),
        ("agent_final_passages", "Final instruction · with passages"),
        ("agent_final_no_passages", "Final instruction · without passages"),
    ):
        eyebrow(title)
        selected = local.versions.get(name)
        served = live.get(name)
        on_disk = prompts.versions_on_disk(name)
        cards(
            [
                Card(
                    "Served live",
                    served[0] if served else "—",
                    f"hash {served[1]}" if served else "no live turn yet",
                ),
                Card(
                    "Selected in .env",
                    selected[0] if selected else "—",
                    f"hash {selected[1]}" if selected else "",
                    "warn" if served and selected and served != selected else "",
                ),
                Card("On disk", ", ".join(on_disk) or "none", f"{len(on_disk)} versions"),
            ]
        )
        label = (served or selected or ("", ""))[0]
        entry = prompts.changelog_entry(changelog, name, label) if label else None
        with st.expander(f"{name} {label} · changelog and text"):
            st.markdown(entry or "_No changelog entry for this version._")
            text = prompts.prompt_text(name, label) if label else None
            if text:
                st.code(text, language=None, wrap_lines=True)


# ---------------------------------------------------------------- page


def sidebar() -> tuple[str, bool]:
    with st.sidebar:
        st.markdown("### Monitor")
        window = st.selectbox("Window", list(WINDOWS), index=1)
        auto = st.toggle("Live refresh", value=True, help=f"Every {SETTINGS.dashboard_refresh_s} s")
        st.divider()
        st.caption("Source")
        if FIXTURE:
            st.markdown(f"Fixture `{html.escape(Path(FIXTURE).name)}`")
        else:
            st.markdown(
                f"[Phoenix]({SETTINGS.phoenix_base_url}) · `{SETTINGS.phoenix_project_name}`"
            )
        price = prices()
        st.caption("Prices per million tokens")
        if price.known:
            st.markdown(
                f"in {price.input_per_mtok} · out {price.output_per_mtok} {html.escape(price.currency)}"
            )
        else:
            st.markdown("not set: cost panels show tokens only")
    return window, auto


def main() -> None:
    st.set_page_config(page_title="Municipal assistant · Monitor", page_icon="◐", layout="wide")
    st.markdown(theme.CSS, unsafe_allow_html=True)
    window, auto = sidebar()
    st.markdown("## Municipal assistant · Monitor")
    if FIXTURE:
        st.markdown(
            '<div class="md-banner">Demo data: these spans come from a fixture file, '
            "not from Phoenix. They are not a measurement.</div>",
            unsafe_allow_html=True,
        )
    every = SETTINGS.dashboard_refresh_s if auto else None
    st.fragment(run_every=every)(deployed_header)()
    live_tab, offline_tab, prompts_tab = st.tabs(["Live", "Offline evaluation", "Prompts"])
    with live_tab:
        st.fragment(run_every=every)(live)(window)
    with offline_tab:
        offline()
    with prompts_tab:
        prompt_files()


main()
