"""FastAPI application: contract endpoints, document endpoints and the static frontend.

Run (development):
    uv run uvicorn --factory municipal_assistant.api.app:create_app --host 127.0.0.1 --port 8000

Contract endpoints are unauthenticated, as the Delivery Pack requires
(docs/technical-documentation.md §2.1); they read the session only to record who acted.
The UI endpoints check roles on the server (api/auth.py, api/admin.py), and require the
information notice to be acknowledged first (api/notice.py, D-023). Every
response carries an X-Request-ID, which is also the request id of its audit
records.

Tracing (docs/tracing.md): with TRACE_ENABLED=true (or `municipal-assistant-serve
--trace`), spans go to Phoenix from start-up to shutdown. Chat turns and uploads
answer with an X-Trace-Id as well; their spans carry the X-Request-ID as
`request.id`, so a trace and its audit records can be matched both ways.
"""

import logging
import os
import re
import time
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

import httpx
import openai
from fastapi import Depends, FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from openinference.instrumentation import suppress_tracing
from opentelemetry import trace
from pydantic import BaseModel
from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse
from starlette.staticfiles import PathLike
from starlette.types import Scope

from municipal_assistant.api import admin, auth
from municipal_assistant.api import cases as cases_api
from municipal_assistant.api import chat as chat_api
from municipal_assistant.api import letters as letters_api
from municipal_assistant.api import notice as notice_api
from municipal_assistant.api import quarantine as quarantine_api
from municipal_assistant.api.auth import (
    AuthConfig,
    optional_user,
    record_event,
    require_roles,
    require_user,
)
from municipal_assistant.api.notice import Notice, load_notice
from municipal_assistant.api.services import Services, build_services
from municipal_assistant.api.sessions import LoginThrottle, SessionSigner
from municipal_assistant.api.trace_context import TRACE_HEADER, traced_upload
from municipal_assistant.config import Settings, get_settings
from municipal_assistant.db.users import User
from municipal_assistant.ingestion.deadline import Deadline
from municipal_assistant.ingestion.pipeline import ingest_pdf
from municipal_assistant.log_context import bound_request_id
from municipal_assistant.log_redaction import (
    ensure_app_log_handler,
    install_log_redaction,
    secret_values,
)
from municipal_assistant.tracing import (
    ConversationAnchors,
    set_attributes,
    set_payload,
    setup_tracing,
    shutdown_tracing,
)

logger = logging.getLogger(__name__)
# One line per request (D-040); its own name, so its level can be set apart.
request_logger = logging.getLogger("municipal_assistant.api.requests")

_DOCUMENT_ID = re.compile(r"^doc-[0-9a-f]{16}$")
_LOGGED_PATH_MAX = 200
# Failures of the services behind ingestion: reported as 503, details only in the log.
_SERVICE_ERRORS = (
    openai.OpenAIError,
    httpx.HTTPError,
    ResponseHandlingException,
    UnexpectedResponse,
    ConnectionError,
)


class DocumentResponse(BaseModel):
    """Contract fields (document_id, status) plus details for the back-office.

    `withheld` counts the passages kept out of the index for an administrator's review
    (D-043); for a duplicate, the ones still waiting. The document itself is searchable.
    """

    document_id: str
    status: str
    title: str = ""
    chunks: int = 0
    duplicate: bool = False
    seconds: dict[str, float] = {}
    withheld: int = 0


class DocumentSummary(BaseModel):
    document_id: str
    title: str
    pages: int
    chunks: int
    ingested_at: str
    uploaded_by: str


def log_request(request: Request, response: Response | None) -> None:
    """Log one line for a request in the app's format, so it carries the id (D-040).

    The line gives the method, the path, the status, the duration in ms and, when tracing
    gave the response a trace id, that id. Uvicorn's access line stays as it is, but it
    carries no request id. Not logged:
    - the query string: it may hold personal data or a secret;
    - successful `/health` probes: Docker sends one every 15 s (`app/Dockerfile`).

    Args:
        response: None when the endpoint raised: logged as an error. The traceback itself
            is logged by the server, without the id; the times put the two side by side.
    """
    # Printable characters only, and a bounded length: a crafted path (%0A decodes to a
    # line break) must not forge a log line.
    path = "".join(c if c.isprintable() else "?" for c in request.url.path)[:_LOGGED_PATH_MAX]
    elapsed_ms = round((time.perf_counter() - request.state.started) * 1000)
    if response is None:
        request_logger.error(
            "%s %s failed with an unhandled exception after %d ms",
            request.method,
            path,
            elapsed_ms,
        )
        return
    status = response.status_code
    if path == "/health" and status == 200:
        return
    trace_id = response.headers.get(TRACE_HEADER)
    request_logger.log(
        logging.WARNING if status >= 500 else logging.INFO,
        "%s %s %d %d ms%s",
        request.method,
        path,
        status,
        elapsed_ms,
        f" trace={trace_id}" if trace_id else "",
    )


