"""Redact secrets from every log record of the process (technical documentation §5, D-024).

`install_log_redaction` wraps the logging record factory, so each record is cleaned
when it is created, before any handler sees it. That covers uvicorn's handlers, the
libraries' loggers, Lorenzo's chat modules, logging's last-resort handler and any
handler added later. A filter attached to handlers at start-up would miss the last
two.

What is redacted:
- the exact values of the secrets passed in (the `SecretStr` settings), when they are
  at least `MIN_SECRET_LENGTH` characters long, so that a short placeholder such as
  "ollama" does not blank ordinary words;
- common credential shapes, whatever their value: `Bearer` and `Basic` credentials,
  `sk-...` API keys, `password=...` or `"token": "..."` pairs, the password in a URL
  (`scheme://user:password@host`), and `Cookie` and `Set-Cookie` header values.

Tracebacks are formatted, redacted and stored in `exc_text` when the record is
created; `exc_info` is then cleared, so that no handler can read the raw exception.

Limits: only `logging` is covered. Text written with `print` and spans exported by
OpenTelemetry are not; for traces, see `TRACE_HIDE_PAYLOADS`.

The same record factory also stamps each record with the id of the HTTP request being
handled (`log_context`, D-040). The two jobs stay separate functions; they share the
factory because it is the one hook that sees every record.
"""

import logging
import re
import threading
import traceback
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from pydantic import BaseModel, SecretStr

from municipal_assistant.log_context import AppLogFormatter, add_request_id

REDACTED = "[REDACTED]"
MIN_SECRET_LENGTH = 8

# Key names whose value is a credential, also as the end of a longer name
# (postgres_password, OPENAI_API_KEY). "tokens" does not match: a count, not a secret.
_KEY = r"\b([A-Za-z0-9_]*?(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key))"
_SEPARATOR = r"([\"']?\s*[:=]\s*)"
# A credential, not a word: it contains a digit or a punctuation mark of tokens.
_CREDENTIAL = r"(?=[A-Za-z0-9._~+/=-]*[0-9._~+/=-])[A-Za-z0-9._~+/=-]{8,}"

_SHAPES: tuple[tuple[re.Pattern[str], str], ...] = (
    # "Authorization: Bearer abc...", "Basic dXNlcjpwYXNz" (not "basic information")
    (re.compile(r"(?i)\b(bearer|basic)(\s+)" + _CREDENTIAL), r"\1\2" + REDACTED),
    # OpenAI and OpenRouter style keys: sk-..., sk-or-v1-...
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"), REDACTED),
    # "password": "correct horse": a quoted value, up to its closing quote
    (
        re.compile("(?i)" + _KEY + _SEPARATOR + r"([\"'])(?:(?!\3).)*\3"),
        r"\1\2\3" + REDACTED + r"\3",
    ),
    # password=abc, token: abc, api_key=abc: an unquoted value, up to a separator
    (re.compile("(?i)" + _KEY + _SEPARATOR + r"(?![\"'])([^\s,;&}]+)"), r"\1\2" + REDACTED),
    # scheme://user:password@host
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://[^/\s:@]+:)([^@\s/]+)@"), r"\1" + REDACTED + "@"),
    # Cookie and Set-Cookie header values, to the end of the line
    (re.compile(r"(?i)\b((?:set-)?cookie)" + _SEPARATOR + r"([^\r\n]+)"), r"\1\2" + REDACTED),
)


