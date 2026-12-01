"""The dashboard's measures, as pure functions of the span tables (`source.py`).

Chosen from the course and from what the evaluation already scores:

- **Operations** (L20 ch6): end-to-end latency of a turn, the task success rate with its
  numerator and denominator shown, and the cost per request, every model call of the turn
  included. Cost is an estimate from token counts and configured prices: the spans carry
  no money, and "cost control is not monitoring" (L20 ch6).
- **RAG** (L16 ch2): retrieval and generation apart. Live, without labels, only proxies
  can be measured: how often a search ran and found passages, how often the answer cited
  them, how often the agent abstained ("cannot verify"). The labelled metrics
  (`evidence_recall`, `citation_supported`, …) come from the offline evaluation.
- **Agent** (L18 ch7–8): outcome and process. Live: outcomes and stop reasons, model and
  tool calls per turn, tool faults, confirm-flow writes. Offline: the D-035 scorers.

A measure with nothing to measure is None, never 0 (L16 ch2): "no traffic" is not "0 %".
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import pandas as pd

from municipal_dashboard.source import PROMPT_NAMES, LiveData, utc_timestamp

# chat.outcome / agent.outcome values that end a turn as designed (docs/tracing.md: red is
# a stop, an error, or a failed confirm). A "cannot verify" answer is a correct abstention.
ANSWER_OUTCOMES = ("answered", "partial", "cannot_verify", "proposal")
FAILED_TOOL_OUTCOMES = (
    "not_allowed",
    "invalid_arguments",
    "unavailable",
    "not_configured",
    "failed",
)
EMPTY_SEARCH_OUTCOMES = ("no_results", "empty_index")


@dataclass(frozen=True)
class Prices:
    """Per million tokens. None: unknown, so cost is not estimated."""

    input_per_mtok: float | None
    output_per_mtok: float | None
    currency: str = "USD"

    @property
    def known(self) -> bool:
        return self.input_per_mtok is not None and self.output_per_mtok is not None


@dataclass(frozen=True)
class Rate:
    """A share with its numerator and denominator (L20 ch6). `value` is None when n is 0."""

    hits: int
    n: int

    @property
    def value(self) -> float | None:
        return self.hits / self.n if self.n else None


def _count(series: pd.Series, values: tuple[str, ...]) -> int:
    return int(series.isin(values).sum())


def assign_to_turns(spans: pd.DataFrame, turns: pd.DataFrame) -> pd.Series:
    """The `chat.turn` each span belongs to, by trace and time.

    A web chat is one trace (`chat.conversation`) with one `chat.turn` per message, and the
    turns of a chat never overlap, so a span belongs to the turn of its trace whose time
    window holds its start. Spans outside any turn (e.g. an upload) get None.
    """
    owner = pd.Series([None] * len(spans), index=spans.index, dtype=object)
    if spans.empty or turns.empty:
        return owner
    by_trace = {trace: group for trace, group in turns.groupby("trace_id")}
    for index, span in spans.iterrows():
        candidates = by_trace.get(span["trace_id"])
        if candidates is None:
            continue
        inside = candidates[
            (candidates["start"] <= span["start"]) & (span["start"] <= candidates["end"])
        ]
        if not inside.empty:
            owner[index] = inside.iloc[0]["span_id"]
    return owner


def llm_costs(llm: pd.DataFrame, prices: Prices) -> pd.Series:
    """Estimated cost of each model call; NaN when prices are unknown."""
    if not prices.known or llm.empty:
        return pd.Series(float("nan"), index=llm.index)
    prompt = pd.to_numeric(llm["prompt_tokens"], errors="coerce").fillna(0)
    completion = pd.to_numeric(llm["completion_tokens"], errors="coerce").fillna(0)
    return (prompt * prices.input_per_mtok + completion * prices.output_per_mtok) / 1_000_000  # type: ignore[operator]


def turn_table(data: LiveData, prices: Prices) -> pd.DataFrame:
    """One row per chat turn: outcome, latency, success, and the tokens and cost of every
    model call it made (both phases of the agent)."""
    turns = data.turns.copy()
    if turns.empty:
        return turns.assign(succeeded=pd.Series(dtype=bool), model_calls=0, tokens=0, cost=0.0)
    llm = data.llm.copy()
    llm["turn"] = assign_to_turns(llm, turns)
    llm["cost"] = llm_costs(llm, prices)
    llm["tokens"] = pd.to_numeric(llm["total_tokens"], errors="coerce")
    per_turn = (
        llm.dropna(subset=["turn"])
        .groupby("turn")
        .agg(
            llm_calls=("span_id", "count"),
            prompt_tokens=("prompt_tokens", lambda s: pd.to_numeric(s, errors="coerce").sum()),
            completion_tokens=(
                "completion_tokens",
                lambda s: pd.to_numeric(s, errors="coerce").sum(),
            ),
            tokens=("tokens", "sum"),
            cost=("cost", lambda s: s.sum(min_count=1)),
        )
    )
    turns = turns.join(per_turn, on="span_id")
    turns["succeeded"] = turns["status"] != "ERROR"
    return turns


@dataclass(frozen=True)
class LiveSummary:
    turns: int
    chats: int
    success: Rate
    latency_p50_s: float | None
    latency_p95_s: float | None
    llm_calls: int
    prompt_tokens: int
    completion_tokens: int
    cost: float | None
    cost_per_answer: float | None
    tokens_per_answer: float | None


def summarise_live(table: pd.DataFrame, llm: pd.DataFrame, prices: Prices) -> LiveSummary:
    """The headline numbers of the window."""
    latency = pd.to_numeric(
        table.get("latency_s", pd.Series(dtype=float)), errors="coerce"
    ).dropna()
    prompt = int(
        pd.to_numeric(llm.get("prompt_tokens", pd.Series(dtype=float)), errors="coerce").sum()
    )
    completion = int(
        pd.to_numeric(llm.get("completion_tokens", pd.Series(dtype=float)), errors="coerce").sum()
    )
    costs = llm_costs(llm, prices)
    cost = float(costs.sum()) if prices.known else None
    agent_turns = table[table["path"] == "agent"] if "path" in table else table
    answered = len(agent_turns)
    turn_costs = pd.to_numeric(agent_turns.get("cost", pd.Series(dtype=float)), errors="coerce")
    turn_tokens = pd.to_numeric(agent_turns.get("tokens", pd.Series(dtype=float)), errors="coerce")
    return LiveSummary(
        turns=len(table),
        chats=int(table["trace_id"].nunique()) if not table.empty else 0,
        success=Rate(int(table["succeeded"].sum()) if not table.empty else 0, len(table)),
        latency_p50_s=float(latency.quantile(0.5)) if not latency.empty else None,
        latency_p95_s=float(latency.quantile(0.95)) if not latency.empty else None,
        llm_calls=len(llm),
        prompt_tokens=prompt,
        completion_tokens=completion,
        cost=cost,
        cost_per_answer=float(turn_costs.mean()) if prices.known and answered else None,
        tokens_per_answer=float(turn_tokens.mean())
        if answered and turn_tokens.notna().any()
        else None,
    )


def bucket_size(window: timedelta) -> str:
    """A time bucket giving about 30–60 points across the window."""
    for limit, size in (
        (timedelta(minutes=30), "30s"),
        (timedelta(hours=1), "1min"),
        (timedelta(hours=6), "10min"),
        (timedelta(days=1), "30min"),
        (timedelta(days=3), "2h"),
    ):
        if window <= limit:
            return size
    return "6h"


def time_series(
    table: pd.DataFrame,
    llm: pd.DataFrame,
    prices: Prices,
    since: datetime,
    freq: str,
    now: datetime | None = None,
) -> pd.DataFrame:
    """Per time bucket, from `since` to now: turns ok and failed, tokens in and out, cost,
    cumulative cost, cost per answer, and latency p50 and p95. Empty buckets stay in, so
    the plots show quiet periods as quiet, not as gaps."""
    start = utc_timestamp(since).floor(freq)
    end = utc_timestamp(now or datetime.now().astimezone()).floor(freq)
    index = pd.date_range(start, end, freq=freq)
    series = pd.DataFrame(index=index)
    series.index.name = "bucket"
    if not table.empty:
        t = table.set_index(table["start"].dt.floor(freq))
        series["turns_ok"] = t[t["succeeded"]].groupby(level=0).size()
        series["turns_failed"] = t[~t["succeeded"]].groupby(level=0).size()
        latency = pd.to_numeric(t["latency_s"], errors="coerce")
        series["latency_p50_s"] = latency.groupby(level=0).quantile(0.5)
        series["latency_p95_s"] = latency.groupby(level=0).quantile(0.95)
        agent = t[t["path"] == "agent"] if "path" in t else t
        series["answers"] = agent.groupby(level=0).size()
    if not llm.empty:
        calls = llm.set_index(llm["start"].dt.floor(freq))
        series["prompt_tokens"] = (
            pd.to_numeric(calls["prompt_tokens"], errors="coerce").groupby(level=0).sum()
        )
        series["completion_tokens"] = (
            pd.to_numeric(calls["completion_tokens"], errors="coerce").groupby(level=0).sum()
        )
        if prices.known:
            series["cost"] = llm_costs(llm, prices).set_axis(calls.index).groupby(level=0).sum()
    for column in (
        "turns_ok",
        "turns_failed",
        "answers",
        "prompt_tokens",
        "completion_tokens",
        "cost",
    ):
        if column in series:
            series[column] = series[column].fillna(0)
        else:
            series[column] = 0.0
    series["turns"] = series["turns_ok"] + series["turns_failed"]
    if prices.known:
        series["cumulative_cost"] = series["cost"].cumsum()
        answers = series["answers"].where(series["answers"] > 0)
        series["cost_per_answer"] = series["cost"] / answers
        series["running_cost_per_answer"] = series["cumulative_cost"] / series[
            "answers"
        ].cumsum().where(lambda s: s > 0)
    else:
        for column in ("cumulative_cost", "cost_per_answer", "running_cost_per_answer"):
            series[column] = float("nan")
    for column in ("latency_p50_s", "latency_p95_s"):
        if column not in series:
            series[column] = float("nan")
    return series.reset_index()


def outcome_counts(table: pd.DataFrame) -> pd.DataFrame:
    """Turns per outcome, with whether that outcome is a failure (red in Phoenix)."""
    if table.empty:
        return pd.DataFrame(columns=["outcome", "turns", "failed"])
    grouped = table.groupby(table["outcome"].fillna("unknown")).agg(
        turns=("span_id", "count"), failed=("succeeded", lambda s: not s.all())
    )
    return grouped.reset_index().sort_values("turns", ascending=False, ignore_index=True)


@dataclass(frozen=True)
class RagHealth:
    """Live RAG proxies (no labels): retrieval, then generation, as L16 ch4 reads them."""

    search_turns: Rate  # turns that searched, over agent turns
    retrieval_failures: Rate  # retrieval.search spans that failed, over all searches
    empty_searches: Rate  # search_policies calls with no result, over all of them
    passages_mean: float | None  # passages shown to the model per searching turn
    grounded: Rate  # searching turns answered with at least one citation
    abstained: Rate  # searching turns answered "cannot verify"
    citations_mean: float | None  # citations per answered searching turn


def rag_health(data: LiveData) -> RagHealth:
    runs = data.runs
    if runs.empty:
        searched = runs
    else:
        searched = runs[runs["tools_called"].apply(lambda t: "search_policies" in (t or []))]
    searches = (
        data.tools[data.tools["name"] == "search_policies"] if not data.tools.empty else data.tools
    )
    answered = (
        searched[searched["outcome"].isin(("answered", "partial"))]
        if not searched.empty
        else searched
    )
    citations = pd.to_numeric(answered.get("citations", pd.Series(dtype=float)), errors="coerce")
    passages = pd.to_numeric(searched.get("passages", pd.Series(dtype=float)), errors="coerce")
    retrievals = data.retrievals
    return RagHealth(
        search_turns=Rate(len(searched), len(runs)),
        retrieval_failures=Rate(int((retrievals["status"] == "ERROR").sum()), len(retrievals)),
        empty_searches=Rate(
            _count(searches.get("outcome", pd.Series(dtype=object)), EMPTY_SEARCH_OUTCOMES),
            len(searches),
        ),
        passages_mean=float(passages.mean()) if passages.notna().any() else None,
        grounded=Rate(int((citations > 0).sum()), len(answered)),
        abstained=Rate(
            _count(searched.get("outcome", pd.Series(dtype=object)), ("cannot_verify",)),
            len(searched),
        ),
        citations_mean=float(citations.mean()) if citations.notna().any() else None,
    )


@dataclass(frozen=True)
class AgentHealth:
    """Live agent process measures (L18 ch7–8)."""

    completed: Rate  # agent turns that did not stop or fail
    model_calls_mean: float | None
    model_calls_max: int | None
    tool_calls_mean: float | None
    tool_faults: Rate  # tool calls with a fault outcome, over all tool calls
    proposals: int  # agent turns that ended with a proposal
    confirmed_writes: int  # chat.confirm spans that wrote a record
    history_trimmed: Rate  # turns with a history whose history was cut to fit the budget


def agent_health(data: LiveData) -> AgentHealth:
    runs, tools, confirms = data.runs, data.tools, data.confirms
    outcomes = runs.get("outcome", pd.Series(dtype=object)).fillna("")
    calls = pd.to_numeric(runs.get("model_calls", pd.Series(dtype=float)), errors="coerce")
    tool_counts = runs.get("tools_called", pd.Series(dtype=object)).apply(lambda t: len(t or []))
    kept = pd.to_numeric(runs.get("history_kept", pd.Series(dtype=float)), errors="coerce")
    sent = pd.to_numeric(runs.get("history_messages", pd.Series(dtype=float)), errors="coerce")
    writes = confirms.get("write_kind", pd.Series(dtype=object))
    return AgentHealth(
        completed=Rate(int(outcomes.isin(ANSWER_OUTCOMES).sum()), len(runs)),
        model_calls_mean=float(calls.mean()) if calls.notna().any() else None,
        model_calls_max=int(calls.max()) if calls.notna().any() else None,
        tool_calls_mean=float(tool_counts.mean()) if len(tool_counts) else None,
        tool_faults=Rate(
            _count(tools.get("outcome", pd.Series(dtype=object)), FAILED_TOOL_OUTCOMES), len(tools)
        ),
        proposals=int((outcomes == "proposal").sum()),
        confirmed_writes=int(writes.notna().sum()) if len(writes) else 0,
        # Over the turns that had a history: a first message has nothing to trim.
        history_trimmed=Rate(int((kept < sent).sum()), int((sent > 0).sum())),
    )


def stop_reasons(runs: pd.DataFrame) -> pd.DataFrame:
    """Agent turns that stopped or failed, by reason (`stopped:deadline`, …)."""
    if runs.empty:
        return pd.DataFrame(columns=["reason", "turns"])
    outcomes = runs["outcome"].fillna("unknown")
    stopped = outcomes[~outcomes.isin(ANSWER_OUTCOMES)]
    return stopped.value_counts().rename_axis("reason").reset_index(name="turns")


def tool_outcomes(tools: pd.DataFrame) -> pd.DataFrame:
    """Tool calls by tool and outcome."""
    if tools.empty:
        return pd.DataFrame(columns=["tool", "outcome", "calls"])
    calls = tools.assign(tool=tools["name"], outcome=tools["outcome"].fillna("unknown"))
    return calls.groupby(["tool", "outcome"], as_index=False).agg(calls=("span_id", "count"))


def prompts_in_traffic(runs: pd.DataFrame) -> pd.DataFrame:
    """Which prompt versions answered the window's turns (label and hash per prompt)."""
    columns = [c for name in PROMPT_NAMES for c in (f"prompt_{name}", f"prompt_{name}_hash")]
    if runs.empty or not set(columns) <= set(runs.columns):
        return pd.DataFrame(columns=[*columns, "turns", "last_seen"])
    return (
        runs.fillna({c: "unknown" for c in columns})
        .groupby(columns)
        .agg(turns=("span_id", "count"), last_seen=("start", "max"))
        .reset_index()
        .sort_values("last_seen", ascending=False, ignore_index=True)
    )


