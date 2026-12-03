"""OpenTelemetry + OpenInference + Phoenix setup: one switch, one trace shape.

Lifecycle: importing this module configures nothing. An entry point
calls `setup_tracing()` before creating any client, and `shutdown_tracing()`
before exit so the batch processor flushes. Without setup, every span of the app
goes to OpenTelemetry's no-op provider and costs nothing.

Who turns it on (docs/tracing.md):
- the evaluation: `--trace`;
- the API: `TRACE_ENABLED=true`, or `municipal-assistant-serve --trace`;
- the acceptance runner: `--trace`.

OpenInference auto-instruments every OpenAI SDK call: `chat.completions.create`
(the agent) and `embeddings.create` (retrieval and ingestion). The app adds business spans on top: `chat.*`,
`agent.*`, the tools, `retrieval.search`, `case_service`, `ingestion.*`.

Privacy: `TRACE_HIDE_PAYLOADS=true` keeps message texts, tool arguments and
results, case records and file names out of the spans; counts, outcomes, ids
and timings stay. Embedding vectors are never exported, and neither is any
token or cookie: a web chat is identified by a hash of its cookie (`hash_id`).
A chat with a letter attached (D-048) runs inside `private_payloads()`: no payload at all,
and no span for its model calls, whose prompts hold the letter.
"""

import hashlib
import threading
from collections import OrderedDict
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from openinference.instrumentation import TraceConfig, suppress_tracing
from openinference.instrumentation.openai import OpenAIInstrumentor
from openinference.semconv.trace import OpenInferenceSpanKindValues, SpanAttributes
from opentelemetry import context, trace
from opentelemetry.context import Context
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.trace import Span, Status, StatusCode

from municipal_assistant.config import Settings

TRACER_NAME = "municipal_assistant"

AttributeValue = str | bool | int | float | list[str] | list[int] | list[float]

_lock = threading.Lock()
_provider: TracerProvider | None = None
_hide_payloads = False
# Set inside `private_payloads()`: this request's payloads are dropped whatever the setting.
_private: ContextVar[bool] = ContextVar("municipal_assistant_private_payloads", default=False)


def setup_tracing(settings: Settings) -> TracerProvider:
    """Export spans to Phoenix and instrument the OpenAI SDK (once per process).

    A second call returns the provider of the first: OpenTelemetry accepts one
    global provider per process, and the instrumentor must not wrap twice.
    """
    global _provider, _hide_payloads
    with _lock:
        if _provider is not None:
            return _provider
        from phoenix.otel import register  # imported here: only tracing needs it

        provider = register(
            project_name=settings.phoenix_project_name,
            endpoint=settings.phoenix_collector_endpoint,
            batch=True,
            auto_instrument=False,
            verbose=False,
        )
        hide = settings.trace_hide_payloads
        OpenAIInstrumentor().instrument(
            tracer_provider=provider,
            config=TraceConfig(
                hide_inputs=hide,
                hide_outputs=hide,
                # 1,024 floats per text, thousands of texts per upload: never useful.
                hide_embedding_vectors=True,
            ),
        )
        _provider, _hide_payloads = provider, hide
        return provider


def shutdown_tracing(provider: TracerProvider) -> None:
    """Flush pending spans to the collector and stop exporting."""
    global _provider
    try:
        provider.force_flush()
    finally:
        provider.shutdown()
        OpenAIInstrumentor().uninstrument()
        with _lock:
            if _provider is provider:
                _provider = None


def get_tracer() -> trace.Tracer:
    return trace.get_tracer(TRACER_NAME)


def payloads_hidden() -> bool:
    """True when TRACE_HIDE_PAYLOADS was set for this process's tracing."""
    return _hide_payloads


def set_kind(span: Span, kind: OpenInferenceSpanKindValues) -> None:
    span.set_attribute(SpanAttributes.OPENINFERENCE_SPAN_KIND, kind.value)


def set_chain_kind(span: Span) -> None:
    set_kind(span, OpenInferenceSpanKindValues.CHAIN)


def set_attributes(span: Span, attributes: Mapping[str, AttributeValue | None]) -> None:
    """Set attributes, skipping unknown (None) values instead of exporting 'None'."""
    span.set_attributes({k: v for k, v in attributes.items() if v is not None})


def set_payload(span: Span, key: str, value: str | None) -> None:
    """A text that may carry personal data: dropped when TRACE_HIDE_PAYLOADS is set, and
    inside `private_payloads()`."""
    if value is not None and not _hide_payloads and not _private.get() and span.is_recording():
        span.set_attribute(key, value)


@contextmanager
def private_payloads() -> Generator[None]:
    """Keep this block's texts out of every span: a letter is never stored (D-048).

    `set_payload` drops its texts, and OpenInference does not trace the model and embedding
    calls (their prompts would carry the letter). The app's own spans stay, with counts,
    outcomes and timings. Context-local: other requests are not affected.
    """
    token = _private.set(True)
    try:
        with suppress_tracing():
            yield
    finally:
        _private.reset(token)


