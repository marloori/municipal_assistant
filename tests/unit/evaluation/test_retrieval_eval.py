"""Retrieval evaluation runner: evaluation loop, eval index copies, report and regression gate."""

import json

import pytest
from municipal_assistant.config import Settings
from municipal_assistant.evaluation.golden import Evidence, GoldenQuery, GoldenSet, Source
from municipal_assistant.evaluation.metrics import QueryOutcome
from municipal_assistant.evaluation.retrieval_eval import (
    EXPERIMENTS,
    Run,
    Variant,
    _changed,
    check_failures,
    chunked_index,
    configured_variant,
    evaluate,
    experiment_variants,
    reference_variant,
    render_report,
    results_json,
    variant_index,
)
from municipal_assistant.ingestion.chunking import chunk_document
from municipal_assistant.ingestion.embeddings import sparse_document_vector
from municipal_assistant.ingestion.extraction import DocumentContent, Element
from municipal_assistant.ingestion.index import ChunkIndex, DocumentRecord, SearchHit
from municipal_assistant.retrieval.search import Mode, RetrievalConfig, RetrievalResult
from qdrant_client import QdrantClient

WATER = Evidence("water", "Water supply", (Source("guide", "g.pdf", "doc-a", 1, ("water",)),))
BINS = Evidence("bins", "Bins", (Source("guide", "g.pdf", "doc-a", 2, ("bins",)),))
GOLDEN = GoldenSet(
    "test",
    1,
    "draft",
    "rule",
    {"water": WATER, "bins": BINS},
    (
        GoldenQuery("Q1", "client", "water?", (WATER, BINS)),
        GoldenQuery("C1", "canary", "water!", (WATER,), max_rank=1),
        GoldenQuery("U1", "unanswerable", "parking?", (), note="none"),
    ),
)
SETTINGS = Settings(_env_file=None)


def hit(text: str, page: int, score: float) -> SearchHit:
    return SearchHit(
        f"id-{text}-{page}",
        score,
        {
            "document_id": "doc-a",
            "title": "Guide",
            "page": page,
            "pages": [page],
            "text": text,
            "tokens": 10,
        },
    )


