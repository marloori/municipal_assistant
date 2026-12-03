"""Ingestion pipeline: from PDF bytes to structured, chunked, indexed content.

Stages: safety audit (Step 1), structure extraction (2a, 2b), chunking,
dense and sparse embeddings, Qdrant upsert (2c). `ingest_pdf` is what the
`POST /documents` endpoint calls. Quarantined text is stored next to the chunks as
withheld passages, which no search sees until an administrator releases them (D-043).

Tracing (docs/tracing.md): under the endpoint's `ingestion.document` span, each stage
is a span: `ingestion.extract` (audit, OCR and structure), `ingestion.chunk`,
`ingestion.embed` (the embedding calls are its children) and `ingestion.index`.
A stage that runs out of time ends red with the `DeadlineExceeded` exception.
"""

import hashlib
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import PurePath

from opentelemetry import trace

from municipal_assistant.ingestion.audit import DEFAULT_LIMITS, DocumentAudit, audit_pdf
from municipal_assistant.ingestion.chunking import chunk_document, chunk_quality
from municipal_assistant.ingestion.deadline import Deadline, DeadlineExceeded
from municipal_assistant.ingestion.embeddings import DenseEmbedder, sparse_document_vector
from municipal_assistant.ingestion.extraction import DocumentContent, PageInput, build_content
from municipal_assistant.ingestion.guardrail import Guardrail, screen_chunks
from municipal_assistant.ingestion.index import ChunkIndex, DocumentRecord
from municipal_assistant.ingestion.ocr import OcrEngine
from municipal_assistant.ingestion.pdf_checks import UploadLimits
from municipal_assistant.ingestion.quarantine import document_blocks, withheld_passages
from municipal_assistant.tracing import get_tracer, set_attributes, set_chain_kind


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


def extract_pdf(
    data: bytes,
    file_name: str,
    ocr: OcrEngine | None,
    deadline: Deadline | None = None,
    limits: UploadLimits = DEFAULT_LIMITS,
) -> ExtractionResult:
    """Audit a PDF and, unless rejected, extract its structured content.

    Args:
        limits: Size and page limits; a letter (D-048) has tighter ones than a policy.

    Raises:
        DeadlineExceeded: the deadline passed during the audit.
    """
    audit = audit_pdf(data, file_name, ocr, limits=limits, deadline=deadline)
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
    timed_out: bool = False  # rejected because processing exceeded the time limit
    # Passages kept out of the index for review (D-043). For a duplicate: those still pending.
    withheld: int = 0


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
    deadline: Deadline | None = None,
    guardrail: Guardrail | None = None,
) -> IngestResult:
    """Audit, extract, chunk, embed and index one PDF; returns only once it is searchable.

    Args:
        guardrail: The LLM guardrail (D-050); None, the default, skips it. Chunks it
            flags are stored as withheld passages for an administrator's review.
        deadline: The time allowed for this upload. It is checked before each page,
            before embedding and before indexing, so a document that runs out of
            time is rejected (`timed_out`) with nothing written to the index.
    """
    sha256 = hashlib.sha256(data).hexdigest()
    document_id = document_id_for(sha256)
    if index.document_exists(document_id):
        pending = index.count_withheld(document_id)
        return IngestResult(
            document_id, "ready", "Already indexed.", duplicate=True, withheld=pending
        )
    try:
        return _ingest_new(
            data,
            file_name,
            document_id,
            sha256,
            ocr=ocr,
            embedder=embedder,
            index=index,
            uploaded_by=uploaded_by,
            max_tokens=max_tokens,
            overlap_share=overlap_share,
            deadline=deadline,
            guardrail=guardrail,
        )
    except DeadlineExceeded as exceeded:
        message = (
            f"Processing this document took longer than {exceeded.limit_s:g} seconds, "
            "the limit for one upload. Nothing was indexed."
        )
        return IngestResult(document_id, "rejected", message, timed_out=True)


