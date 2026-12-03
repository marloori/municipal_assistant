"""Qdrant index of chunks: one collection per embedding model.

Each point carries a dense vector ("dense"), a sparse BM25 vector ("bm25") and
its provenance payload. `status` is "active", "quarantined" or "rejected"; searches
only see active chunks, so the review of withheld passages is a payload update (D-043).
Document-level fields are stored on the point at position 0, which makes the
index the single source of truth for the document list. That point is the first chunk,
or the withheld passage that took its place when the guardrail flagged it (D-051).

Withheld passages (ingestion/quarantine.py) are points of their document too: `method`
"quarantine", positions after the last chunk (pass 1) or the flagged chunk's own (the
guardrail), and a `quarantine` object with what the administrator needs to decide (the
reasons, the text with invisible characters made visible, who uploaded it, who reviewed
it and when).
"""

import logging
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from qdrant_client import QdrantClient, models

from municipal_assistant.ingestion.chunking import Chunk
from municipal_assistant.ingestion.quarantine import METHOD, QUARANTINED, WithheldPassage

logger = logging.getLogger(__name__)

DENSE = "dense"
SPARSE = "bm25"
ACTIVE = "active"
_ACTIVE_ONLY = models.Filter(
    must=[models.FieldCondition(key="status", match=models.MatchValue(value=ACTIVE))]
)


def collection_name(embedding_model: str) -> str:
    """Collection per model: vectors of different models must never be mixed."""
    return "chunks__" + re.sub(r"[^a-z0-9]+", "-", embedding_model.lower()).strip("-")


@dataclass(frozen=True)
class DocumentRecord:
    document_id: str
    title: str
    pages: int
    chunks: int
    ingested_at: str
    uploaded_by: str
    sha256: str


@dataclass(frozen=True)
class SearchHit:
    chunk_id: str
    score: float
    payload: dict


@dataclass(frozen=True)
class StoredChunk:
    """A point as stored, without its vectors (used to re-embed with another model)."""

    chunk_id: str
    payload: dict


