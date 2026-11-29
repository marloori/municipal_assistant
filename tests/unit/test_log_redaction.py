"""Secrets never reach a log line (D-024): values, credential shapes, tracebacks, install."""

import logging
from collections.abc import Iterator
from pathlib import Path

import pytest
from municipal_assistant.api.app import create_app
from municipal_assistant.config import Settings
from municipal_assistant.log_redaction import (
    REDACTED,
    Redactor,
    ensure_app_log_handler,
    install_log_redaction,
    secret_values,
    uninstall_log_redaction,
)
from pydantic import BaseModel, SecretStr

SECRET = "case-service-token-0123456789"  # made up for the tests


class Capture(logging.Handler):
    """Keeps the formatted lines and the records a logger emits."""

    def __init__(self) -> None:
        super().__init__()
        self.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
        self.lines: list[str] = []
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)
        self.lines.append(self.format(record))


@pytest.fixture(autouse=True)
def clean_factory() -> Iterator[None]:
    uninstall_log_redaction()  # other tests' create_app calls install it process-wide
    yield
    uninstall_log_redaction()


@pytest.fixture
def capture() -> Iterator[tuple[logging.Logger, Capture]]:
    logger = logging.getLogger("tests.log_redaction")
    handler = Capture()
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    yield logger, handler
    logger.removeHandler(handler)


# ---------------------------------------------------------------- what is redacted


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Authorization: Bearer abc123.def-456", f"Authorization: Bearer {REDACTED}"),
        ("auth=Basic dXNlcjpwYXNzd29yZA==", f"auth=Basic {REDACTED}"),
        ("key sk-or-v1-0123456789abcdef0123 rejected", f"key {REDACTED} rejected"),
        ("password=hunter22", f"password={REDACTED}"),
        ('{"password": "correct horse"}', f'{{"password": "{REDACTED}"}}'),
        ("OPENAI_API_KEY=abc123", f"OPENAI_API_KEY={REDACTED}"),
        ("postgres_password: s3cr3t", f"postgres_password: {REDACTED}"),
        ("token='xyz 789'", f"token='{REDACTED}'"),
        (
            "postgresql://latentia:pa55word@127.0.0.1:5432/latentia",
            f"postgresql://latentia:{REDACTED}@127.0.0.1:5432/latentia",
        ),
        ("Set-Cookie: session=abc.def; Path=/; HttpOnly", f"Set-Cookie: {REDACTED}"),
    ],
)
def test_credential_shapes_are_redacted(text, expected):
    assert Redactor().redact(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "token (401), simulated outage (503)",
        "max_tokens=350 and prompt tokens: 1233",
        "password authentication failed for user latentia",
        "basic information about bins",
        "GET http://127.0.0.1:8000/health",
        "Chat context lives in an HTTP cookie. Clearing it starts a new chat.",
    ],
)
def test_ordinary_text_is_left_alone(text):
    assert Redactor().redact(text) == text


def test_known_secret_values_are_redacted_wherever_they_appear():
    redactor = Redactor([SECRET])
    assert redactor.redact(f"sent {SECRET}, and again:{SECRET}.") == (
        f"sent {REDACTED}, and again:{REDACTED}."
    )


def test_short_values_are_not_treated_as_secrets():
    # "ollama" is the placeholder key of a local Ollama: blanking it would mangle ordinary logs.
    assert Redactor(["ollama"]).redact("model served by ollama") == "model served by ollama"


def test_a_secret_containing_another_is_replaced_whole():
    redactor = Redactor(["abcdefgh", "abcdefgh-ijklmnop"])
    assert redactor.redact("x abcdefgh-ijklmnop y") == f"x {REDACTED} y"


def test_secret_values_reads_every_set_secret_field():
    class Example(BaseModel):
        token: SecretStr = SecretStr("t" * 12)
        empty: SecretStr = SecretStr("")
        optional: SecretStr | None = None
        url: str = "http://127.0.0.1"

    assert secret_values(Example()) == ["t" * 12]


# ---------------------------------------------------------------- the process-wide hook


