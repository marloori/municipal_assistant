"""The `search_policies` tool: hybrid retrieval over the indexed policy documents (D-027).

It runs the retrieval chosen in Step 3 (bge-m3 hybrid, k=10, D-016), adds the hits to
the turn's `PassageSet` (labels S1, S2, …) and returns them to the model wrapped as
untrusted data (`render_results`).

Three outcomes besides results, kept distinct for the reply and the logs:
- **empty index:** no document has been indexed yet (the smoke check starts there).
  Nothing is broken; the answer is "cannot verify";
- **no results:** the documents do not cover the question;
- **unavailable:** the index or the embedding service did not answer. The answer is
  still "cannot verify", never an answer from memory, but the log says why.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal, Protocol

import httpx
import openai
from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse

from municipal_assistant.agent.citations import Passage, PassageSet, render_results
from municipal_assistant.retrieval.search import RetrievalResult

logger = logging.getLogger(__name__)

QUERY_MAX = 300

# Failures of the services behind retrieval, as for ingestion (api/app.py).
_SERVICE_ERRORS = (
    openai.OpenAIError,
    httpx.HTTPError,
    ResponseHandlingException,
    UnexpectedResponse,
    ConnectionError,
    TimeoutError,
)

SearchStatus = Literal["ok", "no_results", "empty_index", "unavailable"]


class Searcher(Protocol):
    def search(self, query: str, k: int | None = None) -> RetrievalResult: ...


class InvalidQuery(ValueError):
    """The tool argument is not a usable query."""


@dataclass(frozen=True)
class SearchOutcome:
    status: SearchStatus
    text: str  # the tool result shown to the model
    passages: list[Passage] = field(default_factory=list)


class PolicySearch:
    """Args:
    searcher: The configured `Retriever` (or a fake in tests).
    index_exists: True once a document has been indexed (`ChunkIndex.exists`).
    k: Passages per search (D-016: 10).
    """

    def __init__(self, searcher: Searcher, index_exists: Callable[[], bool], k: int = 10) -> None:
        self._searcher = searcher
        self._index_exists = index_exists
        self._k = k

    def run(self, query: str, passages: PassageSet) -> SearchOutcome:
        query = " ".join(query.split())
        if not 1 <= len(query) <= QUERY_MAX:
            raise InvalidQuery(f"query must be 1-{QUERY_MAX} characters.")
        try:
            if not self._index_exists():
                logger.info("search_policies: the index is empty")
                return SearchOutcome("empty_index", _EMPTY_INDEX)
            result = self._searcher.search(query, self._k)
        except _SERVICE_ERRORS as error:
            logger.warning("search_policies unavailable: %s", type(error).__name__)
            return SearchOutcome("unavailable", _UNAVAILABLE)
        found = passages.add((hit.chunk_id, hit.payload) for hit in result.hits)
        logger.info("search_policies: %d passages (%s)", len(found), _timings(result))
        if not found:
            return SearchOutcome("no_results", render_results(query, []))
        return SearchOutcome("ok", render_results(query, found), found)


_EMPTY_INDEX = (
    "search_policies: no policy document has been indexed yet, so nothing can be found. "
    "Say that you cannot verify the answer. Do not answer from memory."
)
_UNAVAILABLE = (
    "search_policies: the document search is unavailable right now. "
    "Say that you cannot verify the answer. Do not answer from memory."
)


def _timings(result: RetrievalResult) -> str:
    return ", ".join(
        f"{stage} {seconds * 1000:.0f} ms" for stage, seconds in result.seconds.items()
    )
