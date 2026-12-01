"""Plotly figures for the dashboard: pure functions of the tables in `metrics.py`."""

from collections.abc import Sequence

import pandas as pd
import plotly.graph_objects as go

from municipal_dashboard import theme

HEIGHT = 280


def _figure(title: str, height: int = HEIGHT) -> go.Figure:
    figure = go.Figure()
    figure.update_layout(template=theme.TEMPLATE, title=title, height=height, hovermode="x unified")
    return figure


def empty(title: str, message: str, height: int = HEIGHT) -> go.Figure:
    """A titled frame with a message, so an empty window still reads as a panel."""
    figure = _figure(title, height)
    figure.add_annotation(
        text=message,
        showarrow=False,
        font={"color": theme.MUTED, "size": 13},
        x=0.5,
        y=0.5,
        xref="paper",
        yref="paper",
    )
    figure.update_xaxes(visible=False)
    figure.update_yaxes(visible=False)
    return figure


def traffic(series: pd.DataFrame) -> go.Figure:
    figure = _figure("Traffic · chat turns")
    figure.add_bar(
        x=series["bucket"], y=series["turns_ok"], name="completed", marker_color=theme.TEAL
    )
    figure.add_bar(
        x=series["bucket"],
        y=series["turns_failed"],
        name="stopped or failed",
        marker_color=theme.ROSE,
    )
    figure.update_layout(
        barmode="stack", yaxis={"title": "turns", "tickformat": ",d", "rangemode": "tozero"}
    )
    return figure


def tokens(series: pd.DataFrame) -> go.Figure:
    figure = _figure("Token usage · every model call")
    for column, name, colour in (
        ("prompt_tokens", "input", theme.BLUE),
        ("completion_tokens", "output", theme.VIOLET),
    ):
        figure.add_bar(x=series["bucket"], y=series[column], name=name, marker_color=colour)
    figure.update_layout(barmode="stack", yaxis={"title": "tokens", "tickformat": "~s"})
    return figure


def cumulative_cost(series: pd.DataFrame, currency: str) -> go.Figure:
    if series["cumulative_cost"].isna().all():
        return empty("Cumulative cost", "Set DASHBOARD_PRICE_*_PER_MTOK to estimate cost")
    figure = _figure(f"Cumulative cost · {currency} (estimate)")
    figure.add_scatter(
        x=series["bucket"],
        y=series["cumulative_cost"],
        name="cumulative",
        mode="lines",
        line={"color": theme.AMBER, "width": 2.5, "shape": "hv"},
        fill="tozeroy",
        fillcolor="rgba(251, 191, 36, 0.12)",
    )
    figure.update_layout(yaxis_title=currency, yaxis_tickformat=".4~f", showlegend=False)
    return figure


def cost_per_answer(series: pd.DataFrame, currency: str) -> go.Figure:
    if series["cost_per_answer"].isna().all():
        if series["cumulative_cost"].isna().all():
            return empty(
                "Average cost per answer", "Set DASHBOARD_PRICE_*_PER_MTOK to estimate cost"
            )
        return empty("Average cost per answer", "No answers in this window")
    figure = _figure(f"Average cost per answer · {currency} (estimate)")
    figure.add_bar(
        x=series["bucket"],
        y=series["cost_per_answer"],
        name="in the bucket",
        marker_color="rgba(251, 191, 36, 0.45)",
    )
    figure.add_scatter(
        x=series["bucket"],
        y=series["running_cost_per_answer"],
        name="running average",
        mode="lines",
        line={"color": theme.AMBER, "width": 2.5},
        connectgaps=True,
    )
    figure.update_layout(yaxis_title=currency, yaxis_tickformat=".5~f")
    return figure


def latency(series: pd.DataFrame) -> go.Figure:
    if series["latency_p50_s"].isna().all():
        return empty("Turn latency", "No turns in this window")
    figure = _figure("Turn latency · end to end")
    figure.add_scatter(
        x=series["bucket"],
        y=series["latency_p95_s"],
        name="p95",
        mode="lines+markers",
        line={"color": theme.VIOLET, "width": 1.5, "dash": "dot"},
        marker={"size": 4},
        connectgaps=False,
    )
    figure.add_scatter(
        x=series["bucket"],
        y=series["latency_p50_s"],
        name="p50",
        mode="lines+markers",
        line={"color": theme.TEAL, "width": 2.5},
        marker={"size": 5},
        connectgaps=False,
    )
    figure.update_layout(yaxis_title="seconds")
    return figure


