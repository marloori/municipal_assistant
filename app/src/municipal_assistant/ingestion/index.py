"""Qdrant index of chunks: one collection per embedding model.

Each point carries a dense vector ("dense"), a sparse BM25 vector ("bm25") and
its provenance payload. `status` is "active" or "quarantined"; searches only
see active chunks, so the guardrail review of Step 3b is a payload update.
Document-level fields are stored on the chunk at position 0, which makes the
index the single source of truth for the document list.
"""

import re
from dataclasses import dataclass

from qdrant_client import QdrantClient, models

from municipal_assistant.ingestion.chunking import Chunk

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
    ) -> None:
        """Upsert all chunks of one document (idempotent: chunk ids are deterministic)."""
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
                payload |= {
                    "document_pages": document.pages,
                    "document_chunks": document.chunks,
                    "uploaded_by": document.uploaded_by,
                    "sha256": document.sha256,
                }
            points.append(_point(chunk.chunk_id, payload, vector, (indices, values)))
        self._client.upsert(self.collection, points=points, wait=True)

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
                payload = point.payload or {}
                records.append(
                    DocumentRecord(
                        document_id=payload["document_id"],
                        title=payload["title"],
                        pages=payload["document_pages"],
                        chunks=payload["document_chunks"],
                        ingested_at=payload["ingested_at"],
                        uploaded_by=payload.get("uploaded_by", ""),
                        sha256=payload["sha256"],
                    )
                )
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
