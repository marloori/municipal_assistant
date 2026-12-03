"""The runner's trace (`--trace`, docs/tracing.md): one `acceptance.run`, one span per case,
and a `traceparent` on every request so that the app's spans land in the case's trace."""

from pathlib import Path
from typing import Any

import pytest
from acceptance_fakes import make_fake_app
from dummy_cases.app import create_app as create_dummy
from dummy_cases.config import Settings as DummySettings
from fastapi import Request
from fastapi.testclient import TestClient
from municipal_assistant.acceptance.__main__ import run_suite
from municipal_assistant.acceptance.clients import AppClient, CaseServiceClient, Recorder
from opentelemetry import trace
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode
from pydantic import SecretStr
from test_acceptance_runner import AUTH, CORRECT, TOKEN, write_cases


@pytest.fixture(scope="module")
def exporter() -> InMemorySpanExporter:
    provider = trace.get_tracer_provider()
    if not isinstance(provider, TracerProvider):
        provider = TracerProvider()
        trace.set_tracer_provider(provider)
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return exporter


def attrs(span: ReadableSpan) -> dict[str, Any]:
    return dict(span.attributes or {})


def parent_id(span: ReadableSpan) -> int:
    assert span.parent is not None, span.name
    return span.parent.span_id


def test_a_run_is_one_trace_and_requests_carry_the_case_span(tmp_path: Path, exporter) -> None:
    exporter.clear()
    dummy = create_dummy(
        DummySettings(case_service_token=SecretStr(TOKEN), dummy_cases_reference_start=4000),
        sleep=lambda _seconds: None,
    )
    fake = make_fake_app(TestClient(dummy), CORRECT, AUTH)
    seen: list[tuple[str, str | None]] = []

    @fake.middleware("http")
    async def record_traceparent(request: Request, call_next):
        seen.append((request.url.path, request.headers.get("traceparent")))
        return await call_next(request)

    recorder = Recorder()
    result = run_suite(
        AppClient(lambda: TestClient(fake), recorder),
        CaseServiceClient(TestClient(dummy, headers=AUTH), recorder),
        recorder,
        cases_dir=write_cases(tmp_path),
        corpus_dir=tmp_path / "corpus",
        suite="acceptance",
        only={"TC-02"},
        app_url="fake app",
        case_service_url="dummy",
        model_config="fake",
    )
    assert result.verdict  # the run itself is unchanged by tracing

    spans = {s.name: s for s in exporter.get_finished_spans()}
    run, case, end = (
        spans["acceptance.run"],
        spans["acceptance.case TC-02"],
        spans["acceptance.run.end"],
    )
    assert parent_id(case) == run.context.span_id
    assert parent_id(end) == run.context.span_id
    assert attrs(case)["acceptance.outcome"] == result.cases[0].outcome
    assert attrs(end)["acceptance.verdict"] == result.verdict
    if result.verdict != "GO":
        assert end.status.status_code == StatusCode.ERROR

    chat_headers = [header for path, header in seen if path == "/chat"]
    assert chat_headers, seen
    expected = f"00-{case.context.trace_id:032x}-{case.context.span_id:016x}-"  # then the flags
    assert all(header and header.startswith(expected) for header in chat_headers), seen
    health = [header for path, header in seen if path == "/health"]
    assert health == [None]  # the pre-flight check runs before any case span
