"""Ingestion pipeline: from PDF bytes to structured, chunked, indexed content.

Stages: safety audit (Step 1), structure extraction (2a, 2b), chunking,
dense and sparse embeddings, Qdrant upsert (2c). `ingest_pdf` is what the
`POST /documents` endpoint calls.
"""

import hashlib
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import PurePath

from municipal_assistant.ingestion.audit import DocumentAudit, audit_pdf
from municipal_assistant.ingestion.chunking import chunk_document, chunk_quality
from municipal_assistant.ingestion.embeddings import DenseEmbedder, sparse_document_vector
from municipal_assistant.ingestion.extraction import DocumentContent, PageInput, build_content
from municipal_assistant.ingestion.index import ChunkIndex, DocumentRecord
from municipal_assistant.ingestion.ocr import OcrEngine


@dataclass
class ExtractionResult:
    audit: DocumentAudit
    content: DocumentContent | None  # None when the file was rejected


def page_inputs(audit: DocumentAudit) -> list[PageInput]:
    """Adapt the audited pages to the structure stage's input."""
    inputs = []
    for page in audit.pages:
        if page.data is None:
            raise ValueError(f"Page {page.inventory.page} has no layout data")
        data = page.data
        inputs.append(
            PageInput(
                page=page.inventory.page,
                kind=page.inventory.kind,
                height=data.page_box[3] - data.page_box[1],
                lines=data.lines,
                tables=data.tables,
                ocr_lines=data.ocr_lines,
                image_boxes=data.image_boxes,
                excluded_ocr_boxes=data.excluded_ocr_boxes,
            )
        )
    return inputs


def display_name(file_name: str) -> str:
    """A readable fallback title from the uploaded name (only displayed, never used as a path)."""
    stem = PurePath(file_name.replace("\\", "/")).stem
    return " ".join(stem.replace("_", " ").split()) or "Untitled document"


def extract_pdf(data: bytes, file_name: str, ocr: OcrEngine | None) -> ExtractionResult:
    """Audit a PDF and, unless rejected, extract its structured content."""
    audit = audit_pdf(data, file_name, ocr)
    if audit.status == "rejected":
        return ExtractionResult(audit, None)
    content = build_content(page_inputs(audit), audit.title_hint, display_name(file_name))
    return ExtractionResult(audit, content)


@dataclass
class IngestResult:
    """Outcome of one upload, as reported to the API and the back-office."""

    document_id: str
    status: str  # "ready" or "rejected"
    message: str
    duplicate: bool = False
    title: str = ""
    chunks: int = 0
    seconds: dict[str, float] = field(default_factory=dict)  # extract, embed, index
    quality: dict | None = None
    audit: DocumentAudit | None = None


def document_id_for(sha256: str) -> str:
    """Stable id from the file's bytes: the same file always gets the same id."""
    return "doc-" + sha256[:16]


def ingest_pdf(
    data: bytes,
    file_name: str,
    *,
    ocr: OcrEngine | None,
    embedder: DenseEmbedder,
    index: ChunkIndex,
    uploaded_by: str = "api",
    max_tokens: int = 350,
    overlap_share: float = 0.12,
) -> IngestResult:
    """Audit, extract, chunk, embed and index one PDF; returns only once it is searchable."""
    sha256 = hashlib.sha256(data).hexdigest()
    document_id = document_id_for(sha256)
    if index.document_exists(document_id):
        return IngestResult(document_id, "ready", "Already indexed.", duplicate=True)

    started = time.perf_counter()
    extraction = extract_pdf(data, file_name, ocr)
    extracted = time.perf_counter()
    if extraction.content is None:
        message = (
            extraction.audit.file_findings[0].message
            if extraction.audit.file_findings
            else "Rejected."
        )
        return IngestResult(document_id, "rejected", message, audit=extraction.audit)
    content = extraction.content
    chunks = chunk_document(document_id, content, max_tokens, overlap_share)
    if not chunks:
        return IngestResult(
            document_id, "rejected", "No readable text was found.", audit=extraction.audit
        )

    dense = embedder.embed_documents([chunk.embed_text for chunk in chunks])
    embedded = time.perf_counter()
    sparse = [sparse_document_vector(chunk.embed_text) for chunk in chunks]
    index.ensure_collection(len(dense[0]))
    record = DocumentRecord(
        document_id=document_id,
        title=content.title,
        pages=content.page_count,
        chunks=len(chunks),
        ingested_at=datetime.now(UTC).isoformat(timespec="seconds"),
        uploaded_by=uploaded_by,
        sha256=sha256,
    )
    index.add_document(record, chunks, dense, sparse)
    indexed = time.perf_counter()
    return IngestResult(
        document_id,
        "ready",
        "Indexed.",
        title=content.title,
        chunks=len(chunks),
        seconds={
            "extract": round(extracted - started, 2),
            "embed": round(embedded - extracted, 2),
            "index": round(indexed - embedded, 2),
        },
        quality=chunk_quality(chunks, content, max_tokens),
        audit=extraction.audit,
    )