# ---------------------------------------------------------------- offline (evaluation runs)


def metric_columns(runs: pd.DataFrame, prefix: str) -> list[str]:
    """The `metric.*` or `category.*` columns that hold at least one value."""
    return [c for c in runs.columns if c.startswith(prefix) and runs[c].notna().any()]


def deployed_prompt(runs: pd.DataFrame, local: Mapping[str, tuple[str, str]]) -> dict[str, Any]:
    """The prompt versions in production: those of the newest live `agent.run`, else the
    ones `.env` selects here (`local`: name -> (label, hash)). `source` says which."""
    if not runs.empty and f"prompt_{PROMPT_NAMES[0]}_hash" in runs:
        latest = runs.dropna(subset=[f"prompt_{PROMPT_NAMES[0]}_hash"])
        if not latest.empty:
            row = latest.iloc[-1]
            return {
                "source": "live",
                "seen": row["start"],
                "versions": {
                    name: (row[f"prompt_{name}"], row[f"prompt_{name}_hash"])
                    for name in PROMPT_NAMES
                },
            }
    return {"source": "local", "seen": None, "versions": dict(local)}


def runs_for_prompt(
    evaluations: pd.DataFrame, versions: Mapping[str, tuple[str, str]]
) -> pd.DataFrame:
    """Evaluation runs made with exactly these prompt files (every label and hash equal).
    No versions known: no run matches (never "every run")."""
    if evaluations.empty or not versions:
        return evaluations.iloc[0:0]
    mask = pd.Series(True, index=evaluations.index)
    for name, (label, content_hash) in versions.items():
        mask &= (
            evaluations.get(f"prompt_{name}", pd.Series(index=evaluations.index, dtype=object))
            == label
        )
        mask &= (
            evaluations.get(f"prompt_{name}_hash", pd.Series(index=evaluations.index, dtype=object))
            == content_hash
        )
    return evaluations[mask]


