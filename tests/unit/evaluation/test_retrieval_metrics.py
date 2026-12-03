"""Retrieval metrics on evidence items: matching, ranks, aggregates, comparisons."""

import math

import pytest
from municipal_assistant.evaluation.golden import Evidence, GoldenQuery, GoldenSet, Source
from municipal_assistant.evaluation.metrics import (
    Hit,
    QueryOutcome,
    evidence_ranks,
    latency_ms,
    paired_comparison,
    percentile,
    score_spread,
    sign_test,
    source_matches,
    summarise,
    unmatched_sources,
)

EN_DASH = chr(0x2013)


def source(page: int = 1, terms: tuple[str, ...] = ("water supply",), doc: str = "doc-a") -> Source:
    return Source("alias", "file.pdf", doc, page, terms)


def payload(text: str, page: int = 1, pages: list[int] | None = None, doc: str = "doc-a") -> dict:
    return {"document_id": doc, "page": page, "pages": pages or [page], "text": text}


def query(*evidence: Evidence, query_id: str = "Q1", max_rank: int | None = None) -> GoldenQuery:
    return GoldenQuery(query_id, "client", "text", tuple(evidence), max_rank=max_rank)


def outcome(ranks: dict[str, int | None], **kwargs) -> QueryOutcome:
    items = tuple(Evidence(e, "", (source(),)) for e in ranks)
    hits = tuple(
        Hit(n, f"c{n}", "doc-a", "T", 1, (1,), score, 100)
        for n, score in enumerate(kwargs.pop("scores", [0.9, 0.5]), 1)
    )
    return QueryOutcome(query(*items, **kwargs), ranks, hits, {"embed": 0.02, "search": 0.01})


def test_source_matches_document_page_and_every_normalised_term():
    assert source_matches(source(), payload("The DOMESTIC  Water\nSupply is ours."))
    assert not source_matches(source(), payload("water supply", doc="doc-b"))
    assert not source_matches(source(page=2), payload("water supply", page=1))
    # A table chunk spanning pages 1-3 covers a source on page 3.
    assert source_matches(source(page=3), payload("water supply", page=1, pages=[1, 2, 3]))
    assert source_matches(source(terms=("a - b",)), payload(f"A {EN_DASH} B"))
    assert not source_matches(source(terms=("water", "gas")), payload("water only"))


def test_evidence_ranks_take_the_first_chunk_matching_any_source():
    either = Evidence("e1", "", (source(terms=("alpha",)), source(terms=("beta",), doc="doc-b")))
    missing = Evidence("e2", "", (source(terms=("gamma",)),))
    hits = [payload("nothing"), payload("beta", doc="doc-b"), payload("alpha")]
    assert evidence_ranks(query(either, missing), hits) == {"e1": 2, "e2": None}


def test_query_outcome_metrics():
    result = outcome({"a": 1, "b": 4, "c": None})
    assert result.recall_at(1) == pytest.approx(1 / 3)
    assert result.recall_at(5) == pytest.approx(2 / 3)
    assert (result.complete_at(5), result.hit_at(1), result.hit_at(5)) == (0.0, 1.0, 1.0)
    assert result.reciprocal_rank() == 1.0
    assert outcome({"a": 4}).reciprocal_rank() == 0.25
    assert outcome({"a": None}).reciprocal_rank() == 0.0
    assert result.tokens_at(1) == 100 and result.tokens_at(5) == 200
    assert result.top_score() == 0.9


def test_canary_passes_only_when_every_item_is_within_its_rank():
    assert outcome({"a": 1, "b": 3}, max_rank=3).canary_passed()
    assert not outcome({"a": 1, "b": 4}, max_rank=3).canary_passed()
    assert not outcome({"a": None}, max_rank=3).canary_passed()
    assert outcome({"a": None}).canary_passed()  # not a canary


def test_summarise_averages_answerable_queries_only():
    unanswerable = QueryOutcome(query(), {}, (), {})
    summary = summarise([outcome({"a": 1}), outcome({"a": None}), unanswerable], ks=(1,))
    assert summary["queries"] == 2
    assert summary["recall@1"] == 0.5 and summary["mrr"] == 0.5
    assert summarise([unanswerable]) == {"queries": 0.0}


def test_percentile_interpolates_and_handles_edges():
    assert percentile([1.0, 2.0, 3.0, 4.0], 0.5) == 2.5
    assert percentile([5.0], 0.95) == 5.0
    assert math.isnan(percentile([], 0.5))


def test_latency_sums_stages_unless_one_is_named():
    outcomes = [outcome({"a": 1}), outcome({"a": 1})]
    assert latency_ms(outcomes, "embed")["p50"] == pytest.approx(20.0)
    assert latency_ms(outcomes)["p95"] == pytest.approx(30.0)


def test_paired_comparison_counts_wins_ties_and_losses():
    baseline = [
        outcome({"a": 1}, query_id="Q1"),
        outcome({"a": 9}, query_id="Q2"),
        outcome({"a": 2}, query_id="Q3"),
    ]
    other = [
        outcome({"a": 1}, query_id="Q1"),
        outcome({"a": 2}, query_id="Q2"),
        outcome({"a": None}, query_id="Q3"),
    ]
    assert paired_comparison(baseline, other, k=5) == (1, 1, 1)


def test_score_spread_separates_answerable_from_unanswerable():
    unanswerable = QueryOutcome(
        GoldenQuery("U1", "unanswerable", "?", ()), {}, (Hit(1, "c", "d", "T", 1, (1,), 0.3, 9),)
    )
    spread = score_spread([outcome({"a": 1}, scores=[0.8]), unanswerable])
    assert spread["answerable"]["max"] == 0.8 and spread["unanswerable"]["min"] == 0.3


def test_unmatched_sources_name_the_labels_no_chunk_satisfies():
    found = Evidence("found", "", (source(terms=("water",)),))
    lost = Evidence("lost", "", (source(terms=("parking",)),))
    golden = GoldenSet("g", 1, "", "", {"found": found, "lost": lost}, (query(found, lost),))
    assert unmatched_sources(golden, [payload("water supply")]) == ["lost: alias p.1 ['parking']"]


def test_sign_test_is_exact_and_two_sided():
    assert sign_test(0, 0) == 1.0
    assert sign_test(3, 3) == 1.0
    assert sign_test(5, 0) == pytest.approx(2 / 32)
    assert sign_test(0, 6) == pytest.approx(2 / 64)
    assert sign_test(6, 1) == pytest.approx(2 * 8 / 128)
