"""Live checks against OpenRouter. Paid and opt-in:

    uv run pytest tests/smoke -m live

They read OPENAI_API_KEY and the rest of the configuration from `.env`.
"""

from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

import pytest
from municipal_assistant.chat.service import ChatService
from municipal_assistant.config import Settings
from municipal_assistant.llm.client import LLMClient
from openinference.instrumentation.openai import OpenAIInstrumentor
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from pydantic import ValidationError


def live_settings(**overrides: Any) -> Settings:
    try:
        return Settings(**overrides)
    except ValidationError as exc:
        # Fail (not skip): a silently skipped smoke test hides a broken setup.
        pytest.fail(
            "Live tests need a valid configuration: copy .env.example to .env "
            f"and set OPENAI_API_KEY.\n{exc}",
            pytrace=False,
        )


@pytest.fixture
async def llm_client() -> AsyncIterator[LLMClient]:
    client = LLMClient(live_settings())
    yield client
    await client.aclose()


@pytest.fixture
async def make_live_service() -> AsyncIterator[Callable[..., ChatService]]:
    services: list[ChatService] = []

    def build(**overrides: Any) -> ChatService:
        service = ChatService.from_settings(live_settings(**overrides))
        services.append(service)
        return service

    yield build
    for service in services:
        await service.aclose()


@pytest.fixture(scope="package", autouse=True)
def span_exporter() -> Iterator[InMemorySpanExporter]:
    """Collect spans in memory for the tests of this folder (L2 ch6).

    Phoenix does not need to be running: this checks that spans are created,
    not that they reach a collector. The OpenAI SDK is instrumented against the
    same provider, so model calls (real or mocked over HTTP) emit LLM spans.

    OpenTelemetry accepts one global provider per process, and the whole suite
    runs in one: reuse the provider another test folder may have installed, as
    the other tracing tests do, and undo the instrumentation afterwards.
    """
    provider = trace.get_tracer_provider()
    if not isinstance(provider, TracerProvider):
        provider = TracerProvider()
        trace.set_tracer_provider(provider)
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    instrumentor = OpenAIInstrumentor()
    instrumented_here = not instrumentor.is_instrumented_by_opentelemetry
    if instrumented_here:
        instrumentor.instrument(tracer_provider=provider)
    yield exporter
    if instrumented_here:
        instrumentor.uninstrument()
    exporter.shutdown()  # later tests' spans are no longer collected