def outcomes(counts: pd.DataFrame) -> go.Figure:
    if counts.empty:
        return empty("Outcomes", "No turns in this window")
    counts = counts.sort_values("turns")
    figure = _figure("Outcomes · per turn", height=max(HEIGHT, 40 + 28 * len(counts)))
    figure.add_bar(
        x=counts["turns"],
        y=counts["outcome"],
        orientation="h",
        showlegend=False,
        marker_color=[theme.ROSE if failed else theme.TEAL for failed in counts["failed"]],
        text=counts["turns"],
        textposition="outside",
        textfont={"color": theme.TEXT},
    )
    figure.update_layout(hovermode="closest", xaxis={"title": "turns", "tickformat": ",d"})
    return figure


def stacked_counts(
    frame: pd.DataFrame, x: str, colour: str, value: str, title: str, bad: Sequence[str]
) -> go.Figure:
    """Counts of `x` split by `colour` (e.g. calls per tool by outcome); `bad` values in rose."""
    if frame.empty:
        return empty(title, "Nothing in this window")
    figure = _figure(title)
    palette = iter([theme.TEAL, theme.BLUE, theme.VIOLET, theme.GREEN, theme.SLATE])
    for name, group in frame.groupby(colour):
        figure.add_bar(
            x=group[x],
            y=group[value],
            name=str(name),
            marker_color=theme.ROSE if name in bad else next(palette, theme.SLATE),
        )
    figure.update_layout(barmode="stack", hovermode="closest", yaxis={"tickformat": ",d"})
    return figure


def bars(frame: pd.DataFrame, x: str, y: str, title: str, colour: str = theme.ROSE) -> go.Figure:
    if frame.empty:
        return empty(title, "None in this window")
    figure = _figure(title)
    figure.add_bar(x=frame[x], y=frame[y], marker_color=colour, showlegend=False)
    figure.update_layout(hovermode="closest", yaxis={"tickformat": ",d"})
    return figure


# ---------------------------------------------------------------- offline


def _label(column: str) -> str:
    return column.split(".", 1)[1].replace("_", " ")


def metric_comparison(
    run: pd.Series, reference: pd.Series | None, columns: Sequence[str], title: str
) -> go.Figure:
    """Pass rate per metric (or category) of a run, beside a reference run when given."""
    present = [c for c in columns if pd.notna(run.get(c))]
    if not present:
        return empty(title, "No scores recorded")
    height = max(HEIGHT, 60 + 30 * len(present))
    figure = _figure(title, height=height)
    labels = [_label(c) for c in present]
    if reference is not None:
        figure.add_bar(
            y=labels,
            x=[reference.get(c) for c in present],
            orientation="h",
            name=f"{reference.get('prompt_label')} · {reference.get('purpose') or 'run'}",
            marker_color="rgba(163, 172, 185, 0.45)",
        )
    figure.add_bar(
        y=labels,
        x=[run.get(c) for c in present],
        orientation="h",
        name=f"{run.get('prompt_label')} · {run.get('purpose') or 'run'}",
        marker_color=theme.TEAL,
        text=[f"{run.get(c):.0%}" for c in present],
        textposition="outside",
        textfont={"color": theme.TEXT},
    )
    figure.update_layout(
        barmode="group",
        hovermode="closest",
        xaxis={"range": [0, 1.12], "tickformat": ".0%"},
        yaxis={"autorange": "reversed"},
    )
    return figure


def pass_rate_trend(runs: pd.DataFrame, title: str) -> go.Figure:
    """Overall pass rate of each run over time, one colour per prompt label."""
    if runs.empty or runs["pass_rate"].isna().all():
        return empty(title, "No evaluation runs yet")
    figure = _figure(title)
    ordered = runs.sort_values("start")
    figure.add_scatter(
        x=ordered["start"],
        y=ordered["pass_rate"],
        mode="lines",
        showlegend=False,
        line={"color": theme.SLATE, "width": 1},
    )
    for index, (label, group) in enumerate(ordered.groupby("prompt_label", sort=False)):
        figure.add_scatter(
            x=group["start"],
            y=group["pass_rate"],
            mode="markers",
            name=f"prompt {label}",
            marker={
                "size": 11,
                "color": theme.SEQUENCE[index % len(theme.SEQUENCE)],
                "line": {"width": 1, "color": theme.BACKGROUND},
            },
            customdata=group[["experiment", "purpose", "model"]].fillna("").to_numpy(),
            hovertemplate="%{customdata[0]}<br>%{customdata[1]} · %{customdata[2]}<br>pass rate %{y:.0%}<extra></extra>",
        )
    figure.update_layout(yaxis={"range": [0, 1.05], "tickformat": ".0%"}, hovermode="closest")
    return figure
