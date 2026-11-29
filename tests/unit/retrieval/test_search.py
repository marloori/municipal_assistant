"""Retriever: one search path for the agent and the evaluation (in-memory Qdrant, fake embedder)."""

import pytest
from municipal_assistant.config import Settings
from municipal_assistant.ingestion.chunking import chunk_document
from municipal_assistant.ingestion.embeddings import sparse_document_vector
from municipal_assistant.ingestion.extraction import DocumentContent, Element
from municipal_assistant.ingestion.index import ChunkIndex, DocumentRecord, SearchHit
from municipal_assistant.retrieval.search import RetrievalConfig, Retriever, rerank_hits, rrf_fuse
from qdrant_client import QdrantClient

TEXTS = [
    "The Directorate repairs the domestic water supply.",
    "Bulky uplift bookings are allowed every four weeks.",
    "The recycling centre opens at 9am in winter.",
]


class KeywordEmbedder:
    """3-d vectors, one axis per topic, so the expected dense ranking is known."""

    def __init__(self) -> None:
        self.queries: list[str] = []

    @staticmethod
    def _vector(text: str) -> list[float]:
        text = text.lower()
        return [
            1.0 + float("water" in text),
            float("bulky" in text) + 0.01,
            float("recycling" in text) + 0.01,
        ]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        self.queries.append(text)
        return self._vector(text)


@pytest.fixture
def index() -> ChunkIndex:
    index = ChunkIndex(QdrantClient(":memory:"), "chunks__test")
    elements = []
    for n, text in enumerate(TEXTS):
        elements.append(Element("heading", 1, f"Topic {n}", 10.0 + 40 * n, 2))
        elements.append(Element("paragraph", 1, text, 30.0 + 40 * n))
    chunks = chunk_document("doc-1", DocumentContent("Guide", 1, {1: elements}))
    index.ensure_collection(3)
    index.add_document(
        DocumentRecord("doc-1", "Guide", 1, len(chunks), "2026-11-26T10:00:00+00:00", "a", "ab"),
        chunks,
        KeywordEmbedder().embed_documents([c.embed_text for c in chunks]),
        [sparse_document_vector(c.embed_text) for c in chunks],
    )
    return index


@pytest.mark.parametrize("mode", ["dense", "sparse", "hybrid"])
def test_every_mode_finds_the_relevant_chunk_first(index, mode):
    retriever = Retriever(index, KeywordEmbedder(), RetrievalConfig(mode=mode, k=2))
    result = retriever.search("Who handles bulky uplift bookings?")
    assert "Bulky uplift" in result.hits[0].payload["text"]
    assert len(result.hits) <= 2
    assert "search" in result.seconds


def test_sparse_mode_never_calls_the_embedding_model(index):
    embedder = KeywordEmbedder()
    result = Retriever(index, embedder, RetrievalConfig(mode="sparse")).search("recycling")
    assert embedder.queries == [] and "embed" not in result.seconds


def test_dense_mode_times_the_embedding_and_honours_an_explicit_k(index):
    embedder = KeywordEmbedder()
    result = Retriever(index, embedder, RetrievalConfig(mode="dense", k=1)).search("water", k=3)
    assert embedder.queries == ["water"] and len(result.hits) == 3
    assert set(result.seconds) == {"embed", "search"}


def test_invalid_configurations_are_rejected():
    with pytest.raises(ValueError, match="Unknown retrieval mode"):
        RetrievalConfig(mode="keyword")  # ty: ignore[invalid-argument-type]
    with pytest.raises(ValueError, match="Unknown fusion"):
        RetrievalConfig(fusion="max")
    with pytest.raises(ValueError, match="at least 1"):
        RetrievalConfig(k=0)
    with pytest.raises(ValueError, match="non-negative"):
        RetrievalConfig(sparse_weight=-1.0)


def test_configuration_comes_from_settings():
    settings = Settings(
        _env_file=None,
        retrieval_mode="hybrid",
        retrieval_k=8,
        retrieval_candidates=30,
        retrieval_fusion="dbsf",
        retrieval_rrf_k=10,
        retrieval_sparse_weight=0.5,
    )
    assert RetrievalConfig.from_settings(settings) == RetrievalConfig(
        mode="hybrid", k=8, candidates=30, fusion="dbsf", rrf_k=10, sparse_weight=0.5
    )


def hits(*chunk_ids: str) -> list[SearchHit]:
    return [SearchHit(chunk_id, 0.0, {"id": chunk_id}) for chunk_id in chunk_ids]