def record_error(span: Span, exc: BaseException, kind: str) -> None:
    span.record_exception(exc)
    span.set_attribute("error.kind", kind)
    span.set_status(Status(StatusCode.ERROR, f"{kind}: {exc}"))


def mark_failed(span: Span, kind: str, description: str = "") -> None:
    """A handled failure (no exception): red in Phoenix, with a stable kind."""
    span.set_attribute("error.kind", kind)
    span.set_status(Status(StatusCode.ERROR, description or kind))


def hash_id(value: str) -> str:
    """A stable, non-reversible id for a secret identifier (the chat cookie).

    The `chat_id` cookie is a capability: whoever holds it continues that chat
    and can confirm its pending proposal. It never goes into a span; its hash
    groups the chat's turns in Phoenix's Sessions view.
    """
    return "chat-" + hashlib.sha256(value.encode()).hexdigest()[:16]


def trace_id_of(span: Span) -> str | None:
    """The span's trace id as 32 hex digits, or None when nothing is exported."""
    span_context = span.get_span_context()
    if not span_context.is_valid or not span.is_recording():
        return None
    return format(span_context.trace_id, "032x")


def has_remote_parent(ctx: Context) -> bool:
    """True when `ctx` (from a `traceparent` header) names a valid parent span."""
    return trace.get_current_span(ctx).get_span_context().is_valid


# ---------------------------------------------------------------- web conversations


@dataclass
class _Conversation:
    parent: Context  # the anchor, as the parent of every turn
    messages: int = 0
    ok: int = 0
    failed: list[tuple[int, str]] = field(default_factory=list)


class ConversationAnchors:
    """One `chat.conversation` trace per web chat.

    The web API serves one turn per request, so no context manager can span a
    conversation. Instead, the first turn of a chat
    starts the anchor span and ends it at once (a span reaches Phoenix only
    once ended), and every later turn of that chat is started as its child:

        chat.conversation            (anchor; child of the caller's traceparent, if any)
        ├─ chat.turn #1
        ├─ chat.turn #2 ...
        └─ chat.conversation.end     (on "New chat": counters, ERROR if a turn failed)

    In memory and bounded like `ChatSessions`: after a restart, or once evicted,
    a chat continues in a new trace (its `session.id` stays the same).
    """

    def __init__(self, max_conversations: int = 5_000) -> None:
        self._max = max_conversations
        self._conversations: OrderedDict[str, _Conversation] = OrderedDict()
        self._lock = threading.Lock()

    def start_turn(
        self,
        session_id: str,
        remote_parent: Context | None = None,
        attributes: Mapping[str, AttributeValue | None] | None = None,
    ) -> tuple[Context, int]:
        """The parent context of this chat's next turn, and the turn's number."""
        with self._lock:
            conversation = self._conversations.get(session_id)
            if conversation is None:
                parent = remote_parent if remote_parent is not None else Context()
                root = get_tracer().start_span("chat.conversation", context=parent)
                set_chain_kind(root)
                set_attributes(root, {SpanAttributes.SESSION_ID: session_id, **(attributes or {})})
                root.end()
                if not root.get_span_context().is_valid:  # tracing is off: keep nothing
                    return Context(), 1
                conversation = _Conversation(trace.set_span_in_context(root, Context()))
                self._conversations[session_id] = conversation
                while len(self._conversations) > self._max:
                    self._conversations.popitem(last=False)
            else:
                self._conversations.move_to_end(session_id)
            conversation.messages += 1
            return conversation.parent, conversation.messages

    def finish_turn(self, session_id: str, number: int, failed_kind: str | None) -> None:
        with self._lock:
            conversation = self._conversations.get(session_id)
            if conversation is None:
                return
            if failed_kind is None:
                conversation.ok += 1
            else:
                conversation.failed.append((number, failed_kind))

    def end(self, session_id: str) -> None:
        """Close the chat's trace with its counters (the user started a new chat)."""
        with self._lock:
            conversation = self._conversations.pop(session_id, None)
        if conversation is None:
            return
        token = context.attach(conversation.parent)
        try:
            with get_tracer().start_as_current_span("chat.conversation.end") as span:
                set_chain_kind(span)
                set_attributes(
                    span,
                    {
                        SpanAttributes.SESSION_ID: session_id,
                        "conversation.messages": conversation.messages,
                        "conversation.turns_ok": conversation.ok,
                        "conversation.turns_failed": len(conversation.failed),
                    },
                )
                for number, kind in conversation.failed:
                    span.add_event("turn.failed", {"message_number": number, "error.kind": kind})
                failed = [n for n, _ in conversation.failed]
                if failed:
                    span.set_attribute("conversation.failed_messages", failed)
                    summary = f"{len(failed)} of {conversation.messages} turns failed"
                    span.set_status(Status(StatusCode.ERROR, summary))
        finally:
            context.detach(token)

    def __len__(self) -> int:
        return len(self._conversations)
