"""Retrieval metrics on evidence items (pure functions, no I/O).

For one query, the rank of an evidence item is the 1-based position of the
first retrieved chunk that matches one of its sources. From those ranks:

- recall@k: share of the query's evidence items ranked within k. This is the
  main metric: most client questions have several parts, and an answer needs
  all of them in the context.
- complete@k: 1 when every item is within k (the answer can be complete).
- hit@k: 1 when at least one item is within k.
- reciprocal rank: 1 / rank of the first relevant chunk (0 when none); its
  mean over queries is the MRR.

Means are taken over answerable queries only (macro average: every query
weighs the same). Unanswerable queries are reported through their top score.
"""

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from statistics import mean, median

from municipal_assistant.evaluation.golden import Evidence, GoldenQuery, GoldenSet, Source
from municipal_assistant.ingestion.evaluate_extraction import normalise

KS = (1, 3, 5, 8, 10)


def source_matches(source: Source, payload: dict) -> bool:
    """True when a chunk payload is the source's document, covers its page and holds its terms."""
    if payload.get("document_id") != source.document_id:
        return False
    pages = payload.get("pages") or [payload.get("page")]
    if source.page not in pages:
        return False
    text = normalise(payload.get("text", ""))
    return all(normalise(term) in text for term in source.terms)


def evidence_matches(evidence: Evidence, payload: dict) -> bool:
    return any(source_matches(source, payload) for source in evidence.sources)


def evidence_ranks(query: GoldenQuery, payloads: Sequence[dict]) -> dict[str, int | None]:
    """Rank (1-based) of the first matching chunk per evidence item; None when not retrieved."""
    return {
        item.evidence_id: next(
            (rank for rank, payload in enumerate(payloads, 1) if evidence_matches(item, payload)),
            None,
        )
        for item in query.evidence
    }


def unmatched_sources(golden: GoldenSet, payloads: Iterable[dict]) -> list[str]:
    """Sources that no chunk of the index satisfies: a wrong label or an extraction regression."""
    chunks = list(payloads)
    missing = []
    for item in golden.evidence.values():
        for source in item.sources:
            if not any(source_matches(source, payload) for payload in chunks):
                missing.append(
                    f"{item.evidence_id}: {source.document} p.{source.page} {list(source.terms)}"
                )
    return missing


@dataclass(frozen=True)
class Hit:
    """A retrieved chunk, as kept in the results file."""

    rank: int
    chunk_id: str
    document_id: str
    title: str
    page: int
    pages: tuple[int, ...]
    score: float
    tokens: int


@dataclass(frozen=True)
class QueryOutcome:
    """What one retrieval returned for one golden query."""

    query: GoldenQuery
    ranks: dict[str, int | None]
    hits: tuple[Hit, ...]
    seconds: dict[str, float] = field(default_factory=dict)

    def _within(self, k: int) -> list[bool]:
        return [rank is not None and rank <= k for rank in self.ranks.values()]

    def recall_at(self, k: int) -> float:
        within = self._within(k)
        return sum(within) / len(within) if within else 0.0

    def complete_at(self, k: int) -> float:
        within = self._within(k)
        return float(bool(within) and all(within))

    def hit_at(self, k: int) -> float:
        return float(any(self._within(k)))

    def reciprocal_rank(self) -> float:
        found = [rank for rank in self.ranks.values() if rank is not None]
        return 1.0 / min(found) if found else 0.0

    def tokens_at(self, k: int) -> int:
        """Context cost: estimated tokens of the top k chunks."""
        return sum(hit.tokens for hit in self.hits[:k])

    def top_score(self) -> float | None:
        return self.hits[0].score if self.hits else None

    def canary_passed(self) -> bool:
        """Every evidence item at or above the canary's max rank (True for non-canaries)."""
        if self.query.max_rank is None:
            return True
        return all(rank is not None and rank <= self.query.max_rank for rank in self.ranks.values())


def summarise(outcomes: Sequence[QueryOutcome], ks: Sequence[int] = KS) -> dict[str, float]:
    """Mean metrics over the answerable outcomes, plus their count ("queries")."""
    answerable = [outcome for outcome in outcomes if outcome.query.answerable]
    summary: dict[str, float] = {"queries": float(len(answerable))}
    if not answerable:
        return summary
    for k in ks:
        summary[f"recall@{k}"] = mean(outcome.recall_at(k) for outcome in answerable)
        summary[f"complete@{k}"] = mean(outcome.complete_at(k) for outcome in answerable)
        summary[f"hit@{k}"] = mean(outcome.hit_at(k) for outcome in answerable)
        summary[f"tokens@{k}"] = mean(outcome.tokens_at(k) for outcome in answerable)
    summary["mrr"] = mean(outcome.reciprocal_rank() for outcome in answerable)
    return summary


def percentile(values: Sequence[float], share: float) -> float:
    """Linear-interpolation percentile (share in [0, 1]); NaN for an empty input."""
    if not values:
        return math.nan
    ordered = sorted(values)
    position = share * (len(ordered) - 1)
    lower = math.floor(position)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def latency_ms(outcomes: Sequence[QueryOutcome], stage: str | None = None) -> dict[str, float]:
    """p50 and p95 in milliseconds of one stage ("embed", "search") or of their sum (None)."""
    values = [
        1000 * (outcome.seconds.get(stage, 0.0) if stage else sum(outcome.seconds.values()))
        for outcome in outcomes
    ]
    return {"p50": percentile(values, 0.5), "p95": percentile(values, 0.95)}


def paired_comparison(
    baseline: Sequence[QueryOutcome], other: Sequence[QueryOutcome], k: int
) -> tuple[int, int, int]:
    """(wins, ties, losses) of `other` against `baseline` on recall@k, query by query."""
    reference = {outcome.query.query_id: outcome.recall_at(k) for outcome in baseline}
    wins = ties = losses = 0
    for outcome in other:
        if not outcome.query.answerable or outcome.query.query_id not in reference:
            continue
        difference = outcome.recall_at(k) - reference[outcome.query.query_id]
        if math.isclose(difference, 0.0, abs_tol=1e-9):
            ties += 1
        elif difference > 0:
            wins += 1
        else:
            losses += 1
    return wins, ties, losses


def sign_test(wins: int, losses: int) -> float:
    """Two-sided exact sign test p-value for paired wins and losses (ties are dropped).

    Under "no difference", each non-tied query is a fair coin. A small p means
    the variant wins (or loses) more often than chance would explain. With
    many variants compared, some small p values appear by chance alone.
    """
    trials = wins + losses
    if trials == 0:
        return 1.0
    tail = sum(math.comb(trials, i) for i in range(min(wins, losses) + 1)) / 2**trials
    return min(1.0, 2 * tail)


def score_spread(outcomes: Sequence[QueryOutcome]) -> dict[str, dict[str, float]]:
    """Top-1 score distribution (min, median, max) for answerable and unanswerable queries."""
    spread = {}
    for label, answerable in (("answerable", True), ("unanswerable", False)):
        scores = [
            score
            for outcome in outcomes
            if outcome.query.answerable is answerable and (score := outcome.top_score()) is not None
        ]
        if scores:
            spread[label] = {"min": min(scores), "median": median(scores), "max": max(scores)}
    return spread
