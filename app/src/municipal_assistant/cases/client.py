"""Backend client of the case service (technical documentation §2.2 and §2.3; D-025).

Only the backend talks to the case service. The token goes in the `Authorization`
header and nowhere else: not in an exception, a log line or a reply. Log records are
redacted anyway (D-024), because the token is a `SecretStr` setting.

Failures are raised by kind, so that the chat and the UI can say the right thing:

| Exception | When | What the assistant may say |
| --- | --- | --- |
| `CaseUnavailable` | 503, other 5xx on reads, timeouts, connection errors | the case service is unavailable; **not** that the case is missing |
| `CaseNotFound` | 404 | the reference is not in the case list |
| `CaseRejected` | 422 | the service refused the request body |
| `CaseTokenRefused` | 401 or 403 | a configuration problem of the backend (shown as 502) |
| `CaseResponseInvalid` | any other status, or a body that breaks the contract | an unexpected answer |
| `WriteOutcomeUnknown` | a write that may have been stored | nothing, until the records are read back (§2.3, rule 4) |

Retries: a read is retried once, after a short pause, when the service is
unavailable. A write is **never** retried. A write that fails before the request
leaves (connection refused, no free connection) wrote nothing, so it is
"unavailable". Once the request may have reached the service (a timeout while
waiting for the answer, a dropped connection, a 5xx other than 503, or a 201 whose
body cannot be read), the outcome is unknown.

Tracing: every attempt is a `case_service <METHOD> <route>` span (docs/tracing.md) with
the route template, the case reference, the status code, the latency and the error
kind. Headers and bodies are never recorded, so the token cannot reach a span.
"""

import logging
import re
import time
from collections.abc import Callable
from typing import Any, NoReturn
from urllib.parse import quote, unquote

import httpx
from opentelemetry.trace import Span, SpanKind
from pydantic import BaseModel, TypeAdapter, ValidationError

from municipal_assistant.cases.models import (
    NOTE_MAX,
    REPORT_MAX,
    TITLE_MAX,
    Case,
    CaseSummary,
    FollowUp,
)
from municipal_assistant.tracing import get_tracer, mark_failed, set_attributes

logger = logging.getLogger(__name__)

REFERENCE_MAX = 64

_CASE_LIST = TypeAdapter(list[CaseSummary])

# Raised before the request leaves the client: nothing can have been written.
_NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.UnsupportedProtocol)


class CaseServiceError(Exception):
    """A case-service call failed. `kind` is a stable name for replies, audit and tests."""

    kind = "unexpected"


class CaseUnavailable(CaseServiceError):
    kind = "unavailable"


class CaseNotFound(CaseServiceError):
    kind = "not_found"


class CaseRejected(CaseServiceError):
    kind = "rejected"


class CaseTokenRefused(CaseServiceError):
    kind = "token_refused"


class CaseResponseInvalid(CaseServiceError):
    kind = "unexpected"


class WriteOutcomeUnknown(CaseServiceError):
    """The write may or may not have been stored: read back before reporting anything."""

    kind = "write_outcome_unknown"