class ChunkIndex:
    def __init__(self, client: QdrantClient, collection: str) -> None:
        self._client = client
        self.collection = collection

    def check(self) -> None:
        """Raise if Qdrant cannot be reached (used by /health)."""
        self._client.get_collections()

    def ensure_collection(self, dimension: int) -> None:
        """Create the collection and its payload indexes if missing."""
        if self._client.collection_exists(self.collection):
            return
        self._client.create_collection(
            self.collection,
            vectors_config={
                DENSE: models.VectorParams(size=dimension, distance=models.Distance.COSINE)
            },
            sparse_vectors_config={SPARSE: models.SparseVectorParams(modifier=models.Modifier.IDF)},
        )
        for field, schema in (
            ("document_id", models.PayloadSchemaType.KEYWORD),
            ("status", models.PayloadSchemaType.KEYWORD),
            ("position", models.PayloadSchemaType.INTEGER),
        ):
            self._client.create_payload_index(self.collection, field, field_schema=schema)

    def exists(self) -> bool:
        """True once the collection exists, i.e. once a first document has been indexed."""
        return self._client.collection_exists(self.collection)

    def document_exists(self, document_id: str) -> bool:
        if not self._client.collection_exists(self.collection):
            return False
        result = self._client.count(
            self.collection, count_filter=_document_filter(document_id), exact=True
        )
        return result.count > 0

    def add_document(
        self,
        document: DocumentRecord,
        chunks: list[Chunk],
        dense: list[list[float]],
        sparse: list[tuple[list[int], list[float]]],
        withheld: Sequence[WithheldPassage] = (),
        withheld_dense: Sequence[list[float]] = (),
        withheld_sparse: Sequence[tuple[list[int], list[float]]] = (),
    ) -> None:
        """Upsert all chunks of one document and its withheld passages, in one call.

        One upsert, so a document is never stored without its withheld passages (a later
        upload of the same file would be a duplicate and could not add them). Idempotent:
        chunk and passage ids are deterministic.
        """
        points = []
        for chunk, vector, (indices, values) in zip(chunks, dense, sparse, strict=True):
            payload = {
                "document_id": document.document_id,
                "title": document.title,
                "page": chunk.page,
                "pages": list(chunk.pages),
                "section": chunk.section,
                "kind": chunk.kind,
                "text": chunk.text,
                "method": chunk.method,
                "position": chunk.position,
                "tokens": chunk.tokens,
                "status": ACTIVE,
                "ingested_at": document.ingested_at,
            }
            if chunk.position == 0:
                payload |= _document_fields(document)
            points.append(_point(chunk.chunk_id, payload, vector, (indices, values)))
        for passage, vector, sparse_vector in zip(
            withheld, withheld_dense, withheld_sparse, strict=True
        ):
            points.append(
                _point(
                    passage.passage_id, _withheld_payload(document, passage), vector, sparse_vector
                )
            )
        self._client.upsert(self.collection, points=points, wait=True)

    def withheld(self, statuses: Collection[str] | None = None) -> list[StoredChunk]:
        """Withheld passages with the given statuses (all when None), newest upload first."""
        if not self._client.collection_exists(self.collection):
            return []
        conditions: list[models.Condition] = [_WITHHELD]
        if statuses is not None:
            conditions.append(
                models.FieldCondition(key="status", match=models.MatchAny(any=list(statuses)))
            )
        found, offset = [], None
        while True:
            points, offset = self._client.scroll(
                self.collection,
                scroll_filter=models.Filter(must=conditions),
                limit=256,
                offset=offset,
                with_vectors=False,
            )
            found.extend(StoredChunk(str(point.id), point.payload or {}) for point in points)
            if offset is None:
                break
        # Newest upload first, then in reading order within a document.
        found.sort(key=lambda c: (c.payload.get("document_id", ""), c.payload["position"]))
        found.sort(key=lambda c: c.payload.get("ingested_at", ""), reverse=True)
        return found

    def get_withheld(self, passage_id: str) -> StoredChunk | None:
        """One withheld passage by id; None when unknown or when the id is a normal chunk."""
        if not self._client.collection_exists(self.collection):
            return None
        points = self._client.retrieve(
            self.collection, ids=[passage_id], with_payload=True, with_vectors=False
        )
        if not points or (points[0].payload or {}).get("method") != METHOD:
            return None
        return StoredChunk(str(points[0].id), points[0].payload or {})

    def set_withheld_status(
        self, passage_id: str, status: str, reviewed_by: str, reviewed_at: str
    ) -> StoredChunk:
        """Record an administrator's decision; "active" makes the passage searchable.

        Raises:
            KeyError: no withheld passage has this id.
        """
        current = self.get_withheld(passage_id)
        if current is None:
            raise KeyError(passage_id)
        review = dict(current.payload.get("quarantine") or {})
        review |= {"reviewed_by": reviewed_by, "reviewed_at": reviewed_at}
        self._client.set_payload(
            self.collection,
            payload={"status": status, "quarantine": review},
            points=[passage_id],
            wait=True,
        )
        return StoredChunk(passage_id, current.payload | {"status": status, "quarantine": review})

    def count_withheld(self, document_id: str | None = None, status: str = QUARANTINED) -> int:
        """Withheld passages with this status, for one document or for the whole index."""
        if not self._client.collection_exists(self.collection):
            return 0
        conditions: list[models.Condition] = [
            _WITHHELD,
            models.FieldCondition(key="status", match=models.MatchValue(value=status)),
        ]
        if document_id is not None:
            conditions.append(
                models.FieldCondition(key="document_id", match=models.MatchValue(value=document_id))
            )
        result = self._client.count(
            self.collection, count_filter=models.Filter(must=conditions), exact=True
        )
        return result.count

    def stored_chunks(self) -> list[StoredChunk]:
        """Every point with its payload (any status), in a stable order."""
        if not self._client.collection_exists(self.collection):
            return []
        stored, offset = [], None
        while True:
            points, offset = self._client.scroll(
                self.collection, limit=256, offset=offset, with_vectors=False
            )
            stored.extend(StoredChunk(str(point.id), point.payload or {}) for point in points)
            if offset is None:
                return sorted(
                    stored, key=lambda c: (c.payload.get("document_id", ""), c.payload["position"])
                )

    def put_chunks(
        self,
        chunks: list[StoredChunk],
        dense: list[list[float]],
        sparse: list[tuple[list[int], list[float]]],
    ) -> None:
        """Upsert stored chunks with new vectors (same ids and payloads)."""
        points = [
            _point(chunk.chunk_id, chunk.payload, vector, sparse_vector)
            for chunk, vector, sparse_vector in zip(chunks, dense, sparse, strict=True)
        ]
        for start in range(0, len(points), 256):
            self._client.upsert(self.collection, points=points[start : start + 256], wait=True)

    def delete_document(self, document_id: str) -> None:
        if self._client.collection_exists(self.collection):
            self._client.delete(
                self.collection,
                points_selector=models.FilterSelector(filter=_document_filter(document_id)),
                wait=True,
            )

    def list_documents(self) -> list[DocumentRecord]:
        if not self._client.collection_exists(self.collection):
            return []
        first_chunks = models.Filter(
            must=[models.FieldCondition(key="position", match=models.MatchValue(value=0))]
        )
        records, offset = [], None
        while True:
            points, offset = self._client.scroll(
                self.collection,
                scroll_filter=first_chunks,
                limit=256,
                offset=offset,
                with_vectors=False,
            )
            for point in points:
                record = _document_record(point.payload or {})
                if record is not None:
                    records.append(record)
            if offset is None:
                return sorted(records, key=lambda record: record.title.lower())

    def search_dense(self, vector: list[float], limit: int = 5) -> list[SearchHit]:
        """Active chunks closest to the query vector (cosine similarity)."""
        response = self._client.query_points(
            self.collection,
            query=vector,
            using=DENSE,
            limit=limit,
            query_filter=_ACTIVE_ONLY,
            with_payload=True,
        )
        return _hits(response.points)

    def search_sparse(
        self, sparse: tuple[list[int], list[float]], limit: int = 5
    ) -> list[SearchHit]:
        """Active chunks ranked by BM25 (an empty query, e.g. only stopwords, matches nothing)."""
        indices, values = sparse
        if not indices:
            return []
        response = self._client.query_points(
            self.collection,
            query=models.SparseVector(indices=indices, values=values),
            using=SPARSE,
            limit=limit,
            query_filter=_ACTIVE_ONLY,
            with_payload=True,
        )
        return _hits(response.points)

    def search_branches(
        self, vector: list[float], sparse: tuple[list[int], list[float]], limit: int = 20
    ) -> tuple[list[SearchHit], list[SearchHit]]:
        """The dense and the BM25 rankings of active chunks, in one round trip.

        Fusion is left to the caller (`retrieval/search.py`): Qdrant's built-in
        RRF orders tied scores arbitrarily, so the same query returned a
        different order from one call to the next (measured on Qdrant 1.20).
        """
        indices, values = sparse
        requests = [
            models.QueryRequest(
                query=vector, using=DENSE, limit=limit, filter=_ACTIVE_ONLY, with_payload=True
            )
        ]
        if indices:
            requests.append(
                models.QueryRequest(
                    query=models.SparseVector(indices=indices, values=values),
                    using=SPARSE,
                    limit=limit,
                    filter=_ACTIVE_ONLY,
                    with_payload=True,
                )
            )
        responses = self._client.query_batch_points(self.collection, requests=requests)
        dense_hits = _hits(responses[0].points)
        sparse_hits = _hits(responses[1].points) if len(responses) > 1 else []
        return dense_hits, sparse_hits

    def search_dbsf(
        self,
        vector: list[float],
        sparse: tuple[list[int], list[float]],
        limit: int = 5,
        candidates: int = 20,
    ) -> list[SearchHit]:
        """Dense and BM25 candidates fused inside Qdrant by distribution-based score fusion.

        DBSF normalises each branch's scores (mean and 3 standard deviations)
        and sums them; ties are not structural as with rank fusion. Returned
        scores are fusion scores, not cosine similarities.
        """
        indices, values = sparse
        if not indices:
            return self.search_dense(vector, limit)
        prefetch = [
            models.Prefetch(query=vector, using=DENSE, limit=candidates, filter=_ACTIVE_ONLY),
            models.Prefetch(
                query=models.SparseVector(indices=indices, values=values),
                using=SPARSE,
                limit=candidates,
                filter=_ACTIVE_ONLY,
            ),
        ]
        response = self._client.query_points(
            self.collection,
            prefetch=prefetch,
            query=models.FusionQuery(fusion=models.Fusion.DBSF),
            limit=limit,
            query_filter=_ACTIVE_ONLY,
            with_payload=True,
        )
        return _hits(response.points)


