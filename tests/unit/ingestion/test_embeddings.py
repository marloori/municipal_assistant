"""Sparse BM25 vectors and the batching of the dense embedder."""

from types import SimpleNamespace

import pytest
from municipal_assistant.ingestion.embeddings import (
    OpenAICompatibleEmbedder,
    sparse_document_vector,
    sparse_query_vector,
    sparse_tokens,
)


def test_sparse_tokens_drop_stopwords():
    assert sparse_tokens("The Directorate is responsible for the water supply.") == [
        "directorate",
        "responsible",
        "water",
        "supply",
    ]


def test_sparse_document_vector_is_stable_sorted_and_weights_repetition():
    indices, values = sparse_document_vector("boiler repair boiler")
    again = sparse_document_vector("boiler repair boiler")
    assert (indices, values) == again
    assert indices == sorted(indices)
    weights = dict(zip(indices, values, strict=True))
    boiler = sparse_query_vector("boiler")[0][0]
    repair = sparse_query_vector("repair")[0][0]
    assert weights[boiler] > weights[repair]


def test_sparse_query_vector_has_unit_weights():
    indices, values = sparse_query_vector("water water supply")
    assert len(indices) == 2
    assert values == [1.0, 1.0]


class FakeEmbeddings:
    """Records batches and answers out of order, as servers may."""

    def __init__(self) -> None:
        self.batches: list[list[str]] = []

    def create(self, model: str, input: list[str]) -> SimpleNamespace:  # noqa: A002 - OpenAI's name
        self.batches.append(input)
        data = [
            SimpleNamespace(index=i, embedding=[float(len(text))]) for i, text in enumerate(input)
        ]
        return SimpleNamespace(data=list(reversed(data)))


def test_dense_embedder_batches_and_keeps_order():
    embedder = OpenAICompatibleEmbedder("http://127.0.0.1:1/v1", "key", "model", batch_size=2)
    fake = FakeEmbeddings()
    embedder._client = SimpleNamespace(embeddings=fake)  # ty: ignore[invalid-assignment]
    vectors = embedder.embed_documents(["a", "bb", "ccc"])
    assert vectors == [[1.0], [2.0], [3.0]]
    assert fake.batches == [["a", "bb"], ["ccc"]]


def test_query_gets_the_instruction_documents_do_not():
    embedder = OpenAICompatibleEmbedder(
        "http://127.0.0.1:1/v1", "key", "model", query_instruction="Q: "
    )
    fake = FakeEmbeddings()
    embedder._client = SimpleNamespace(embeddings=fake)  # ty: ignore[invalid-assignment]
    embedder.embed_query("where?")
    embedder.embed_documents(["passage"])
    assert fake.batches == [["Q: where?"], ["passage"]]


class FakeClient:
    """with_options(timeout=...) returns a client whose embeddings are recorded."""

    def __init__(self, fail: bool = False) -> None:
        self.timeouts: list[float] = []
        self.embeddings = FakeEmbeddings()
        self.fail = fail

    def with_options(self, timeout: float) -> "FakeClient":
        self.timeouts.append(timeout)
        if self.fail:
            raise ConnectionError("endpoint down")
        return self


def test_health_check_embeds_one_word_with_a_short_timeout():
    embedder = OpenAICompatibleEmbedder("http://127.0.0.1:1/v1", "key", "bge-m3")
    client = FakeClient()
    embedder._client = client  # ty: ignore[invalid-assignment]
    embedder.check()
    assert client.timeouts == [5.0] and client.embeddings.batches == [["health check"]]
    embedder._client = FakeClient(fail=True)  # ty: ignore[invalid-assignment]
    with pytest.raises(ConnectionError):
        embedder.check()
