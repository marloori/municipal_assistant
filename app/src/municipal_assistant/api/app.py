"""FastAPI application: contract endpoints, document endpoints and the static frontend.

Run (development):
    uv run uvicorn --factory municipal_assistant.api.app:create_app --host 127.0.0.1 --port 8000

Contract endpoints are unauthenticated, as the Delivery Pack requires (CLAUDE.md
§2.1). Login and roles arrive in Step 4; destructive endpoints wait for them.
"""

import logging
import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

import httpx
import openai
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse

from municipal_assistant.api.services import Services, build_services
from municipal_assistant.config import Settings, get_settings
from municipal_assistant.ingestion.pipeline import ingest_pdf

logger = logging.getLogger(__name__)

_DOCUMENT_ID = re.compile(r"^doc-[0-9a-f]{16}$")
# Failures of the services behind ingestion: reported as 503, details only in the log.
_SERVICE_ERRORS = (
    openai.OpenAIError,
    httpx.HTTPError,
    ResponseHandlingException,
    UnexpectedResponse,
    ConnectionError,
)


class DocumentResponse(BaseModel):
    """Contract fields (document_id, status) plus details for the back-office."""

    document_id: str
    status: str
    title: str = ""
    chunks: int = 0
    duplicate: bool = False
    seconds: dict[str, float] = {}


class DocumentSummary(BaseModel):
    document_id: str
    title: str
    pages: int
    chunks: int
    ingested_at: str
    uploaded_by: str


def create_app(services: Services | None = None, settings: Settings | None = None) -> FastAPI:
    """Build the app; tests pass ready-made services, production builds them at start-up."""
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        if getattr(app.state, "services", None) is None:
            app.state.services = build_services(settings)
        yield

    app = FastAPI(title="Latentia front-desk assistant", lifespan=lifespan)
    app.state.services = services

    def get_services(request: Request) -> Services:
        return request.app.state.services

    @app.get("/health")
    def health(request: Request) -> JSONResponse:
        """200 when every service the app depends on answers; 503 with the reasons otherwise."""
        problems = get_services(request).readiness_problems()
        if problems:
            return JSONResponse(
                status_code=503, content={"status": "unavailable", "problems": problems}
            )
        return JSONResponse(content={"status": "ok"})

    @app.post("/documents", status_code=201, response_model=DocumentResponse)
    def upload_document(request: Request, file: Annotated[UploadFile, File()]) -> DocumentResponse:
        """Index one PDF synchronously; answer only once it is searchable.

        Sync on purpose: FastAPI runs it in a worker thread, so CPU-bound OCR
        does not block the event loop.
        """
        services = get_services(request)
        data = file.file.read(services.limits.max_bytes + 1)
        if len(data) > services.limits.max_bytes:
            raise HTTPException(
                413, f"The file is larger than {services.limits.max_bytes // (1024 * 1024)} MB."
            )
        try:
            with services.ingest_lock:
                result = ingest_pdf(
                    data,
                    file.filename or "upload.pdf",  # display name only, never a path
                    ocr=services.ocr,
                    embedder=services.embedder,
                    index=services.index,
                    max_tokens=services.max_tokens,
                    overlap_share=services.overlap_share,
                )
                if result.status == "ready":
                    services.store_pdf(result.document_id, data)
        except _SERVICE_ERRORS as error:
            logger.exception("Ingestion failed: %s", type(error).__name__)
            raise HTTPException(
                503, "The indexing service is unavailable; the document was not indexed."
            ) from error
        if result.status != "ready":
            raise HTTPException(422, result.message)
        return DocumentResponse(
            document_id=result.document_id,
            status="ready",
            title=result.title,
            chunks=result.chunks,
            duplicate=result.duplicate,
            seconds=result.seconds,
        )

    @app.get("/api/documents", response_model=list[DocumentSummary])
    def list_documents(request: Request) -> list[DocumentSummary]:
        """Indexed documents (titles of public policies). Login is added in Step 4."""
        return [
            DocumentSummary(
                document_id=record.document_id,
                title=record.title,
                pages=record.pages,
                chunks=record.chunks,
                ingested_at=record.ingested_at,
                uploaded_by=record.uploaded_by,
            )
            for record in get_services(request).index.list_documents()
        ]

    @app.get("/api/documents/{document_id}/pdf")
    def document_pdf(request: Request, document_id: str) -> FileResponse:
        """The original PDF, so staff can open the cited page (#page=N)."""
        if not _DOCUMENT_ID.match(document_id):
            raise HTTPException(404, "Document not found.")
        path = get_services(request).pdf_path(document_id)
        if not path.is_file():
            raise HTTPException(404, "Document not found.")
        return FileResponse(path, media_type="application/pdf")

    frontend = Path(settings.frontend_dir)
    if frontend.is_dir():
        app.mount("/", StaticFiles(directory=frontend, html=True), name="frontend")
    return app