_WITHHELD = models.FieldCondition(key="method", match=models.MatchValue(value=METHOD))


_DOCUMENT_FIELDS = ("document_id", "title", "document_pages", "document_chunks", "ingested_at")


def _document_fields(document: DocumentRecord) -> dict:
    """The document-level fields, stored once per document on its position-0 point."""
    return {
        "document_pages": document.pages,
        "document_chunks": document.chunks,
        "uploaded_by": document.uploaded_by,
        "sha256": document.sha256,
    }


def _document_record(payload: dict) -> DocumentRecord | None:
    """The document described by a position-0 point, or None when its fields are missing.

    A point without them is logged and left out, so one damaged point never takes the
    whole list down: before D-051, a first chunk withheld by the guardrail had none.
    """
    missing = [name for name in _DOCUMENT_FIELDS if name not in payload]
    if missing:
        logger.warning(
            "Document %s left out of the document list: its first point lacks %s",
            payload.get("document_id", "?"),
            ", ".join(missing),
        )
        return None
    return DocumentRecord(
        document_id=payload["document_id"],
        title=payload["title"],
        pages=payload["document_pages"],
        chunks=payload["document_chunks"],
        ingested_at=payload["ingested_at"],
        uploaded_by=payload.get("uploaded_by", ""),
        sha256=payload.get("sha256", ""),
    )