class CaseClient:
    """Synchronous client; one instance is shared by the app (httpx clients are thread-safe).

    Args:
        base_url: The case service, e.g. `http://127.0.0.1:8001`.
        token: The team token, sent as a Bearer credential.
        timeout_s: Longest wait for an answer, per attempt.
        read_retries: Extra attempts for a read that found the service unavailable.
        retry_pause_s: Pause before each extra attempt.
        transport: For tests (`httpx.MockTransport`).
        sleep: For tests, to skip the pause.
    """

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout_s: float = 10.0,
        read_retries: int = 1,
        retry_pause_s: float = 0.5,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not token:
            raise ValueError("The case-service token is empty (CASE_SERVICE_TOKEN).")
        self._read_retries = read_retries
        self._retry_pause_s = retry_pause_s
        self._sleep = sleep
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            timeout=httpx.Timeout(timeout_s, connect=min(3.0, timeout_s)),
            transport=transport,
            follow_redirects=False,  # a redirect could carry the token to another host
        )

    def close(self) -> None:
        self._http.close()

    # ---------------------------------------------------------------- reads

    def list_cases(self) -> list[CaseSummary]:
        """Every case, as `{case_reference, title, status}`."""
        body = self._read("/cases")
        try:
            return _CASE_LIST.validate_python(body)
        except ValidationError as error:
            raise CaseResponseInvalid("The case list does not match the contract.") from error

    def get_case(self, case_reference: str) -> Case:
        """One case with its report, observations, appointment date and notes."""
        body = self._read(_case_path(case_reference))
        return _parse(Case, body, "The case does not match the contract.")

    # ---------------------------------------------------------------- writes (never retried)

    def create_case(self, title: str, report: str) -> Case:
        """Open a new case; the service assigns the reference and `status=reported`."""
        title, report = title.strip(), report.strip()
        _check_length("title", title, TITLE_MAX)
        _check_length("report", report, REPORT_MAX)
        body = self._write("/cases", {"title": title, "report": report})
        return _parse_written(Case, body)

    def add_follow_up(self, case_reference: str, note: str) -> FollowUp:
        """Leave a note on a case. It changes nothing else, books nothing, notifies no one."""
        note = note.strip()
        _check_length("note", note, NOTE_MAX)
        body = self._write(f"{_case_path(case_reference)}/follow-ups", {"note": note})
        return _parse_written(FollowUp, body)

    # ---------------------------------------------------------------- transport

    def _read(self, path: str) -> Any:
        attempt = 0
        while True:
            try:
                return self._send("GET", path)
            except CaseUnavailable:
                if attempt >= self._read_retries:
                    raise
                attempt += 1
                logger.info("Case service unavailable on GET %s; retry %d", path, attempt)
                self._sleep(self._retry_pause_s)

    def _write(self, path: str, body: dict[str, str]) -> Any:
        try:
            return self._send("POST", path, body)
        except CaseUnavailable as error:
            if error.__cause__ is None or isinstance(error.__cause__, _NOT_SENT):
                raise  # a 503, or the request never left: nothing was written
            raise WriteOutcomeUnknown(
                "The write may or may not have been stored; read back first."
            ) from error.__cause__

    def _send(self, method: str, path: str, body: dict[str, str] | None = None) -> Any:
        route, reference = _route(path)
        with get_tracer().start_as_current_span(
            f"case_service {method} {route}", kind=SpanKind.CLIENT, record_exception=False
        ) as span:
            set_attributes(
                span,
                {"http.request.method": method, "http.route": route, "case.reference": reference},
            )
            started = time.perf_counter()
            try:
                return self._exchange(method, path, body, started, span)
            except CaseServiceError as error:
                mark_failed(span, f"case_service:{error.kind}", str(error))
                raise
            finally:
                span.set_attribute(
                    "case_service.latency_ms", round((time.perf_counter() - started) * 1000)
                )

    def _exchange(
        self, method: str, path: str, body: dict[str, str] | None, started: float, span: Span
    ) -> Any:
        try:
            response = self._http.request(method, path, json=body)
        except httpx.TimeoutException as error:
            logger.warning("Case service %s %s timed out", method, path)
            raise CaseUnavailable("The case service did not answer in time.") from error
        except httpx.TransportError as error:
            logger.warning("Case service %s %s failed: %s", method, path, type(error).__name__)
            raise CaseUnavailable("The case service cannot be reached.") from error
        latency_ms = round((time.perf_counter() - started) * 1000)
        logger.info(
            "Case service %s %s -> %d (%d ms)", method, path, response.status_code, latency_ms
        )
        status = response.status_code
        span.set_attribute("http.response.status_code", status)
        if status in (200, 201):
            try:
                return response.json()
            except ValueError as error:
                if method == "POST":
                    raise WriteOutcomeUnknown("The write answer could not be read.") from error
                raise CaseResponseInvalid("The answer is not JSON.") from error
        _raise_for(method, status)


_CASE_PATH = re.compile(r"^/cases/(?P<reference>[^/]+)(?P<rest>/follow-ups)?$")


def _route(path: str) -> tuple[str, str | None]:
    """The route template of a path, for span names, and the case reference in it."""
    match = _CASE_PATH.match(path)
    if match is None:
        return path, None
    route = "/cases/{case_reference}" + (match["rest"] or "")
    return route, unquote(match["reference"])


def _raise_for(method: str, status: int) -> NoReturn:
    if status in (401, 403):
        raise CaseTokenRefused("The case service refused the backend's token.")
    if status == 404:
        raise CaseNotFound("No case with this reference.")
    if status == 422:
        raise CaseRejected("The case service rejected the request body.")
    if status == 503:
        raise CaseUnavailable("The case service is unavailable.")
    if status >= 500:
        if method == "POST":
            raise WriteOutcomeUnknown(f"The write got HTTP {status}; it may have been stored.")
        raise CaseUnavailable(f"The case service answered HTTP {status}.")
    raise CaseResponseInvalid(f"Unexpected HTTP {status} from the case service.")


def _case_path(case_reference: str) -> str:
    """`/cases/<reference>`, percent-encoded so that a reference cannot change the path."""
    reference = case_reference.strip()
    if not reference or len(reference) > REFERENCE_MAX or not reference.isprintable():
        raise CaseNotFound("Not a valid case reference.")
    return "/cases/" + quote(reference, safe="")


def _check_length(field: str, value: str, maximum: int) -> None:
    """The service's limits, checked before sending (the proposal layer checks them first)."""
    if not 1 <= len(value) <= maximum:
        raise ValueError(f"{field} must be 1-{maximum} characters after trimming.")


def _parse[M: BaseModel](model: type[M], body: Any, message: str) -> M:
    try:
        return model.model_validate(body)
    except ValidationError as error:
        raise CaseResponseInvalid(message) from error


def _parse_written[M: BaseModel](model: type[M], body: Any) -> M:
    """A 201 whose body breaks the contract: stored, but without a usable id. Read back."""
    try:
        return model.model_validate(body)
    except ValidationError as error:
        raise WriteOutcomeUnknown("The write answer does not match the contract.") from error
