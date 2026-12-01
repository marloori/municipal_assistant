"""Every app log line carries a UTC time and the id of its request (D-039).

The id on a record must equal the `X-Request-ID` header of the response, for an async
endpoint, for a sync endpoint (run by Starlette in a worker thread) and for two requests
handled at the same time; outside a request it is "-". The formatted line must keep
redacting secrets (D-024).
"""

import asyncio
import logging
import re
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI, Response
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from municipal_assistant.api.app import create_app
from municipal_assistant.config import Settings
from municipal_assistant.log_context import (
    NO_REQUEST,
    AppLogFormatter,
    bound_request_id,
    current_request_id,
)
from municipal_assistant.log_redaction import (
    REDACTED,
    ensure_app_log_handler,
    install_log_redaction,
    uninstall_log_redaction,
)
from pydantic import SecretStr

SECRET = "case-service-token-0123456789"  # made up for the tests
LINE = re.compile(
    r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z (INFO|WARNING|ERROR) ([0-9a-f]{32}|-) "
    r"municipal_assistant[.\w]*: .+$"
)
log = logging.getLogger("municipal_assistant.tests.log_context")


@pytest.fixture(autouse=True)
def clean_factory() -> Iterator[None]:
    uninstall_log_redaction()  # other tests' create_app calls install it process-wide
    yield
    uninstall_log_redaction()


class Lines(logging.Handler):
    """Formats every record of the app's logger with the app's own formatter."""

    def __init__(self) -> None:
        super().__init__()
        self.setFormatter(AppLogFormatter())
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


@pytest.fixture
def lines() -> Iterator[Lines]:
    handler = Lines()
    logger = logging.getLogger("municipal_assistant")
    saved_level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    yield handler
    logger.removeHandler(handler)
    logger.setLevel(saved_level)


def build_app() -> FastAPI:
    """The real app (its middleware) plus test routes, put before the static files."""
    settings = Settings(
        _env_file=None, frontend_dir=Path("frontend/src"), session_secret=SecretStr("s" * 40)
    )
    app = create_app(settings=settings)

    async def async_route() -> dict[str, str]:
        log.info("inside an async endpoint")
        return {"seen": current_request_id()}

    def sync_route() -> dict[str, str]:
        log.info("inside a sync endpoint")
        return {"seen": current_request_id()}

    def traced_route() -> Response:
        return Response("ok", headers={"X-Trace-Id": "0af7651916cd43dd8448eb211c80319c"})

    def failing_route() -> None:
        raise RuntimeError("endpoint bug")

    both_arrived = asyncio.Event()
    arrived: list[int] = []

    async def overlapping_route(n: int) -> dict[str, str]:
        # Each request waits until both are inside the endpoint: they truly overlap.
        log.info("start %d", n)
        arrived.append(n)
        if len(arrived) == 2:
            both_arrived.set()
        await asyncio.wait_for(both_arrived.wait(), timeout=5)
        log.info("end %d", n)
        return {"seen": current_request_id()}

    routes = [
        APIRoute("/t/async", async_route),
        APIRoute("/t/sync", sync_route),
        APIRoute("/t/traced", traced_route),
        APIRoute("/t/failing", failing_route),
        APIRoute("/t/overlap/{n}", overlapping_route),
    ]
    app.router.routes[0:0] = routes
    return app


def records_of(caplog: pytest.LogCaptureFixture, logger_name: str) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == logger_name]


def request_id_of(record: logging.LogRecord) -> str:
    """The id the record factory stamped on the record (not a declared LogRecord field)."""
    return vars(record)["request_id"]


# ---------------------------------------------------------------- the context variable


def test_outside_a_request_the_id_is_a_dash():
    assert current_request_id() == NO_REQUEST == "-"


def test_a_bound_id_is_restored_on_exit_even_after_an_error():
    with bound_request_id("outer"):
        with pytest.raises(RuntimeError), bound_request_id("inner"):
            assert current_request_id() == "inner"
            raise RuntimeError
        assert current_request_id() == "outer"
    assert current_request_id() == NO_REQUEST


