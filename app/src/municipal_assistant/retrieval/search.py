"""Search over the chunk index: dense, sparse (BM25) or hybrid.

This is the one retrieval path of the application. The chat agent's
`search_policies` tool (Step 6) calls `Retriever.search`, and the retrieval
evaluation (`evaluation/retrieval_eval.py`) measures the same object, so what
is measured is what is released.

Hybrid search fuses the dense and BM25 rankings. Reciprocal rank fusion runs
here rather than inside Qdrant, because Qdrant orders tied fusion scores
arbitrarily: the same question could get a different context from one call to
the next (D-015). Distribution-based score fusion (DBSF) stays in Qdrant.

Timings are returned with the hits, so the caller can log them (audit log,
evaluation) without timing the internals itself.
"""

import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from municipal_assistant.config import Settings
from municipal_assistant.ingestion.chunking import embedding_text
from municipal_assistant.ingestion.embeddings import DenseEmbedder, sparse_query_vector
from municipal_assistant.ingestion.index import ChunkIndex, SearchHit
from municipal_assistant.retrieval.rerank import Reranker

Mode = Literal["dense", "sparse", "hybrid"]
MODES: tuple[Mode, ...] = ("dense", "sparse", "hybrid")
FUSIONS = ("rrf", "dbsf")


@dataclass(frozen=True)
class RetrievalConfig:
    """How to search.

    Attributes:
        mode: "dense" (embeddings), "sparse" (BM25) or "hybrid" (both, fused).
        k: How many chunks are returned by default.
        candidates: Hybrid only: how many chunks each branch contributes to the fusion.
        fusion: Hybrid only: "rrf" (reciprocal rank fusion, here) or "dbsf" (in Qdrant).
        rrf_k: RRF only: the constant k in w / (k + rank), rank counted from 1.
        sparse_weight: RRF only: weight of the BM25 branch (the dense branch weighs 1).
        rerank_candidates: How many retrieved chunks the reranker rescores before
            the top k is cut; 0 disables reranking.
    """

    mode: Mode = "dense"
    k: int = 5
    candidates: int = 20
    fusion: str = "rrf"
    rrf_k: int = 60
    sparse_weight: float = 1.0
    rerank_candidates: int = 0

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise ValueError(f"Unknown retrieval mode {self.mode!r}; expected one of {MODES}")
        if self.fusion not in FUSIONS:
            raise ValueError(f"Unknown fusion {self.fusion!r}; expected one of {FUSIONS}")
        if self.k < 1 or self.candidates < 1:
            raise ValueError("k and candidates must be at least 1")
        if self.rrf_k < 0 or self.sparse_weight < 0 or self.rerank_candidates < 0:
            raise ValueError("rrf_k, sparse_weight and rerank_candidates must be non-negative")

    @classmethod
    def from_settings(cls, settings: Settings) -> "RetrievalConfig":
        return cls(
            mode=settings.retrieval_mode,
            k=settings.retrieval_k,
            candidates=settings.retrieval_candidates,
            fusion=settings.retrieval_fusion,
            rrf_k=settings.retrieval_rrf_k,
            sparse_weight=settings.retrieval_sparse_weight,
            rerank_candidates=settings.retrieval_rerank_candidates,
        )


@dataclass(frozen=True)
class RetrievalResult:
    """Ranked hits (best first) and the seconds spent per stage ("embed", "search")."""

    hits: list[SearchHit]
    seconds: dict[str, float] = field(default_factory=dict)


