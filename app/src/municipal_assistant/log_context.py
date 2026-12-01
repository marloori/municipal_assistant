"""The id of the HTTP request being handled, on every log record (D-039).

The request middleware (`api/app.py`) gives each request a fresh id, sends it back as
the `X-Request-ID` header and writes it into the request's audit rows. It also binds
the id to `REQUEST_ID`, a context variable, for as long as the request is handled.
The logging record factory (`log_redaction.install_log_redaction`) copies the bound
value onto each record as `record.request_id`, so the app's handler can print it and
a log line can be matched with its response and its audit rows.

Why a context variable: each asyncio task and each worker thread started by
Starlette (sync endpoints and dependencies run in `anyio.to_thread.run_sync`, which
copies the context) sees the value of the request it serves, and two concurrent
requests never see each other's id. A thread started by hand with
`threading.Thread` does not copy the context, so its records carry `NO_REQUEST`.

Why the record factory and not a logging filter: a filter on a logger runs only for
records logged on that exact logger, not on its children, and a filter on a handler
is invisible to anything that reads records without that handler (pytest's
`caplog`, a host's own handlers). The factory runs once for every record, wherever
it is logged.
"""

import logging
import time
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar

NO_REQUEST = "-"
"""The value outside a request: start-up, shutdown, background work, CLIs."""

REQUEST_ID: ContextVar[str] = ContextVar("request_id", default=NO_REQUEST)


def current_request_id() -> str:
    """The id of the request being handled in this context, or `NO_REQUEST`."""
    return REQUEST_ID.get()


@contextmanager
def bound_request_id(request_id: str) -> Generator[None]:
    """Bind `request_id` to this context for the duration of the block.

    The previous value is restored on exit, even when the block raises, so an id never
    leaks into whatever this context runs next.
    """
    token = REQUEST_ID.set(request_id)
    try:
        yield
    finally:
        REQUEST_ID.reset(token)


def add_request_id(record: logging.LogRecord) -> None:
    """Copy the bound request id onto a log record, as `record.request_id`."""
    record.request_id = current_request_id()


APP_LOG_FORMAT = "%(asctime)s %(levelname)s %(request_id)s %(name)s: %(message)s"


class AppLogFormatter(logging.Formatter):
    """The app's line format: UTC time, level, request id, logger and message (D-039).

    Example (the id is shortened here):

        2026-12-04T10:15:02.118Z INFO 3f2a9c... municipal_assistant.api.requests: POST /chat 200 1840 ms

    - The time is ISO 8601 in UTC, with milliseconds and a `Z`, so lines from the app,
      Docker (`docker logs -t`) and the vLLM servers can be put side by side whatever
      the machine's time zone.
    - A record created without the app's record factory (redaction not installed)
      prints `NO_REQUEST` as its id instead of failing to format.
    """

    converter = time.gmtime
    # Used only when no `datefmt` is given: then logging appends the milliseconds.
    default_time_format = "%Y-%m-%dT%H:%M:%S"
    default_msec_format = "%s.%03dZ"

    def __init__(self) -> None:
        super().__init__(APP_LOG_FORMAT, defaults={"request_id": NO_REQUEST})