class Redactor:
    """Replaces known secret values and credential shapes with `REDACTED`."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        self.secrets = frozenset(s for s in secrets if len(s) >= MIN_SECRET_LENGTH)
        # Longest first, so that a secret containing another is replaced whole.
        ordered = sorted(self.secrets, key=len, reverse=True)
        self._values = re.compile("|".join(map(re.escape, ordered))) if ordered else None

    def redact(self, text: str) -> str:
        if self._values is not None:
            text = self._values.sub(REDACTED, text)
        for shape, replacement in _SHAPES:
            text = shape.sub(replacement, text)
        return text


def secret_values(settings: BaseModel) -> list[str]:
    """The values of every `SecretStr` field of a settings object (unset ones skipped)."""
    values = []
    for name in type(settings).model_fields:
        value = getattr(settings, name, None)
        if isinstance(value, SecretStr) and value.get_secret_value():
            values.append(value.get_secret_value())
    return values


_lock = threading.Lock()
_active = Redactor()
_previous_factory: Callable[..., logging.LogRecord] | None = None


def install_log_redaction(secrets: Iterable[str] = ()) -> None:
    """Redact every log record created from now on, in the whole process.

    Idempotent: the record factory is wrapped once. Each call adds its secrets to
    the ones already known, so a value is never forgotten once registered.
    """
    global _active, _previous_factory
    with _lock:
        _active = Redactor(_active.secrets | frozenset(secrets))
        if _previous_factory is None:
            _previous_factory = logging.getLogRecordFactory()
            logging.setLogRecordFactory(_redacting_factory)


APP_LOGGER = "municipal_assistant"
_HANDLER_NAME = "municipal_assistant.stderr"


def ensure_app_log_handler(level: int = logging.INFO) -> None:
    """Make the app's own log lines visible when nobody else configured logging.

    Under uvicorn the root logger has no handler, so `municipal_assistant.*` lines at
    INFO (model calls, adjusted answers) were dropped, and warnings went to logging's
    last-resort handler (D-030). This adds one stream handler to the app's logger, once,
    and only when the root logger has none: a host that configures logging (pytest,
    a CLI's `basicConfig`) keeps full control, and nothing is printed twice. Records are
    redacted when created (`install_log_redaction`), whatever handler prints them.

    Each line carries a UTC timestamp and the request id (`AppLogFormatter`, D-040).
    """
    logger = logging.getLogger(APP_LOGGER)
    if logging.getLogger().handlers or any(h.name == _HANDLER_NAME for h in logger.handlers):
        return
    handler = logging.StreamHandler()
    handler.name = _HANDLER_NAME
    handler.setFormatter(AppLogFormatter())
    logger.addHandler(handler)
    logger.setLevel(level)


def uninstall_log_redaction() -> None:
    """Restore the previous record factory and forget the secrets (tests only)."""
    global _active, _previous_factory
    with _lock:
        if _previous_factory is not None:
            logging.setLogRecordFactory(_previous_factory)
        _previous_factory = None
        _active = Redactor()


def _redacting_factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
    factory = _previous_factory or logging.LogRecord
    record = factory(*args, **kwargs)
    add_request_id(record)  # the request being handled, or "-" (log_context, D-040)
    redact_record(record, _active)
    return record


def redact_record(record: logging.LogRecord, redactor: Redactor) -> None:
    """Clean one record in place: message, arguments, traceback and stack."""
    try:
        original = record.getMessage()
    except Exception:  # noqa: BLE001 - a malformed record; logging reports it when formatting
        return
    cleaned = redactor.redact(original)
    if cleaned != original:
        msg = redactor.redact(record.msg) if isinstance(record.msg, str) else record.msg
        args = _redact_args(record.args, redactor)
        if _render(msg, args) == cleaned:
            # Same text, same shape: uvicorn's access formatter unpacks `args` as a tuple.
            record.msg, record.args = msg, args
        else:
            record.msg, record.args = cleaned, None
    if record.exc_info:
        text = "".join(traceback.format_exception(*record.exc_info)).rstrip("\n")
        record.exc_text = redactor.redact(text)
        record.exc_info = None
    if record.stack_info:
        record.stack_info = redactor.redact(record.stack_info)


def _redact_args(args: Any, redactor: Redactor) -> Any:
    if isinstance(args, tuple):
        return tuple(redactor.redact(a) if isinstance(a, str) else a for a in args)
    if isinstance(args, Mapping):
        return {k: redactor.redact(v) if isinstance(v, str) else v for k, v in args.items()}
    return args


def _render(msg: Any, args: Any) -> str | None:
    """The message logging would produce from `msg` and `args`, or None if it fails."""
    try:
        return str(msg) % args if args else str(msg)
    except (TypeError, ValueError, KeyError):
        return None