def rrf_fuse(
    rankings: Sequence[Sequence[SearchHit]], k: int = 60, weights: Sequence[float] | None = None
) -> list[SearchHit]:
    """Reciprocal rank fusion (Cormack, Clarke and Buettcher, 2009) with a deterministic order.

    A chunk scores sum(weight_b / (k + rank_b)) over the rankings b that
    contain it, with ranks counted from 1. Equal scores are common (a chunk
    first in one ranking and third in the other ties with its mirror image),
    so ties are broken by the best rank in the first ranking, then in the
    next ones, then by chunk id: the same input always gives the same order.

    Args:
        rankings: Best-first hit lists; by convention dense first, then BM25.
        k: Damps the weight of top ranks; 60 is the paper's value.
        weights: One per ranking (default: all 1).

    Returns:
        Every chunk of every ranking, best first; `score` is the fusion score.
    """
    weights = list(weights) if weights is not None else [1.0] * len(rankings)
    if len(weights) != len(rankings):
        raise ValueError("one weight per ranking is required")
    scores: dict[str, float] = {}
    ranks: dict[str, list[float]] = {}
    payloads: dict[str, dict] = {}
    for position, (ranking, weight) in enumerate(zip(rankings, weights, strict=True)):
        for rank, hit in enumerate(ranking, 1):
            scores[hit.chunk_id] = scores.get(hit.chunk_id, 0.0) + weight / (k + rank)
            ranks.setdefault(hit.chunk_id, [float("inf")] * len(rankings))[position] = rank
            payloads.setdefault(hit.chunk_id, hit.payload)
    order = sorted(scores, key=lambda chunk_id: (-scores[chunk_id], *ranks[chunk_id], chunk_id))
    return [SearchHit(chunk_id, scores[chunk_id], payloads[chunk_id]) for chunk_id in order]


def rerank_hits(
    reranker: Reranker, query: str, hits: list[SearchHit], candidates: int
) -> list[SearchHit]:
    """The first `candidates` hits reordered by reranker score, then the rest unchanged.

    The reranker reads each chunk with its title and section, as it was
    embedded. Equal scores keep the retrieval order (Python's sort is stable),
    so the result stays deterministic. `score` becomes the reranker score.
    """
    pool, rest = hits[:candidates], hits[candidates:]
    texts = [
        embedding_text(h.payload.get("title", ""), h.payload.get("section", ""), h.payload["text"])
        for h in pool
    ]
    scores = reranker.rerank(query, texts)
    order = sorted(range(len(pool)), key=lambda i: -scores[i])
    return [SearchHit(pool[i].chunk_id, scores[i], pool[i].payload) for i in order] + rest


class Retriever:
    """Runs one configured search against one index with one embedding model.

    With a reranker and `config.rerank_candidates` > 0, the top candidates
    are rescored by the reranker and reordered before the top k is cut.
    """

    def __init__(
        self,
        index: ChunkIndex,
        embedder: DenseEmbedder,
        config: RetrievalConfig,
        reranker: Reranker | None = None,
    ) -> None:
        if config.rerank_candidates and reranker is None:
            raise ValueError("rerank_candidates is set but no reranker was given")
        self._index = index
        self._embedder = embedder
        self._reranker = reranker
        self.config = config

    def search(self, query: str, k: int | None = None) -> RetrievalResult:
        """The `k` (default: `config.k`) most relevant active chunks for `query`."""
        wanted = k or self.config.k
        limit = max(wanted, self.config.rerank_candidates)
        seconds: dict[str, float] = {}
        vector: list[float] = []
        if self.config.mode != "sparse":
            started = time.perf_counter()
            vector = self._embedder.embed_query(query)
            seconds["embed"] = time.perf_counter() - started

        started = time.perf_counter()
        if self.config.mode == "dense":
            hits = self._index.search_dense(vector, limit)
        elif self.config.mode == "sparse":
            hits = self._index.search_sparse(sparse_query_vector(query), limit)
        else:
            hits = self._hybrid(vector, query, limit)
        seconds["search"] = time.perf_counter() - started

        if self._reranker is not None and self.config.rerank_candidates:
            started = time.perf_counter()
            hits = rerank_hits(self._reranker, query, hits, self.config.rerank_candidates)
            seconds["rerank"] = time.perf_counter() - started
        return RetrievalResult(hits[:wanted], seconds)

    def _hybrid(self, vector: list[float], query: str, limit: int) -> list[SearchHit]:
        # Candidates as configured, even when the evaluation asks for more hits than
        # the agent does: what is measured must be what is released.
        sparse = sparse_query_vector(query)
        if self.config.fusion == "dbsf":
            return self._index.search_dbsf(vector, sparse, limit, self.config.candidates)
        dense_hits, sparse_hits = self._index.search_branches(
            vector, sparse, self.config.candidates
        )
        fused = rrf_fuse(
            [dense_hits, sparse_hits],
            k=self.config.rrf_k,
            weights=[1.0, self.config.sparse_weight],
        )
        return fused[:limit]
