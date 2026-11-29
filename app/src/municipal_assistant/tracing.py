"""OpenTelemetry + OpenInference + Phoenix setup (L2 ch5), enabled by `--trace`.

Lifecycle follows L19: importing this module configures nothing. The entry point
calls `setup_tracing()` before creating any client, and `shutdown_tracing()`
before exit so the batch processor flushes. Without setup, the manual spans in
`chat/` go to OpenTelemetry's no-op provider and cost nothing.

OpenInference auto-instruments every `responses.create` call (prompt, answer,
model, token counts, latency). The chat layer adds business spans on top:
`chat.turn` (parent of the LLM call), `chat.assemble_context` and
`chat.summarize_history`.
"""

from collections.abc import Mapping

from openinference.instrumentation import TraceConfig
from openinference.instrumentation.openai import OpenAIInstrumentor
from openinference.semconv.trace import OpenInferenceSpanKindValues, SpanAttributes
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.trace import Span, Status, StatusCode

from municipal_assistant.config import Settings

TRACER_NAME = "municipal_assistant"

AttributeValue = str | bool | int | float


def setup_tracing(settings: Settings) -> TracerProvider:
    """Export spans to Phoenix and instrument the OpenAI SDK."""
    from phoenix.otel import register  # imported here: only `--trace` needs it

    provider = register(
        project_name=settings.phoenix_project_name,
        endpoint=settings.phoenix_collector_endpoint,
        batch=True,
        auto_instrument=False,
    )
    hide = settings.trace_hide_payloads
    OpenAIInstrumentor().instrument(
        tracer_provider=provider,
        config=TraceConfig(hide_inputs=hide, hide_outputs=hide),
    )
    return provider


def shutdown_tracing(provider: TracerProvider) -> None:
    """Flush pending spans to the collector and stop exporting."""
    try:
        provider.force_flush()
    finally:
        provider.shutdown()
        OpenAIInstrumentor().uninstrument()


def get_tracer() -> trace.Tracer:
    return trace.get_tracer(TRACER_NAME)


def set_chain_kind(span: Span) -> None:
    span.set_attribute(
        SpanAttributes.OPENINFERENCE_SPAN_KIND,
        OpenInferenceSpanKindValues.CHAIN.value,
    )


def set_attributes(span: Span, attributes: Mapping[str, AttributeValue | None]) -> None:
    """Set attributes, skipping unknown (None) values instead of exporting 'None'."""
    span.set_attributes({k: v for k, v in attributes.items() if v is not None})


def record_error(span: Span, exc: BaseException, kind: str) -> None:
    span.record_exception(exc)
    span.set_attribute("error.kind", kind)
    span.set_status(Status(StatusCode.ERROR, f"{kind}: {exc}"))
