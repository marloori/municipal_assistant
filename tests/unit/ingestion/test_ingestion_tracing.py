"""The upload's trace (docs/tracing.md): `ingestion.document` with one span per stage."""

from typing import Any

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode
from test_documents_api import make_client, policy_pdf, upload

STAGES = ["ingestion.extract", "ingestion.chunk", "ingestion.embed", "ingestion.index"]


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


def test_an_upload_is_one_trace_with_a_span_per_stage(tmp_path, exporter):
    exporter.clear()
    response = upload(make_client(tmp_path), policy_pdf())
    assert response.status_code == 201
    body = response.json()

    spans = {s.name: s for s in exporter.get_finished_spans()}
    root = spans["ingestion.document"]
    assert root.parent is None
    assert response.headers["X-Trace-Id"] == format(root.context.trace_id, "032x")
    assert attrs(root)["request.id"] == response.headers["X-Request-ID"]
    assert attrs(root)["document.id"] == body["document_id"]
    assert attrs(root)["document.status"] == "ready"
    assert attrs(root)["document.chunks"] == body["chunks"]
    assert attrs(root)["document.file_name"] == "repairs.pdf"
    for stage in STAGES:
        assert parent_id(spans[stage]) == root.context.span_id, stage
    assert attrs(spans["ingestion.extract"])["audit.status"] in ("clean", "warnings")
    assert attrs(spans["ingestion.chunk"])["chunk.count"] == body["chunks"]
    assert attrs(spans["ingestion.index"])["index.points"] == body["chunks"]


def test_a_refused_upload_is_red(tmp_path, exporter):
    exporter.clear()
    assert upload(make_client(tmp_path), b"hello").status_code == 422
    root = next(s for s in exporter.get_finished_spans() if s.name == "ingestion.document")
    assert root.status.status_code == StatusCode.ERROR


def test_an_upload_over_the_time_limit_is_red_on_its_stage(tmp_path, exporter):
    exporter.clear()
    response = upload(make_client(tmp_path, ingest_max_s=1e-9), policy_pdf())
    assert response.status_code == 422
    failed = [s for s in exporter.get_finished_spans() if s.status.status_code == StatusCode.ERROR]
    names = {s.name for s in failed}
    assert "ingestion.document" in names
    assert names & set(STAGES), names  # the stage that ran out of time
