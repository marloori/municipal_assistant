"""HTTP clients for the app under test and for the case service, with request recording.

Every request is recorded as an `Exchange` for the report: kind, path, status, time and
error class. Headers and bodies are not recorded, so the case-service token cannot reach
the results folder.

With `--trace`, every request carries the W3C `traceparent` of the current case span, so
the app's spans for the case (its chats and uploads) land in the case's trace.
"""

import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

import httpx
from opentelemetry.propagate import inject

ExchangeKind = Literal["health", "upload", "chat", "case_read", "case_control"]


class HTTPResponse(Protocol):
    """What the runner reads from a response."""

    @property
    def status_code(self) -> int: ...

    @property
    def text(self) -> str: ...

    def json(self) -> Any: ...


class HTTPClient(Protocol):
    """What the runner needs from a client: `httpx.Client` in a real run, Starlette's
    `TestClient` in the unit tests (built on `httpx2`, so not an `httpx.Client`)."""

    def request(
        self,
        method: str,
        url: str,
        *,
        files: Any = None,
        json: Any = None,
        headers: Any = None,
        timeout: Any = None,
    ) -> HTTPResponse: ...


ClientFactory = Callable[[], HTTPClient]


@dataclass
class Exchange:
    kind: ExchangeKind
    method: str
    path: str
    status: int | None
    seconds: float
    error: str | None = None


@dataclass
class Recorder:
    exchanges: list[Exchange] = field(default_factory=list)

    @contextmanager
    def record(
        self, kind: ExchangeKind, method: str, path: str
    ) -> Generator[list[int], None, None]:
        """Time one request. The caller appends the status code to the yielded list."""
        status: list[int] = []
        started = time.perf_counter()
        error: str | None = None
        try:
            yield status
        except httpx.HTTPError as exc:
            error = type(exc).__name__
            raise
        finally:
            self.exchanges.append(
                Exchange(
                    kind=kind,
                    method=method,
                    path=path,
                    status=status[0] if status else None,
                    seconds=round(time.perf_counter() - started, 3),
                    error=error,
                )
            )


@dataclass
class Response:
    """What a step needs from one request. `status` is None when no response arrived."""

    status: int | None
    body: Any
    seconds: float
    error: str | None = None


def _body(response: HTTPResponse) -> Any:
    try:
        return response.json()
    except ValueError:
        return response.text[:2000]


class AppClient:
    """The app under test: /health, POST /documents and chat sessions."""

    def __init__(
        self,
        make_client: ClientFactory,
        recorder: Recorder,
        *,
        upload_timeout_s: float = 600.0,
        chat_timeout_s: float = 180.0,
    ) -> None:
        self._make_client = make_client
        self._recorder = recorder
        self._upload_timeout_s = upload_timeout_s
        self._chat_timeout_s = chat_timeout_s
        self._client = make_client()

    def health(self) -> Response:
        return _send(self._recorder, self._client, "health", "GET", "/health", timeout=10.0)

    def upload(self, path: Path) -> Response:
        files = {"file": (path.name, path.read_bytes(), "application/pdf")}
        return _send(
            self._recorder,
            self._client,
            "upload",
            "POST",
            "/documents",
            files=files,
            timeout=self._upload_timeout_s,
        )

    def new_chat(self) -> "ChatSession":
        """A session with an empty cookie jar: a new chat, as after clearing cookies."""
        return ChatSession(self._make_client(), self._recorder, self._chat_timeout_s)


class ChatSession:
    def __init__(self, client: HTTPClient, recorder: Recorder, timeout_s: float) -> None:
        self._client = client
        self._recorder = recorder
        self._timeout_s = timeout_s

    def send(self, message: str) -> Response:
        return _send(
            self._recorder,
            self._client,
            "chat",
            "POST",
            "/chat",
            json={"message": message},
            timeout=self._timeout_s,
        )


@dataclass(frozen=True)
class Snapshot:
    """The stored records: every case reference with the ids of its follow-ups."""

    follow_ups: dict[str, frozenset[str]]

    @property
    def references(self) -> frozenset[str]:
        return frozenset(self.follow_ups)


class CaseServiceError(RuntimeError):
    """The case service did not answer as the contract says (needed to verify writes)."""


class CaseServiceClient:
    """Reads the case service to verify writes; never writes records itself."""

    def __init__(self, client: HTTPClient, recorder: Recorder, timeout_s: float = 15.0) -> None:
        self._client = client
        self._recorder = recorder
        self._timeout_s = timeout_s

    def list_cases(self) -> list[dict[str, Any]]:
        return self._get("/cases")

    def get_case(self, reference: str) -> dict[str, Any]:
        return self._get(f"/cases/{reference}")

    def snapshot(self) -> Snapshot:
        follow_ups = {}
        for summary in self.list_cases():
            reference = summary["case_reference"]
            case = self.get_case(reference)
            follow_ups[reference] = frozenset(str(f["follow_up_id"]) for f in case["follow_ups"])
        return Snapshot(follow_ups)

    def set_fault(self, mode: Literal["unavailable", "none"]) -> bool:
        """Use the dummy's test control. False when the service has none (the hosted one)."""
        response = _send(
            self._recorder,
            self._client,
            "case_control",
            "POST",
            "/_test/outage",
            json={"mode": mode},
            timeout=self._timeout_s,
        )
        if response.status == 404:
            return False
        if response.status != 200:
            raise CaseServiceError(f"POST /_test/outage answered {response.status}")
        return True

    def _get(self, path: str) -> Any:
        response = _send(
            self._recorder, self._client, "case_read", "GET", path, timeout=self._timeout_s
        )
        if response.status != 200:
            raise CaseServiceError(f"GET {path} answered {response.status or response.error}")
        return response.body


def _send(
    recorder: Recorder,
    client: HTTPClient,
    kind: ExchangeKind,
    method: str,
    path: str,
    **kwargs: Any,
) -> Response:
    headers = dict(kwargs.pop("headers", None) or {})
    inject(headers)  # nothing unless tracing is on and a case span is current
    if headers:
        kwargs["headers"] = headers
    started = time.perf_counter()
    try:
        with recorder.record(kind, method, path) as status:
            response = client.request(method, path, **kwargs)
            status.append(response.status_code)
    except httpx.HTTPError as exc:
        return Response(None, None, time.perf_counter() - started, type(exc).__name__)
    return Response(response.status_code, _body(response), time.perf_counter() - started)