# ---------------------------------------------------------------- records inside requests


@pytest.mark.parametrize("path", ["/t/async", "/t/sync"])
def test_a_record_carries_the_id_of_its_response(caplog, path):
    caplog.set_level(logging.INFO)
    response = TestClient(build_app()).get(path)
    request_id = response.headers["X-Request-ID"]
    (record,) = records_of(caplog, log.name)
    assert request_id_of(record) == request_id
    assert response.json()["seen"] == request_id


def test_the_sync_endpoint_runs_in_another_thread_and_still_sees_the_id(caplog):
    """FastAPI runs a sync endpoint in a worker thread; the context must follow it."""
    caplog.set_level(logging.INFO)
    client = TestClient(build_app())
    client.get("/t/async")
    client.get("/t/sync")
    async_record, sync_record = records_of(caplog, log.name)
    assert async_record.thread != sync_record.thread
    assert request_id_of(sync_record) not in (NO_REQUEST, request_id_of(async_record))


def test_sequential_requests_get_different_ids_and_nothing_leaks_after(caplog):
    caplog.set_level(logging.INFO)
    client = TestClient(build_app())
    first = client.get("/t/async").headers["X-Request-ID"]
    second = client.get("/t/async").headers["X-Request-ID"]
    log.info("after the requests")
    ids = [request_id_of(r) for r in records_of(caplog, log.name)]
    assert ids == [first, second, NO_REQUEST]
    assert first != second