def test_installed_redaction_cleans_messages_and_arguments(capture):
    logger, handler = capture
    install_log_redaction([SECRET])
    logger.info("calling the case service with %s", SECRET)
    logger.warning(f"inline {SECRET}")
    assert handler.lines == [
        f"INFO calling the case service with {REDACTED}",
        f"WARNING inline {REDACTED}",
    ]


def test_tracebacks_are_redacted_and_the_raw_exception_is_dropped(capture):
    logger, handler = capture
    install_log_redaction([SECRET])
    try:
        raise RuntimeError(f"upstream refused token {SECRET}")
    except RuntimeError:
        logger.exception("Case lookup failed")
    output = handler.lines[0]
    assert "Traceback" in output and "RuntimeError" in output
    assert SECRET not in output
    assert handler.records[0].exc_info is None  # no handler can read the raw exception


def test_the_shape_of_tuple_arguments_is_kept(capture):
    """uvicorn's access formatter unpacks `args` as a 5-tuple."""
    logger, handler = capture
    install_log_redaction([SECRET])
    args = ("127.0.0.1:5000", "GET", f"/x?key={SECRET}", "1.1", 200)
    logger.info('%s - "%s %s HTTP/%s" %d', *args)
    record = handler.records[0]
    assert isinstance(record.args, tuple) and len(record.args) == 5
    assert SECRET not in handler.lines[0]


def test_a_secret_inside_a_non_string_argument_is_still_redacted(capture):
    logger, handler = capture
    install_log_redaction([SECRET])
    logger.info("headers: %s", {"authorization": f"Bearer {SECRET}"})
    assert SECRET not in handler.lines[0]
    assert REDACTED in handler.lines[0]


def test_install_is_idempotent_and_never_forgets_a_secret(capture):
    logger, handler = capture
    original = logging.getLogRecordFactory()
    install_log_redaction(["first-secret-value"])
    wrapped = logging.getLogRecordFactory()
    install_log_redaction(["second-secret-value"])
    assert logging.getLogRecordFactory() is wrapped  # wrapped once, not twice
    logger.info("first-secret-value second-secret-value")
    assert handler.lines == [f"INFO {REDACTED} {REDACTED}"]
    uninstall_log_redaction()
    assert logging.getLogRecordFactory() is original


def test_without_install_nothing_is_changed(capture):
    logger, handler = capture
    logger.info("calling with %s", SECRET)
    assert handler.lines == [f"INFO calling with {SECRET}"]


def test_the_app_installs_redaction_for_its_own_secrets(capture):
    logger, handler = capture
    session_secret = "session-secret-" + "s" * 30
    create_app(
        settings=Settings(
            _env_file=None,
            frontend_dir=Path("frontend/src"),
            session_secret=SecretStr(session_secret),
        )
    )
    logger.info("signing with %s", session_secret)
    assert handler.lines == [f"INFO signing with {REDACTED}"]


# ---------------------------------------------------------------- the app's own handler


@pytest.fixture
def app_logger() -> Iterator[logging.Logger]:
    """The app's logger with no handler; restored afterwards."""
    logger = logging.getLogger("municipal_assistant")
    saved = (list(logger.handlers), logger.level)
    logger.handlers = []
    yield logger
    logger.handlers, logger.level = saved[0], saved[1]


def test_without_a_host_configuration_the_app_logs_at_info(app_logger, monkeypatch):
    # pytest adds its own handlers to the root logger while a test runs: remove them here,
    # as under uvicorn, where the root logger has none.
    monkeypatch.setattr(logging.getLogger(), "handlers", [])
    ensure_app_log_handler()
    ensure_app_log_handler()  # idempotent
    assert len(app_logger.handlers) == 1
    assert app_logger.level == logging.INFO


def test_a_host_that_configures_logging_keeps_control(app_logger, monkeypatch):
    monkeypatch.setattr(logging.getLogger(), "handlers", [logging.NullHandler()])
    ensure_app_log_handler()
    assert app_logger.handlers == []
