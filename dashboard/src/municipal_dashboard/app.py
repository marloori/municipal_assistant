"""The monitoring dashboard (D-039). Start it with `uv run municipal-assistant-dashboard`.

Live: the traffic of the window, refreshed every DASHBOARD_REFRESH_S seconds without
reloading the page. Read-only: it never writes to Phoenix, the app or the database.
"""

import html
import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st
from municipal_assistant.config import Settings, get_settings

from municipal_dashboard import charts, metrics, theme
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


def number(value: float | int | None, digits: int = 0) -> str:
    if value is None:
        return "—"
    return f"{value:,.{digits}f}".replace(",", " ")  # thin space: 12 345


def percent(rate: Rate) -> tuple[str, str]:
    """`93%` and its explicit fraction `56 of 60` (L20 ch6), or a dash without data."""
    if rate.value is None:
        return "—", "no data in this window"
    return f"{rate.value:.0%}", f"{rate.hits} of {rate.n}"


def money(value: float | None, currency: str) -> str:
    if value is None:
        return "—"
    symbol = {"USD": "$", "EUR": "€", "GBP": "£"}.get(currency.upper())
    amount = f"{value:,.4f}" if value >= 0.01 else f"{value:.6f}"
    return f"{symbol}{amount}" if symbol else f"{amount} {currency}"


def local_time(times: pd.Series) -> pd.Series:
    """UTC times (as Phoenix stores them) in this machine's time zone, for the axes."""
    zone = datetime.now().astimezone().tzinfo
    return times.dt.tz_convert(zone) if zone is not None else times


def seconds(value: float | None) -> str:
    return "—" if value is None else f"{value:.1f}s"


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
    (live_tab,) = st.tabs(["Live"])
    with live_tab:
        st.fragment(run_every=SETTINGS.dashboard_refresh_s if auto else None)(live)(window)


main()
