"""The search_policies tool (D-027): results, empty index, outages, and the smoke check's two turns."""

import json

import httpx
import httpx2
import openai
import pymupdf
import pytest
from municipal_assistant.agent.citations import PassageSet, finalize, parse_answer
from municipal_assistant.agent.policy_search import InvalidQuery, PolicySearch
from municipal_assistant.ingestion.index import ChunkIndex, SearchHit
from municipal_assistant.ingestion.ocr import OcrLine
from municipal_assistant.ingestion.pipeline import ingest_pdf
from municipal_assistant.retrieval.search import RetrievalConfig, RetrievalResult, Retriever
from qdrant_client import QdrantClient

RESPONSIBILITY = (
    "The Directorate is responsible for the domestic water supply in a directorate home."
)


class FakeSearcher:
    def __init__(self, hits: list[SearchHit] | None = None, error: Exception | None = None) -> None:
        self.hits = hits or []
        self.error = error
        self.queries: list[str] = []

    def search(self, query: str, k: int | None = None) -> RetrievalResult:
        self.queries.append(query)
        if self.error:
            raise self.error
        return RetrievalResult(self.hits[: k or 10], {"embed": 0.01, "search": 0.002})


def hit(chunk_id: str, page: int = 1) -> SearchHit:
    payload = {"document_id": "doc-1", "title": "Repairs", "page": page, "text": RESPONSIBILITY}
    return SearchHit(chunk_id=chunk_id, score=1.0, payload=payload)


def tool(searcher: FakeSearcher, exists: bool = True) -> PolicySearch:
    return PolicySearch(searcher, lambda: exists)


def test_results_are_labelled_and_returned_as_data():
    found = PassageSet()
    outcome = tool(FakeSearcher([hit("c1"), hit("c2", page=2)])).run("water supply", found)
    assert outcome.status == "ok"
    assert [p.label for p in outcome.passages] == ["S1", "S2"]
    assert '<result id="S2" document="Repairs" page="2">' in outcome.text
    assert len(found) == 2


def test_two_searches_in_one_turn_share_the_labels():
    found = PassageSet()
    search = tool(FakeSearcher([hit("c1")]))
    search.run("first query", found)
    second = PolicySearch(FakeSearcher([hit("c1"), hit("c9")]), lambda: True).run("second", found)
    assert [p.label for p in second.passages] == ["S1", "S2"]


def test_an_empty_index_is_not_an_error_and_is_not_searched():
    searcher = FakeSearcher([hit("c1")])
    outcome = tool(searcher, exists=False).run("water supply", PassageSet())
    assert outcome.status == "empty_index"
    assert "cannot verify" in outcome.text and "Do not answer from memory" in outcome.text
    assert searcher.queries == []


def test_no_results_is_reported_as_such():
    outcome = tool(FakeSearcher([])).run("residence tax", PassageSet())
    assert (outcome.status, outcome.passages) == ("no_results", [])


@pytest.mark.parametrize(
    "error",
    [
        httpx.ConnectError("qdrant down"),
        # openai 3 is built on httpx2 (see the httpx/httpx2 note in docs/status.md).
        openai.APIConnectionError(request=httpx2.Request("POST", "http://127.0.0.1:11434/v1")),
        ConnectionError("embedding endpoint down"),
    ],
)
def test_an_outage_of_the_index_or_the_embeddings_is_unavailable(error):
    outcome = tool(FakeSearcher(error=error)).run("water supply", PassageSet())
    assert outcome.status == "unavailable"
    assert "cannot verify" in outcome.text


def test_an_outage_while_checking_the_index_is_unavailable():
    def down() -> bool:
        raise httpx.ConnectError("qdrant down")

    outcome = PolicySearch(FakeSearcher([hit("c1")]), down).run("water supply", PassageSet())
    assert outcome.status == "unavailable"


@pytest.mark.parametrize("query", ["", "   ", "q" * 301])
def test_unusable_queries_are_refused(query):
    with pytest.raises(InvalidQuery):
        tool(FakeSearcher()).run(query, PassageSet())


def test_whitespace_in_a_query_is_normalised():
    searcher = FakeSearcher([hit("c1")])
    tool(searcher).run("  water \n supply  ", PassageSet())
    assert searcher.queries == ["water supply"]


# ---------------------------------------------------------------- the smoke check, without a model


class FakeEmbedder:
    def check(self) -> None:
        pass

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[1.0, 0.0, 0.5] for _ in texts]

    def embed_query(self, text: str) -> list[float]:
        return [1.0, 0.0, 0.5]


class FakeOcr:
    def __init__(self, lines: list[OcrLine]) -> None:
        self.lines = lines

    def recognize(self, pixmap: pymupdf.Pixmap, zoom: float) -> list[OcrLine]:
        return list(self.lines)


def responsibilities_pdf() -> bytes:
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 100), "Repairs responsibilities", fontsize=24, fontname="hebo")
    page.insert_text((72, 160), RESPONSIBILITY, fontsize=11)
    data = document.tobytes()
    document.close()
    return data


def test_the_smoke_check_turns_cannot_verify_then_a_cited_answer():
    """SM-01 at this level: an empty index, then the document uploaded, with a scripted model."""
    index = ChunkIndex(QdrantClient(":memory:"), "chunks__smoke")
    embedder = FakeEmbedder()
    config = RetrievalConfig(
        mode="hybrid",
        k=10,
        candidates=40,
        fusion="rrf",
        rrf_k=60,
        sparse_weight=1.0,
        rerank_candidates=0,
    )
    search = PolicySearch(Retriever(index, embedder, config), index.exists)
    question = "Who is responsible for the domestic water supply in a directorate home?"

    # Turn 1, empty index: even a model that "knows" the answer cannot have it shown.
    found = PassageSet()
    assert search.run(question, found).status == "empty_index"
    memory = json.dumps({"status": "answered", "reply": "The Directorate.", "cited_ids": []})
    first = finalize(parse_answer(memory), found, used_case_data=False)
    assert first.status == "cannot_verify" and first.citations == []

    # The document is uploaded through the real pipeline.
    lines = [
        OcrLine("Repairs responsibilities", 0.99, (72, 88, 300, 104)),
        OcrLine(RESPONSIBILITY, 0.99, (72, 148, 520, 164)),
    ]
    result = ingest_pdf(
        responsibilities_pdf(),
        "responsibilities.pdf",
        ocr=FakeOcr(lines),
        embedder=embedder,
        index=index,
    )
    assert result.status == "ready"

    # Turn 2, fresh chat: the passage comes back with its document and page 1.
    found = PassageSet()
    outcome = search.run(question, found)
    assert outcome.status == "ok"
    label = outcome.passages[0].label
    cited = json.dumps({"status": "answered", "reply": "The Directorate.", "cited_ids": [label]})
    second = finalize(parse_answer(cited), found, used_case_data=False)
    assert second.status == "answered"
    assert second.contract_citations() == [{"document_id": result.document_id, "page": 1}]
