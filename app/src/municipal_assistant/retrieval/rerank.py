"""Rerankers: a cross-encoder rescores the retrieved chunks against the query.

A cross-encoder reads the query and one chunk together, so it can judge
relevance better than two separately computed vectors; it is also much slower,
which is why it only rescores the few candidates retrieval returns.

The `Reranker` protocol keeps the model behind one method, so the evaluation
can compare models and the application can switch implementation (in-process
ONNX now, an HTTP endpoint later if adopted) without touching `Retriever`.
"""

from pathlib import Path
from typing import Protocol

DEFAULT_RERANK_CACHE = Path("models/rerank")


class Reranker(Protocol):
    def rerank(self, query: str, texts: list[str]) -> list[float]:
        """One relevance score per text (higher is more relevant), in input order."""
        ...


def _use_system_certificates() -> None:
    """Verify TLS against the operating system's store when `truststore` is installed.

    The first use downloads the model from Hugging Face, whose client checks
    certificates against certifi. On a development machine whose antivirus
    intercepts TLS, certifi lacks the interception root and the download
    fails; the system store has it. In the Linux image nothing intercepts and
    truststore is not installed, so this does nothing there.
    """
    try:
        import truststore
    except ImportError:
        return
    truststore.inject_into_ssl()


class FastEmbedReranker:
    """A cross-encoder run in-process through fastembed (ONNX Runtime, CPU).

    fastembed is an optional dependency (`uv sync --group rerank`) and is
    imported only when a reranker is actually built.
    """

    def __init__(self, model: str, cache_dir: Path = DEFAULT_RERANK_CACHE) -> None:
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        _use_system_certificates()
        self.model = model
        self._encoder = TextCrossEncoder(model_name=model, cache_dir=str(cache_dir))

    def rerank(self, query: str, texts: list[str]) -> list[float]:
        if not texts:
            return []
        return [float(score) for score in self._encoder.rerank(query, texts)]