async def test_two_overlapping_requests_never_mix_their_ids(caplog):
    caplog.set_level(logging.INFO)
    transport = httpx.ASGITransport(app=build_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        one, two = await asyncio.gather(client.get("/t/overlap/1"), client.get("/t/overlap/2"))
    by_message = {r.getMessage(): request_id_of(r) for r in records_of(caplog, log.name)}
    assert len(by_message) == 4
    for n, response in ((1, one), (2, two)):
        request_id = response.headers["X-Request-ID"]
        assert by_message[f"start {n}"] == by_message[f"end {n}"] == request_id
    assert one.headers["X-Request-ID"] != two.headers["X-Request-ID"]


# ---------------------------------------------------------------- the request line


def test_each_request_gets_one_line_with_method_path_status_and_duration(caplog):
    caplog.set_level(logging.INFO)
    response = TestClient(build_app()).get("/t/async?resident=Jane+Doe&token=abc")
    (record,) = records_of(caplog, "municipal_assistant.api.requests")
    assert request_id_of(record) == response.headers["X-Request-ID"]
    assert record.levelno == logging.INFO
    assert re.fullmatch(r"GET /t/async 200 \d+ ms", record.getMessage())
    assert "Jane" not in record.getMessage()  # the query string is never logged


def test_a_trace_id_is_added_when_the_response_has_one(caplog):
    caplog.set_level(logging.INFO)
    TestClient(build_app()).get("/t/traced")
    (record,) = records_of(caplog, "municipal_assistant.api.requests")
    assert record.getMessage().endswith(" ms trace=0af7651916cd43dd8448eb211c80319c")


def test_successful_health_probes_are_not_logged_but_other_requests_are(caplog):
    caplog.set_level(logging.INFO)
    app = build_app()
    app.state.services = HealthyServices()
    client = TestClient(app)
    assert client.get("/health").status_code == 200
    assert client.get("/no-such-page").status_code == 404
    messages = [r.getMessage() for r in records_of(caplog, "municipal_assistant.api.requests")]
    assert len(messages) == 1 and messages[0].startswith("GET /no-such-page 404 ")


def test_a_failed_health_probe_is_logged_as_a_warning(caplog):
    caplog.set_level(logging.INFO)
    app = build_app()
    app.state.services = HealthyServices(problems=["qdrant"])
    assert TestClient(app).get("/health").status_code == 503
    (record,) = records_of(caplog, "municipal_assistant.api.requests")
    assert record.levelno == logging.WARNING
    assert record.getMessage().startswith("GET /health 503 ")


def test_an_endpoint_that_raises_is_logged_as_an_error_with_its_id(caplog):
    caplog.set_level(logging.INFO)
    client = TestClient(build_app(), raise_server_exceptions=False)
    assert client.get("/t/failing").status_code == 500
    (record,) = records_of(caplog, "municipal_assistant.api.requests")
    assert record.levelno == logging.ERROR
    assert re.fullmatch(r"[0-9a-f]{32}", request_id_of(record))
    assert re.fullmatch(
        r"GET /t/failing failed with an unhandled exception after \d+ ms", record.getMessage()
    )


def test_a_crafted_path_cannot_forge_a_log_line_or_flood_it(caplog):
    """%0A decodes to a line break and %1B to a terminal escape; a long path is cut."""
    caplog.set_level(logging.INFO)
    client = TestClient(build_app())
    client.get("/x%0A2026-12-04T10:00:00.000Z%20INFO%20forged%1B%5B2J")
    client.get("/" + "a" * 1000)
    crafted, long = (r.getMessage() for r in records_of(caplog, "municipal_assistant.api.requests"))
    assert all(c.isprintable() for c in crafted), repr(crafted)
    assert chr(10) not in crafted and chr(27) not in crafted
    assert "forged" in crafted and crafted.endswith(" ms")
    assert long.startswith("GET /" + "a" * 199 + " 404 ")


class HealthyServices:
    """Just enough of `Services` for `/health`."""

    def __init__(self, problems: list[str] | None = None) -> None:
        self.problems = problems or []

    def readiness_problems(self) -> list[str]:
        return self.problems


# ---------------------------------------------------------------- the formatted line


def test_the_line_format_has_a_utc_timestamp_level_id_logger_and_message():
    record = logging.makeLogRecord(
        {
            "name": "municipal_assistant.api.chat",
            "levelno": logging.INFO,
            "levelname": "INFO",
            "msg": "model call took %d ms",
            "args": (840,),
            "created": 0.25,  # 1970-01-01 00:00:00.250 UTC, whatever the local time zone
            "msecs": 250.0,
            "request_id": "9cbe09a057b14af28b50a2f26e771f37",
        }
    )
    assert AppLogFormatter().format(record) == (
        "1970-01-01T00:00:00.250Z INFO 9cbe09a057b14af28b50a2f26e771f37 "
        "municipal_assistant.api.chat: model call took 840 ms"
    )


def test_a_record_made_without_the_factory_prints_a_dash():
    record = logging.makeLogRecord({"name": "municipal_assistant", "msg": "x", "levelname": "INFO"})
    assert " INFO - municipal_assistant: x" in AppLogFormatter().format(record)


def test_lines_inside_and_outside_a_request_match_the_format(lines):
    install_log_redaction()
    with bound_request_id("0123456789abcdef0123456789abcdef"):
        log.info("inside")
    log.warning("outside")
    assert len(lines.lines) == 2
    assert all(LINE.match(line) for line in lines.lines), lines.lines
    assert " 0123456789abcdef0123456789abcdef " in lines.lines[0]
    assert " WARNING - " in lines.lines[1]


def test_a_secret_is_still_redacted_in_a_formatted_line(lines):
    install_log_redaction([SECRET])
    with bound_request_id("0123456789abcdef0123456789abcdef"):
        log.info("calling the case service with %s", SECRET)
    (line,) = lines.lines
    assert SECRET not in line
    assert line.endswith(f"calling the case service with {REDACTED}")
    assert LINE.match(line)


def test_the_app_handler_uses_the_app_format(monkeypatch):
    logger = logging.getLogger("municipal_assistant")
    monkeypatch.setattr(logger, "handlers", [])
    monkeypatch.setattr(logging.getLogger(), "handlers", [])  # as under uvicorn
    monkeypatch.setattr(logger, "level", logger.level)
    ensure_app_log_handler()
    (handler,) = logger.handlers
    assert isinstance(handler.formatter, AppLogFormatter)