def test_rrf_scores_follow_the_formula_with_ranks_from_one():
    fused = rrf_fuse([hits("a", "b"), hits("b", "c")], k=60)
    scores = {hit.chunk_id: hit.score for hit in fused}
    assert scores["b"] == pytest.approx(1 / 62 + 1 / 61)
    assert scores["a"] == pytest.approx(1 / 61) and scores["c"] == pytest.approx(1 / 62)
    assert [hit.chunk_id for hit in fused] == ["b", "a", "c"]
    assert fused[0].payload == {"id": "b"}


def test_rrf_breaks_ties_by_the_first_ranking_then_the_next():
    # "x" is first in dense and third in BM25; "z" the mirror image: equal scores.
    dense, bm25 = hits("x", "y", "z"), hits("z", "y", "x")
    fused = rrf_fuse([dense, bm25])
    assert fused[0].score == pytest.approx(fused[1].score)
    assert [h.chunk_id for h in fused] == ["x", "z", "y"]  # of the tied pair, the dense winner
    # Chunks only in BM25 tie on BM25 rank, then on chunk id.
    assert [h.chunk_id for h in rrf_fuse([[], hits("q", "p")])] == ["q", "p"]
    assert [h.chunk_id for h in rrf_fuse([hits("m"), hits("n")])] == ["m", "n"]


def test_rrf_weights_shift_the_balance_between_rankings():
    dense, bm25 = hits("x", "y", "z"), hits("z", "y", "x")
    assert rrf_fuse([dense, bm25], weights=[1.0, 2.0])[0].chunk_id == "z"
    assert rrf_fuse([dense, bm25], weights=[1.0, 0.5])[0].chunk_id == "x"
    with pytest.raises(ValueError, match="one weight per ranking"):
        rrf_fuse([dense, bm25], weights=[1.0])


class SpyIndex:
    """Records the branch request and returns fixed rankings."""

    def __init__(self) -> None:
        self.limit = 0

    def search_branches(self, vector, sparse, limit):
        self.limit = limit
        return hits("a", "b", "c"), hits("c", "d")


def test_hybrid_fuses_the_configured_candidates_even_for_a_deep_search():
    spy = SpyIndex()
    config = RetrievalConfig(mode="hybrid", candidates=10, rrf_k=60)
    result = Retriever(spy, KeywordEmbedder(), config).search("bulky", k=2)  # ty: ignore[invalid-argument-type]
    assert spy.limit == 10
    assert [hit.chunk_id for hit in result.hits] == ["c", "a"]


def test_same_query_same_order(index):
    retriever = Retriever(index, KeywordEmbedder(), RetrievalConfig(mode="hybrid", k=3))
    first = [h.chunk_id for h in retriever.search("bulky uplift recycling water").hits]
    for _ in range(5):
        assert [h.chunk_id for h in retriever.search("bulky uplift recycling water").hits] == first


class LengthReranker:
    """Scores a text by its length: longer is "more relevant"."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    def rerank(self, query: str, texts: list[str]) -> list[float]:
        self.calls.append((query, len(texts)))
        return [float(len(text)) for text in texts]


def text_hits(*texts: str) -> list[SearchHit]:
    return [
        SearchHit(f"c{n}", 1.0, {"title": "T", "section": "", "text": t})
        for n, t in enumerate(texts)
    ]


def test_rerank_reorders_the_pool_keeps_ties_stable_and_leaves_the_rest():
    hits = text_hits("bb", "a", "cc", "dddd")
    reranked = rerank_hits(LengthReranker(), "q", hits, candidates=3)
    # Pool c0..c2 reordered by length ("T\n\nbb" ties "T\n\ncc": retrieval order kept); c3 untouched.
    assert [h.chunk_id for h in reranked] == ["c0", "c2", "c1", "c3"]
    assert reranked[0].score == float(len("T\n\nbb")) and reranked[3].score == 1.0


def test_retriever_reranks_a_larger_pool_and_returns_k(index):
    reranker = LengthReranker()
    config = RetrievalConfig(mode="dense", k=1, rerank_candidates=3)
    result = Retriever(index, KeywordEmbedder(), config, reranker).search("water")
    assert reranker.calls == [("water", 3)]
    assert len(result.hits) == 1 and set(result.seconds) == {"embed", "search", "rerank"}


def test_rerank_candidates_without_a_reranker_are_rejected(index):
    with pytest.raises(ValueError, match="no reranker"):
        Retriever(index, KeywordEmbedder(), RetrievalConfig(rerank_candidates=5))


def test_default_settings_are_the_measured_configuration():
    # D-016: change these only together with a new measurement and decision entry.
    settings = Settings(_env_file=None)
    assert (settings.embedding_model, settings.embedding_query_instruction) == ("bge-m3", "")
    assert RetrievalConfig.from_settings(settings) == RetrievalConfig(
        mode="hybrid", k=10, candidates=40, fusion="rrf", rrf_k=60, sparse_weight=1.0
    )
    assert settings.chunk_max_tokens == 350
