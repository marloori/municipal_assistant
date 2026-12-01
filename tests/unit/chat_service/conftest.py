"""Fixtures of the terminal chat's tests (`ChatService`, `LLMClient`, its evaluation)."""

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from municipal_assistant.chat.service import ChatService
from municipal_assistant.llm.client import LLMClient
from openinference.instrumentation.openai import OpenAIInstrumentor
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)

from .fakes import FakeOpenRouter, WordCounter, make_settings


@pytest.fixture
def fake_api() -> FakeOpenRouter:
    return FakeOpenRouter()


@pytest.fixture
def make_service(fake_api: FakeOpenRouter) -> Callable[..., ChatService]:
    def build(**overrides: Any) -> ChatService:
        settings = make_settings(**overrides)
        return ChatService(
            settings=settings,
            llm=LLMClient(settings, client=fake_api.client()),
            counter=WordCounter(),
        )

    return build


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