def _withheld_payload(document: DocumentRecord, passage: WithheldPassage) -> dict:
    """A withheld passage's payload: a chunk's fields, plus what its review needs.

    A chunk flagged by the guardrail keeps its section, kind, pages and position; at
    position 0 it also carries the document's fields (D-051).
    """
    payload = {
        "document_id": document.document_id,
        "title": document.title,
        "page": passage.page,
        "pages": list(passage.pages or (passage.page,)),
        "section": passage.section,
        "kind": passage.kind,
        "text": passage.text,
        "method": METHOD,
        "position": passage.position,
        "tokens": passage.tokens,
        "status": QUARANTINED,
        "ingested_at": document.ingested_at,
        "quarantine": {
            "review_text": passage.review_text,
            "checks": list(passage.checks),
            "reasons": list(passage.reasons),
            "severity": passage.severity,
            "source": passage.source,
            "uploaded_by": document.uploaded_by,
            "reviewed_by": None,
            "reviewed_at": None,
        },
    }
    if passage.position == 0:
        payload |= _document_fields(document)
    return payload


def _point(
    chunk_id: str, payload: dict, vector: list[float], sparse: tuple[list[int], list[float]]
) -> models.PointStruct:
    indices, values = sparse
    return models.PointStruct(
        id=chunk_id,
        vector={DENSE: vector, SPARSE: models.SparseVector(indices=indices, values=values)},
        payload=payload,
    )


def _hits(points: list[models.ScoredPoint]) -> list[SearchHit]:
    return [SearchHit(str(point.id), point.score, point.payload or {}) for point in points]


def _document_filter(document_id: str) -> models.Filter:
    return models.Filter(
        must=[models.FieldCondition(key="document_id", match=models.MatchValue(value=document_id))]
    )
