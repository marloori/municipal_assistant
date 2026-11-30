"""Tracing of the web API's requests: chat turns and uploads (docs/tracing.md).

A web chat gets the same trace as a terminal chat: one `chat.conversation` per chat,
with one `chat.turn` per message (`ConversationAnchors`). The turn holds either the
confirm flow (`chat.confirm`) or the agent (`agent.run`), and answers with an
`X-Trace-Id` header, so a turn can be found in Phoenix from the browser's network tab
or from the acceptance report.

A client that traces (the acceptance runner with `--trace`) sends a W3C `traceparent`
header. A new chat's anchor and an upload's `ingestion.document` start under that
parent, so a whole acceptance case reads as one trace. Without the header, both are
roots. The header only places spans in a trace: it grants nothing.

Identity in spans: the chat is `session.id` = a hash of its cookie, never the cookie;
the signed-in user is `user.id` (unless TRACE_HIDE_PAYLOADS) and `chat.role`.
"""

from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass

from fastapi import Request, Response
from openinference.instrumentation import using_session, using_user
from openinference.semconv.trace import SpanAttributes
from opentelemetry.context import Context
from opentelemetry.propagate import extract
from opentelemetry.trace import Span

from municipal_assistant.db.users import User
from municipal_assistant.tracing import (
    AttributeValue,
    ConversationAnchors,
    get_tracer,
    has_remote_parent,
    hash_id,
    mark_failed,
    payloads_hidden,
    set_attributes,
    set_chain_kind,
    set_payload,
    trace_id_of,
)

TRACE_HEADER = "X-Trace-Id"


def remote_parent(request: Request) -> Context | None:
    """The caller's span from its `traceparent` header, or None (start a root)."""
    ctx = extract(dict(request.headers))
    return ctx if has_remote_parent(ctx) else None


def conversations(request: Request) -> ConversationAnchors:
    return request.app.state.conversations


def add_trace_header(response: Response, span: Span) -> None:
    trace_id = trace_id_of(span)
    if trace_id is not None:
        response.headers[TRACE_HEADER] = trace_id


@dataclass
class TurnTrace:
    """Filled by the endpoint once it knows how the turn ended."""

    span: Span
    failed_kind: str | None = None

    def finish(
        self,
        *,
        path: str,
        outcome: str,
        reply: str,
        failed: bool,
        attributes: dict[str, AttributeValue | None] | None = None,
    ) -> None:
        set_attributes(
            self.span, {"chat.path": path, "chat.outcome": outcome, **(attributes or {})}
        )
        set_payload(self.span, SpanAttributes.OUTPUT_VALUE, reply)
        if failed:
            self.failed_kind = outcome
            mark_failed(self.span, outcome)


@contextmanager
def traced_turn(
    request: Request, response: Response, chat_id: str, user: User | None, message: str
) -> Generator[TurnTrace]:
    """One `chat.turn` span, the child of its chat's `chat.conversation` anchor."""
    anchors = conversations(request)
    session_id = hash_id(chat_id)
    role = user.role if user else "anonymous"
    parent, number = anchors.start_turn(
        session_id, remote_parent(request), {"chat.role": role, "chat.channel": "web"}
    )
    user_id = user.username if user and not payloads_hidden() else None
    with ExitStack() as stack:
        stack.enter_context(using_session(session_id))
        if user_id:
            stack.enter_context(using_user(user_id))
        span = stack.enter_context(get_tracer().start_as_current_span("chat.turn", context=parent))
        set_chain_kind(span)
        set_attributes(
            span,
            {
                SpanAttributes.SESSION_ID: session_id,
                SpanAttributes.USER_ID: user_id,
                "chat.role": role,
                "chat.message_number": number,
                "request.id": getattr(request.state, "request_id", None),
            },
        )
        set_payload(span, SpanAttributes.INPUT_VALUE, message)
        turn = TurnTrace(span)
        try:
            yield turn
        except Exception as error:
            span.set_attribute("error.kind", type(error).__name__)
            anchors.finish_turn(session_id, number, type(error).__name__)
            raise
        anchors.finish_turn(session_id, number, turn.failed_kind)
        add_trace_header(response, span)


def end_conversation(request: Request, chat_id: str) -> None:
    """Close the chat's trace (New chat): `chat.conversation.end` with its counters."""
    conversations(request).end(hash_id(chat_id))


@contextmanager
def traced_upload(request: Request, response: Response, size_bytes: int) -> Generator[Span]:
    """`ingestion.document`: the root of an upload (or the caller's child)."""
    parent = remote_parent(request) or Context()
    with get_tracer().start_as_current_span("ingestion.document", context=parent) as span:
        set_chain_kind(span)
        set_attributes(
            span,
            {
                "request.id": getattr(request.state, "request_id", None),
                "document.size_bytes": size_bytes,
            },
        )
        try:
            yield span
        finally:
            add_trace_header(response, span)
