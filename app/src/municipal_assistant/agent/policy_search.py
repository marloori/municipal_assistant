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

Traced as a RETRIEVER span, `retrieval.search` (docs/tracing.md): the query, the
retrieval settings, the timings per stage, and the passages the model was given
(chunk id, score, label, document, page, text). The embedding call is a child span.
"""

import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol

import httpx
import openai
from openinference.semconv.trace import (
    DocumentAttributes,
    OpenInferenceSpanKindValues,
    SpanAttributes,
)
from opentelemetry.trace import Span
from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse

from municipal_assistant.agent.citations import Passage, PassageSet, render_results
from municipal_assistant.agent.estimate import estimate_tokens
from municipal_assistant.ingestion.index import SearchHit
from municipal_assistant.retrieval.search import RetrievalResult
from municipal_assistant.tracing import (
    get_tracer,
    record_error,
    set_attributes,
    set_kind,
    set_payload,
)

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

SearchStatus = Literal["ok", "no_results", "empty_index", "unavailable", "budget"]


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

    def run(self, query: str, passages: PassageSet, max_tokens: int | None = None) -> SearchOutcome:
        """Search, label the hits and render them for the model.

        Args:
            max_tokens: Room left for documents in this turn (D-031). Only the best-ranked
                hits that fit are kept and labelled, so that a passage the model never saw
                can never be cited; the result says how many were left out.
        """
        query = " ".join(query.split())
        if not 1 <= len(query) <= QUERY_MAX:
            raise InvalidQuery(f"query must be 1-{QUERY_MAX} characters.")
        with get_tracer().start_as_current_span("retrieval.search") as span:
            set_kind(span, OpenInferenceSpanKindValues.RETRIEVER)
            set_payload(span, SpanAttributes.INPUT_VALUE, query)
            config = getattr(self._searcher, "config", None)
            set_attributes(
                span,
                {
                    "retrieval.k": self._k,
                    "retrieval.max_tokens": max_tokens,
                    "retrieval.mode": getattr(config, "mode", None),
                    "retrieval.fusion": getattr(config, "fusion", None),
                    "retrieval.candidates": getattr(config, "candidates", None),
                },
            )
            outcome = self._run(query, passages, max_tokens, span)
            span.set_attribute("retrieval.status", outcome.status)
            return outcome

    def _run(
        self, query: str, passages: PassageSet, max_tokens: int | None, span: Span
    ) -> SearchOutcome:
        try:
            if not self._index_exists():
                logger.info("search_policies: the index is empty")
                return SearchOutcome("empty_index", _EMPTY_INDEX)
            result = self._searcher.search(query, self._k)
        except _SERVICE_ERRORS as error:
            logger.warning("search_policies unavailable: %s", type(error).__name__)
            record_error(span, error, "retrieval_unavailable")
            return SearchOutcome("unavailable", _UNAVAILABLE)
        set_attributes(
            span,
            {f"retrieval.{stage}_ms": round(s * 1000) for stage, s in result.seconds.items()}
            | {"retrieval.hits": len(result.hits)},
        )
        hits = list(result.hits)
        if max_tokens is not None:
            kept, used = [], _HEADER_TOKENS + estimate_tokens(query)
            for hit in hits:
                cost = estimate_tokens(str(hit.payload.get("text") or "")) + _PASSAGE_TOKENS
                if used + cost > max_tokens:
                    break
                kept.append(hit)
                used += cost
            left_out, hits = len(hits) - len(kept), kept
            span.set_attribute("retrieval.left_out", left_out)
            if left_out and not hits:
                logger.info("search_policies: no room left in this turn (%d hits)", left_out)
                return SearchOutcome("budget", _NO_ROOM)
        else:
            left_out = 0
        found = passages.add((hit.chunk_id, hit.payload) for hit in hits)
        _record_documents(span, hits, found)
        logger.info(
            "search_policies: %d passages, %d left out (%s)", len(found), left_out, _timings(result)
        )
        if not found:
            return SearchOutcome("no_results", render_results(query, []))
        text = render_results(query, found)
        if left_out:
            text += (
                f"\n{left_out} more passages were found but left out: the room for documents "
                "in this turn is used up."
            )
        return SearchOutcome("ok", text, found)


_HEADER_TOKENS = 60  # the result's header lines
_PASSAGE_TOKENS = 40  # the wrapper of one passage: id, document title, page, section
_NO_ROOM = (
    "search_policies: there is no room left for more documents in this turn. Answer with the "
    "passages you already have, or say what you cannot verify."
)
_EMPTY_INDEX = (
    "search_policies: no policy document has been indexed yet, so nothing can be found. "
    "Say that you cannot verify the answer. Do not answer from memory."
)
_UNAVAILABLE = (
    "search_policies: the document search is unavailable right now. "
    "Say that you cannot verify the answer. Do not answer from memory."
)


def _record_documents(span: Span, hits: Sequence[SearchHit], found: Sequence[Passage]) -> None:
    """The passages given to the model, best first, as OpenInference retrieval documents."""
    if not span.is_recording():
        return
    scores = {hit.chunk_id: hit.score for hit in hits}
    prefix = SpanAttributes.RETRIEVAL_DOCUMENTS
    for i, passage in enumerate(found):
        metadata = {
            "label": passage.label,
            "document_id": passage.document_id,
            "title": passage.title,
            "page": passage.page,
            "section": passage.section,
        }
        set_attributes(
            span,
            {
                f"{prefix}.{i}.{DocumentAttributes.DOCUMENT_ID}": passage.chunk_id,
                f"{prefix}.{i}.{DocumentAttributes.DOCUMENT_SCORE}": scores.get(passage.chunk_id),
                f"{prefix}.{i}.{DocumentAttributes.DOCUMENT_CONTENT}": passage.text,
                f"{prefix}.{i}.{DocumentAttributes.DOCUMENT_METADATA}": json.dumps(metadata),
            },
        )
    span.set_attribute("retrieval.passages", len(found))


def _timings(result: RetrievalResult) -> str:
    return ", ".join(
        f"{stage} {seconds * 1000:.0f} ms" for stage, seconds in result.seconds.items()
    )
