"""The long-lived objects the API needs, built once at start-up and replaceable in tests."""

import logging
import os
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from qdrant_client import QdrantClient

from municipal_assistant.config import Settings
from municipal_assistant.ingestion.embeddings import DenseEmbedder, OpenAICompatibleEmbedder
from municipal_assistant.ingestion.index import ChunkIndex, collection_name
from municipal_assistant.ingestion.ocr import OcrEngine, RapidOcrEngine
from municipal_assistant.ingestion.pdf_checks import UploadLimits

logger = logging.getLogger(__name__)


class Checkable(Protocol):
    def check(self) -> None: ...


@dataclass
class Services:
    ocr: OcrEngine | None
    embedder: DenseEmbedder
    index: ChunkIndex
    storage_dir: Path
    limits: UploadLimits = field(default_factory=UploadLimits)
    max_tokens: int = 350
    overlap_share: float = 0.12
    # Uploads are processed one at a time: OCR is CPU-bound, and serialising keeps
    # two uploads of the same file from being indexed twice.
    ingest_lock: threading.Lock = field(default_factory=threading.Lock)

    def readiness_problems(self) -> list[str]:
        """Empty when the app can serve requests; otherwise what is wrong, safe to show."""
        problems = []
        checks: list[tuple[str, object]] = [
            ("vector index", self.index),
            ("embedding service", self.embedder),
        ]
        for name, component in checks:
            check = getattr(component, "check", None)
            if check is None:
                continue
            try:
                check()
            except Exception:  # any failure means "not ready"; the cause goes to the log only
                logger.warning("Readiness check failed: %s", name, exc_info=True)
                problems.append(f"{name} unavailable")
        if self.ocr is None:
            problems.append("OCR engine not loaded")
        return problems

    def pdf_path(self, document_id: str) -> Path:
        """Where the original PDF is kept; the id is validated by the caller, never a client name."""
        return self.storage_dir / f"{document_id}.pdf"

    def store_pdf(self, document_id: str, data: bytes) -> None:
        """Keep the original PDF for provenance ("open the cited page"), written atomically."""
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        target = self.pdf_path(document_id)
        if target.exists():
            return
        handle, temporary = tempfile.mkstemp(dir=self.storage_dir, suffix=".part")
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
        Path(temporary).replace(target)


def build_services(settings: Settings) -> Services:
    """Real services from the settings (Ollama or vLLM, Qdrant, RapidOCR)."""
    embedder = OpenAICompatibleEmbedder(
        settings.embedding_base_url,
        settings.embedding_api_key.get_secret_value(),
        settings.embedding_model,
        settings.embedding_batch_size,
        settings.embedding_timeout_s,
        query_instruction=settings.embedding_query_instruction,
    )
    index = ChunkIndex(
        QdrantClient(url=settings.qdrant_url), collection_name(settings.embedding_model)
    )
    return Services(
        ocr=RapidOcrEngine(settings.ocr_model_dir),
        embedder=embedder,
        index=index,
        storage_dir=settings.document_storage_dir,
        max_tokens=settings.chunk_max_tokens,
        overlap_share=settings.chunk_overlap_share,
    )
