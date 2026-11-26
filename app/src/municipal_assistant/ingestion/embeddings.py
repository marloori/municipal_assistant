"""Dense and sparse vectors for chunks and queries.

Dense: an OpenAI-compatible embeddings endpoint (Ollama in development, vLLM on
release day). Qwen3-Embedding works best with an instruction in front of the
query and none in front of documents; the instruction is a setting so Step 3
can measure it.

Sparse: a BM25-style term-frequency vector computed here; Qdrant applies the
IDF part (`Modifier.IDF`), so the hybrid search of Step 3 needs no extra model.
"""

import re
import zlib
from collections import Counter
from typing import Protocol

from openai import OpenAI

DEFAULT_QUERY_INSTRUCTION = (
    "Instruct: Given a question asked at a municipal front desk, "
    "retrieve the policy passages that answer it\nQuery: "
)
_TOKEN = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    "a an and are as at be by for from has have i if in is it its of on or our so that the their "
    "there this to was we were what when which who will with you your".split()
)
BM25_K1 = 1.2
BM25_B = 0.75
BM25_AVERAGE_LENGTH = 120  # tokens; a corpus-wide constant keeps vectors independent per chunk


class DenseEmbedder(Protocol):
    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class OpenAICompatibleEmbedder:
    """Embeddings from any OpenAI-compatible endpoint, sent in batches."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        batch_size: int = 32,
        timeout_s: float = 120.0,
        query_instruction: str = DEFAULT_QUERY_INSTRUCTION,
    ) -> None:
        self._client = OpenAI(base_url=base_url, api_key=api_key, timeout=timeout_s, max_retries=1)
        self.model = model
        self._batch_size = batch_size
        self._query_instruction = query_instruction

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._batch_size):
            batch = texts[start : start + self._batch_size]
            response = self._client.embeddings.create(model=self.model, input=batch)
            vectors.extend(
                item.embedding for item in sorted(response.data, key=lambda item: item.index)
            )
        return vectors

    def check(self, timeout_s: float = 5.0) -> None:
        """Raise unless the configured model embeds a word within `timeout_s` (used by /health).

        Embedding one word proves what readiness means (this model is served),
        and it is fast on any server. Listing the models is not: Ollama took
        5.5 s to list the 104 models installed on the development machine.
        """
        self._client.with_options(timeout=timeout_s).embeddings.create(
            model=self.model, input=["health check"]
        )

    def embed_query(self, text: str) -> list[float]:
        response = self._client.embeddings.create(
            model=self.model, input=[self._query_instruction + text]
        )
        return response.data[0].embedding


def sparse_tokens(text: str) -> list[str]:
    """Lower-case alphanumeric tokens without common English stopwords."""
    return [token for token in _TOKEN.findall(text.lower()) if token not in _STOPWORDS]


def _token_index(token: str) -> int:
    # Stable across processes and machines (unlike hash()); a rare collision only merges two terms.
    return zlib.crc32(token.encode("utf-8")) & 0x7FFFFFFF


def sparse_document_vector(text: str) -> tuple[list[int], list[float]]:
    """BM25 term-frequency weights per token (the IDF factor is applied by Qdrant)."""
    tokens = sparse_tokens(text)
    counts = Counter(tokens)
    length_factor = 1 - BM25_B + BM25_B * len(tokens) / BM25_AVERAGE_LENGTH
    weights: dict[int, float] = {}
    for token, count in counts.items():
        index = _token_index(token)
        weights[index] = weights.get(index, 0.0) + count * (BM25_K1 + 1) / (
            count + BM25_K1 * length_factor
        )
    indices = sorted(weights)
    return indices, [weights[index] for index in indices]


def sparse_query_vector(text: str) -> tuple[list[int], list[float]]:
    """One unit weight per distinct query token."""
    indices = sorted({_token_index(token) for token in sparse_tokens(text)})
    return indices, [1.0] * len(indices)