@dataclass(frozen=True)
class SuiteScore:
    """The deployed prompt's latest run on one suite, against the latest run of another
    prompt on the same dataset version (L5 ch5: same frozen dataset, one change)."""

    suite: str
    run: pd.Series | None
    reference: pd.Series | None

    def delta(self, column: str) -> float | None:
        if self.run is None or self.reference is None:
            return None
        current, before = self.run.get(column), self.reference.get(column)
        if current is None or before is None or pd.isna(current) or pd.isna(before):
            return None
        return float(current) - float(before)


def prompt_scorecard(
    evaluations: pd.DataFrame,
    versions: Mapping[str, tuple[str, str]],
    suites: tuple[str, ...] = ("agent", "rag"),
) -> list[SuiteScore]:
    scores = []
    mine = runs_for_prompt(evaluations, versions)
    for suite in suites:
        own = mine[mine["suite"] == suite] if not mine.empty else mine
        if own.empty:
            scores.append(SuiteScore(suite, None, None))
            continue
        run = own.iloc[0]  # newest first
        others = evaluations[
            (evaluations["suite"] == suite)
            & (evaluations["dataset_version"] == run["dataset_version"])
            & ~evaluations.index.isin(mine.index)
        ]
        scores.append(SuiteScore(suite, run, others.iloc[0] if not others.empty else None))
    return scores