def _ingest_new(
    data: bytes,
    file_name: str,
    document_id: str,
    sha256: str,
    *,
    ocr: OcrEngine | None,
    embedder: DenseEmbedder,
    index: ChunkIndex,
    uploaded_by: str,
    max_tokens: int,
    overlap_share: float,
    deadline: Deadline | None,
    guardrail: Guardrail | None = None,
) -> IngestResult:
    """The work of `ingest_pdf` for a file that is not indexed yet."""
    tracer = get_tracer()
    trace.get_current_span().set_attribute("document.id", document_id)
    started = time.perf_counter()
    with tracer.start_as_current_span("ingestion.extract") as span:
        set_chain_kind(span)
        extraction = extract_pdf(data, file_name, ocr, deadline)
        _record_audit(span, extraction)
    extracted = time.perf_counter()
    if extraction.content is None:
        message = (
            extraction.audit.file_findings[0].message
            if extraction.audit.file_findings
            else "Rejected."
        )
        return IngestResult(document_id, "rejected", message, audit=extraction.audit)
    content = extraction.content
    with tracer.start_as_current_span("ingestion.chunk") as span:
        set_chain_kind(span)
        chunks = chunk_document(document_id, content, max_tokens, overlap_share)
        set_attributes(
            span,
            {
                "chunk.count": len(chunks),
                "chunk.max_tokens": max_tokens,
                "chunk.overlap_share": overlap_share,
            },
        )
    if not chunks:
        return IngestResult(
            document_id, "rejected", "No readable text was found.", audit=extraction.audit
        )
    withheld = withheld_passages(
        document_id, content.title, document_blocks(extraction.audit), len(chunks)
    )
    screened = time.perf_counter()
    if guardrail is not None:
        # Pass 2 (D-050): what the model flags joins the passages withheld by pass 1.
        chunks, flagged = screen_chunks(chunks, guardrail, deadline)
        withheld = flagged + withheld
    guarded = time.perf_counter()

    with tracer.start_as_current_span("ingestion.embed") as span:
        set_chain_kind(span)
        texts = [chunk.embed_text for chunk in chunks] + [p.embed_text for p in withheld]
        set_attributes(span, {"embedding.texts": len(texts), "embedding.withheld": len(withheld)})
        if deadline is not None:
            deadline.check("embedding")
        vectors = embedder.embed_documents(texts)
    embedded = time.perf_counter()
    with tracer.start_as_current_span("ingestion.index") as span:
        set_chain_kind(span)
        if deadline is not None:
            deadline.check("indexing")  # the last check: nothing has been written yet
        dense, withheld_dense = vectors[: len(chunks)], vectors[len(chunks) :]
        sparse = [sparse_document_vector(chunk.embed_text) for chunk in chunks]
        withheld_sparse = [sparse_document_vector(passage.embed_text) for passage in withheld]
        index.ensure_collection(len(vectors[0]))
        record = DocumentRecord(
            document_id=document_id,
            title=content.title,
            pages=content.page_count,
            chunks=len(chunks),
            ingested_at=datetime.now(UTC).isoformat(timespec="seconds"),
            uploaded_by=uploaded_by,
            sha256=sha256,
        )
        index.add_document(record, chunks, dense, sparse, withheld, withheld_dense, withheld_sparse)
        set_attributes(
            span,
            {
                "index.points": len(chunks) + len(withheld),
                "index.withheld": len(withheld),
                "index.dimensions": len(vectors[0]),
            },
        )
    indexed = time.perf_counter()
    return IngestResult(
        document_id,
        "ready",
        "Indexed.",
        title=content.title,
        chunks=len(chunks),
        withheld=len(withheld),
        seconds={
            "extract": round(extracted - started, 2),
            "embed": round(embedded - extracted - (guarded - screened), 2),
            "index": round(indexed - embedded, 2),
        }
        | ({"guardrail": round(guarded - screened, 2)} if guardrail is not None else {}),
        quality=chunk_quality(chunks, content, max_tokens),
        audit=extraction.audit,
    )


def _record_audit(span: trace.Span, extraction: ExtractionResult) -> None:
    """The safety audit's verdict on the extract span: pages by kind, OCR, findings."""
    audit = extraction.audit
    kinds = Counter(str(page.inventory.kind) for page in audit.pages)
    set_attributes(
        span,
        {
            "audit.status": audit.status,
            "audit.pages": audit.page_count,
            "audit.ocr_ran": audit.ocr_ran,
            "audit.findings": len(audit.all_findings()),
            "audit.quarantined_spans": sum(len(p.quarantined_span_ids) for p in audit.pages),
            "audit.seconds": round(audit.seconds, 2),
        }
        | {f"audit.pages.{kind}": count for kind, count in kinds.items()},
    )
    if extraction.content is None:
        span.set_attribute("audit.rejected", True)