def create_app(
    services: Services | None = None,
    settings: Settings | None = None,
    notice: Notice | None = None,
) -> FastAPI:
    """Build the app; tests pass ready-made services, production builds them at start-up.

    Args:
        notice: The information notice in force. By default it is read from
            the frontend folder (`load_notice`); tests may pass their own.

    Raises:
        ValueError: SESSION_SECRET is missing or shorter than 32 characters
            (fail closed: no app with forgeable sessions).
        FileNotFoundError: the frontend folder exists but a notice file is
            missing (fail closed: no UI without its notice).
    """
    settings = settings or get_settings()
    # First, so that nothing logged while building the app can carry a secret (D-024).
    install_log_redaction(secret_values(settings))
    ensure_app_log_handler()
    auth_config = AuthConfig(
        signer=SessionSigner(
            settings.session_secret.get_secret_value(), settings.session_max_age_s
        ),
        throttle=LoginThrottle(settings.login_max_failures, settings.login_window_s),
        cookie_secure=settings.session_cookie_secure,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        # Before the services: the OpenAI clients they create are then instrumented.
        provider = setup_tracing(settings) if settings.trace_enabled else None
        if provider is not None:
            logger.info(
                "Tracing to Phoenix project %r at %s",
                settings.phoenix_project_name,
                settings.phoenix_collector_endpoint,
            )
        try:
            if getattr(app.state, "services", None) is None:
                app.state.services = build_services(settings)
            yield
            app.state.services.close()
        finally:
            if provider is not None:
                shutdown_tracing(provider)

    app = FastAPI(
        title="Latentia front-desk assistant",
        lifespan=lifespan,
        # FastAPI's own OpenTelemetry spans (on by default once a provider exists) would make
        # every request a separate trace, Docker's /health probes and static files included,
        # and split a chat across traces. The app's spans carry the request id instead.
        telemetry={"tracing": False, "metrics": False, "logs": False},
    )
    app.state.services = services
    app.state.auth = auth_config
    app.state.notice = notice if notice is not None else load_notice(Path(settings.frontend_dir))
    app.state.conversations = ConversationAnchors()  # one trace per web chat (tracing on)

    @app.middleware("http")
    async def request_context(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        # Always a fresh id: a client-supplied one could be forged into the audit log.
        request.state.request_id = uuid.uuid4().hex
        request.state.started = time.perf_counter()
        # Bound while the request is handled: its log records carry the id (D-040). The
        # endpoint's task, and the worker thread of a sync endpoint, copy this context.
        with bound_request_id(request.state.request_id):
            try:
                response = await call_next(request)
            except Exception:
                log_request(request, None)
                raise
            response.headers["X-Request-ID"] = request.state.request_id
            log_request(request, response)
        return response

    app.include_router(auth.router)
    app.include_router(admin.router)
    app.include_router(notice_api.router)
    app.include_router(cases_api.router)
    app.include_router(chat_api.router)
    app.include_router(letters_api.router)
    app.include_router(quarantine_api.router)

    def get_services(request: Request) -> Services:
        return request.app.state.services

    @app.get("/health")
    def health(request: Request) -> JSONResponse:
        """200 when every service the app depends on answers; 503 with the reasons otherwise."""
        # Probed every few seconds by Docker: its embedding check must not flood Phoenix.
        with suppress_tracing():
            problems = get_services(request).readiness_problems()
        if problems:
            return JSONResponse(
                status_code=503, content={"status": "unavailable", "problems": problems}
            )
        return JSONResponse(content={"status": "ok"})

    @app.post("/documents", status_code=201, response_model=DocumentResponse)
    def upload_document(
        request: Request, response: Response, file: Annotated[UploadFile, File()]
    ) -> DocumentResponse:
        """Index one PDF synchronously; answer only once it is searchable.

        Sync on purpose: FastAPI runs it in a worker thread, so CPU-bound OCR
        does not block the event loop. Unauthenticated (contract); a signed-in
        uploader is recorded as `uploaded_by` and in the audit log.
        """
        data = file.file.read(get_services(request).limits.max_bytes + 1)
        with traced_upload(request, response, len(data)) as span:
            set_payload(span, "document.file_name", file.filename)
            result = _upload(request, file.filename, data)
            set_attributes(
                span,
                {
                    "document.id": result.document_id,
                    "document.title": result.title,
                    "document.status": result.status,
                    "document.duplicate": result.duplicate,
                    "document.chunks": result.chunks,
                    "document.withheld": result.withheld,
                }
                | {f"document.{stage}_s": seconds for stage, seconds in result.seconds.items()},
            )
            return result

    def _upload(request: Request, file_name: str | None, data: bytes) -> DocumentResponse:
        """The work of `upload_document`; every refusal is an HTTPException (red span)."""
        services = get_services(request)
        user = optional_user(request)

        def audit(outcome: str, target: str | None = None) -> None:
            record_event(
                request,
                "upload_document",
                outcome,
                user=user,
                target=target,
                model_config=services.model_config or None,
            )

        if len(data) > services.limits.max_bytes:
            audit("rejected:too_large")
            raise HTTPException(
                413, f"The file is larger than {services.limits.max_bytes // (1024 * 1024)} MB."
            )
        try:
            waiting = time.perf_counter()
            with services.ingest_lock:
                # Counted from here: time spent waiting for the lock is not processing.
                deadline = Deadline(services.ingest_max_s)
                trace.get_current_span().set_attribute(
                    "document.lock_wait_s", round(time.perf_counter() - waiting, 2)
                )
                result = ingest_pdf(
                    data,
                    file_name or "upload.pdf",  # display name only, never a path
                    ocr=services.ocr,
                    embedder=services.embedder,
                    index=services.index,
                    uploaded_by=user.username if user else "api",
                    max_tokens=services.max_tokens,
                    overlap_share=services.overlap_share,
                    deadline=deadline,
                    guardrail=services.guardrail,
                )
                if result.status == "ready":
                    services.store_pdf(result.document_id, data)
        except _SERVICE_ERRORS as error:
            logger.exception("Ingestion failed: %s", type(error).__name__)
            audit("error:service_unavailable")
            raise HTTPException(
                503, "The indexing service is unavailable; the document was not indexed."
            ) from error
        if result.status != "ready":
            audit("rejected:timeout" if result.timed_out else "rejected", result.document_id)
            raise HTTPException(422, result.message)
        audit("duplicate" if result.duplicate else "ready", result.document_id)
        if result.withheld and not result.duplicate:
            # A record of its own, so an administrator sees it in the audit log (D-043).
            # Never the passage text: it is untrusted content.
            logger.warning(
                "Document %s: %d passage(s) withheld for review",
                result.document_id,
                result.withheld,
            )
            record_event(
                request,
                "quarantine",
                "pending",
                user=user,
                target=f"{result.document_id} ({result.withheld} passage(s))",
            )
        return DocumentResponse(
            document_id=result.document_id,
            status="ready",
            title=result.title,
            chunks=result.chunks,
            duplicate=result.duplicate,
            seconds=result.seconds,
            withheld=result.withheld,
        )

    @app.get("/api/documents", response_model=list[DocumentSummary])
    def list_documents(
        request: Request, user: Annotated[User, Depends(require_user)]
    ) -> list[DocumentSummary]:
        """Indexed documents (titles of public policies), for any signed-in user.

        503 when the index cannot be reached, as for uploads and the review of withheld
        passages; before D-051 an outage surfaced as a bare 500.
        """
        try:
            records = get_services(request).index.list_documents()
        except _SERVICE_ERRORS as error:
            logger.warning("Listing documents failed: %s", type(error).__name__)
            raise HTTPException(
                503, "The document index is unavailable. Try again shortly."
            ) from error
        return [
            DocumentSummary(
                document_id=record.document_id,
                title=record.title,
                pages=record.pages,
                chunks=record.chunks,
                ingested_at=record.ingested_at,
                uploaded_by=record.uploaded_by,
            )
            for record in records
        ]

    @app.get("/api/documents/{document_id}/pdf")
    def document_pdf(
        request: Request,
        document_id: str,
        user: Annotated[User, Depends(require_roles("helpdesk", "admin"))],
    ) -> FileResponse:
        """The original PDF, so staff can open the cited page (#page=N)."""
        if not _DOCUMENT_ID.match(document_id):
            raise HTTPException(404, "Document not found.")
        path = get_services(request).pdf_path(document_id)
        if not path.is_file():
            raise HTTPException(404, "Document not found.")
        return FileResponse(path, media_type="application/pdf")

    frontend = Path(settings.frontend_dir)
    if frontend.is_dir():
        app.mount("/", RevalidatedStaticFiles(directory=frontend, html=True), name="frontend")
    return app


class RevalidatedStaticFiles(StaticFiles):
    """The frontend's files, which the browser must revalidate before each use.

    Without a Cache-Control header, browsers reuse a cached file for a while without asking,
    so after an update a page could run with an old script (seen on 1 Dec: a new login.html
    with the previous login.js). `no-cache` still allows the cache: the browser asks with the
    ETag and gets a short 304 when nothing changed.
    """

    def file_response(
        self, full_path: PathLike, stat_result: os.stat_result, scope: Scope, status_code: int = 200
    ) -> Response:
        response = super().file_response(full_path, stat_result, scope, status_code)
        response.headers["Cache-Control"] = "no-cache"
        return response