class FakeSearch:
    """Water first, bins third; records every call."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    def __call__(self, text: str, k: int) -> RetrievalResult:
        self.calls.append((text, k))
        hits = [hit("water", 1, 0.9), hit("other", 1, 0.5), hit("bins", 2, 0.4)][:k]
        return RetrievalResult(hits, {"embed": 0.01, "search": 0.002})


def run_fake() -> list[QueryOutcome]:
    return evaluate(GOLDEN, FakeSearch(), depth=20)


def test_evaluate_warms_up_once_then_ranks_every_query():
    search = FakeSearch()
    outcomes = evaluate(GOLDEN, search, depth=20)
    assert search.calls[0] == ("water?", 1)  # warm-up, not measured
    assert search.calls[1:] == [("water?", 20), ("water!", 20), ("parking?", 20)]
    assert outcomes[0].ranks == {"water": 1, "bins": 3}
    assert outcomes[0].hits[2].page == 2 and outcomes[2].ranks == {}


def variant(label: str = "dense", mode: Mode = "dense") -> Variant:
    return Variant(label, "model", "Instruct: ", RetrievalConfig(mode=mode))


def meta() -> dict:
    return {
        "generated": "2026-11-26T12:00:00+00:00",
        "collection": "chunks__model",
        "documents": 1,
        "chunks": 3,
        "embedding_base_url": "http://127.0.0.1:11434/v1",
        "titles": {"doc-a": "Guide"},
    }


def test_report_has_every_section_and_well_formed_tables():
    outcomes = run_fake()
    report = render_report(GOLDEN, [Run(variant(), outcomes), Run(variant("b"), outcomes)], meta())
    for heading in ("## Summary", "## Paired comparison", "### Canaries", "### Per query"):
        assert heading in report
    assert "| dense | 75.0 | 100.0 |" in report  # recall@1 and @3: mean of Q1 (1/2, 2/2) and C1
    assert "Q1 `bins` (guide p.2): rank 3" not in report  # rank 3 is inside the top 5
    assert "| b | 0 / 2 / 0 |" in report
    # Every table row has as many cells as its header.
    for block in report.split("\n\n"):
        rows = [line for line in block.splitlines() if line.startswith("|")]
        if rows:
            assert len({row.count("|") for row in rows}) == 1, rows[0]


def test_report_flags_a_failed_canary_and_missed_evidence():
    outcomes = run_fake()
    failing = [
        QueryOutcome(o.query, {"water": 2}, o.hits, o.seconds) if o.query.query_id == "C1" else o
        for o in outcomes
    ]
    report = render_report(GOLDEN, [Run(variant(), failing)], meta())
    assert "| C1 | 1 | 2 | **no** |" in report


def test_check_failures_cover_canaries_and_minimum_recall():
    outcomes = run_fake()
    assert check_failures(outcomes, min_recall=None, k=5) == []
    assert check_failures(outcomes, min_recall=1.0, k=1) == [
        "recall@1 0.750 below the minimum 1.000"
    ]
    failing = [QueryOutcome(o.query, {"water": None}, o.hits, o.seconds) for o in outcomes[1:2]]
    assert check_failures(failing, None, 5)[0].startswith("canary C1 out of rank")


def test_results_are_json_serialisable():
    data = results_json(GOLDEN, [Run(variant(), run_fake())], meta())
    restored = json.loads(json.dumps(data))
    assert restored["runs"][0]["queries"][0]["ranks"] == {"water": 1, "bins": 3}


def test_experiments_start_from_the_configured_retrieval():
    [baseline] = experiment_variants("baseline", SETTINGS)
    assert baseline == configured_variant(SETTINGS)
    assert baseline.retrieval == RetrievalConfig.from_settings(SETTINGS)
    with pytest.raises(ValueError, match="Unknown experiment"):
        experiment_variants("nope", SETTINGS)


class CountingEmbedder:
    def __init__(self) -> None:
        self.documents = 0

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.documents += len(texts)
        return [[1.0, float(len(text))] for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return [1.0, 0.0]


def add_document(index: ChunkIndex, document_id: str, text: str) -> int:
    content = DocumentContent("Guide", 1, {1: [Element("paragraph", 1, text, 0.0)]})
    chunks = chunk_document(document_id, content)
    index.ensure_collection(2)
    index.add_document(
        DocumentRecord(document_id, "Guide", 1, len(chunks), "2026-11-26T10:00:00+00:00", "a", "a"),
        chunks,
        [[1.0, 0.0] for _ in chunks],
        [sparse_document_vector(c.embed_text) for c in chunks],
    )
    return len(chunks)


def test_variant_index_copies_chunks_once_and_rebuilds_when_stale():
    client = QdrantClient(":memory:")
    source = ChunkIndex(client, "chunks__base")
    first = add_document(source, "doc-a", "Water supply.")
    embedder = CountingEmbedder()
    copy = variant_index(client, source, "Other-Model:1B", embedder)
    assert copy.collection == "eval__chunks__other-model-1b"
    assert [c.chunk_id for c in copy.stored_chunks()] == [
        c.chunk_id for c in source.stored_chunks()
    ]
    assert embedder.documents == first

    variant_index(client, source, "Other-Model:1B", embedder)
    assert embedder.documents == first  # up to date: nothing re-embedded

    second = add_document(source, "doc-b", "Bulky uplifts.")
    stale = variant_index(client, source, "Other-Model:1B", embedder)
    assert embedder.documents == first + first + second  # rebuilt in full
    assert len(stale.stored_chunks()) == first + second


def test_variant_index_of_an_empty_source_is_empty():
    client = QdrantClient(":memory:")
    empty = variant_index(client, ChunkIndex(client, "chunks__none"), "m", CountingEmbedder())
    assert empty.stored_chunks() == []


def test_every_experiment_starts_from_the_reference_and_labels_are_unambiguous():
    reference = reference_variant(SETTINGS)
    by_label: dict[str, Variant] = {}
    for name in EXPERIMENTS:
        variants = experiment_variants(name, SETTINGS)
        if name != "baseline":
            assert variants[0] == reference, name
        labels = [v.label for v in variants]
        assert len(labels) == len(set(labels)), name
        for v in variants:
            # Runs are de-duplicated by label: one label must always mean one configuration.
            assert by_label.setdefault(v.label, v) == v, v.label


def test_reference_stays_dense_whatever_is_configured():
    hybrid_settings = Settings(_env_file=None, retrieval_mode="hybrid", retrieval_rrf_k=60)
    assert reference_variant(hybrid_settings).retrieval.mode == "dense"
    assert configured_variant(hybrid_settings).retrieval.mode == "hybrid"


def test_report_compares_with_the_reference_and_details_the_configured_retrieval():
    outcomes = run_fake()
    runs = [
        Run(variant("configured (hybrid)", "hybrid"), outcomes),
        Run(variant("dense (reference)"), outcomes),
        Run(variant("other"), outcomes),
    ]
    report = render_report(GOLDEN, runs, meta())
    assert "Against **dense (reference)**" in report
    assert "| configured (hybrid) | 0 / 2 / 0 |" in report and "| other | 0 / 2 / 0 |" in report
    assert "## Detail: configured (hybrid)" in report


def test_changed_routes_variant_fields_and_retrieval_fields():
    base = variant()
    reranked = _changed(base, "r", reranker_model="m", rerank_candidates=20, candidates=40)
    assert (reranked.reranker_model, reranked.retrieval.rerank_candidates) == ("m", 20)
    assert reranked.retrieval.candidates == 40 and reranked.embedding_model == base.embedding_model
    assert _changed(base, "c", chunk_max_tokens=200).chunk_max_tokens == 200


def test_chunked_index_rebuilds_only_when_the_chunking_changes():
    client = QdrantClient(":memory:")
    text = " ".join(f"word{n}" for n in range(400))  # about 600 tokens: split by the cap
    content = DocumentContent("Guide", 1, {1: [Element("paragraph", 1, text, 0.0)]})
    contents = [("doc-a", "ab" * 32, content)]
    embedder = CountingEmbedder()
    small = chunked_index(client, contents, "m", embedder, max_tokens=100, overlap_share=0.1)
    assert small.collection == "eval__chunks__m__c100"
    count = embedder.documents
    assert count == len(small.stored_chunks()) > 1
    chunked_index(client, contents, "m", embedder, max_tokens=100, overlap_share=0.1)
    assert embedder.documents == count  # same chunks: reused
    large = chunked_index(client, contents, "m", embedder, max_tokens=1000, overlap_share=0.1)
    assert len(large.stored_chunks()) == 1


def test_report_says_when_a_variant_cannot_satisfy_some_labels():
    run = Run(variant("rechunked"), run_fake(), unmatched=("water: guide p.1 ['water']",))
    assert "1 golden sources cannot be satisfied" in render_report(GOLDEN, [run], meta())
