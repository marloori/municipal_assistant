"""The web chat's trace (docs/tracing.md): one trace per chat, its turns, the agent's
phases, tools, retrieval, the case service and the confirm flow.

Spans go to an in-memory exporter: nothing leaves the process and Phoenix is not needed.
The app, the scripted model and the dummy case service are the ones of test_chat_api.
"""

import json
from typing import Any

import pytest
from municipal_assistant import tracing
from municipal_assistant.agent.prompt import AgentPrompts
from municipal_assistant.ingestion.letter import Letter
from opentelemetry import trace
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode
from test_chat_api import NEW_CASE, TOKEN, World, answers, says, uses


@pytest.fixture(scope="module")
def exporter() -> InMemorySpanExporter:
    """An in-memory exporter on the process's tracer provider (installed once)."""
    provider = trace.get_tracer_provider()
    if not isinstance(provider, TracerProvider):
        provider = TracerProvider()
        trace.set_tracer_provider(provider)
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return exporter


@pytest.fixture
def spans(exporter: InMemorySpanExporter):
    exporter.clear()

    def finished(name: str | None = None) -> list[ReadableSpan]:
        found = list(exporter.get_finished_spans())
        return [s for s in found if name is None or s.name == name]

    return finished


def one(spans, name: str) -> ReadableSpan:
    found = spans(name)
    assert len(found) == 1, [s.name for s in spans()]
    return found[0]


def attrs(span: ReadableSpan) -> dict[str, Any]:
    return dict(span.attributes or {})


def parent_id(span: ReadableSpan) -> int:
    assert span.parent is not None, span.name
    return span.parent.span_id


def parent_of(span: ReadableSpan, spans) -> ReadableSpan:
    assert span.parent is not None
    return next(s for s in spans() if s.context.span_id == parent_id(span))


def all_attribute_values(spans) -> str:
    return json.dumps([list((s.attributes or {}).values()) for s in spans()], default=str)


def limit_model_calls(world: World, calls: int) -> None:
    agent = world.services.agent
    assert agent is not None
    agent._max_iterations = calls


def search_turn(question: str = "Who is responsible for the water supply?") -> list:
    return [
        uses("search_policies", query="domestic water supply"),
        says("Done."),
        answers("answered", "The Directorate is responsible.", "S1"),
    ]


def test_a_web_chat_is_one_trace_with_one_turn_per_message(tmp_path, spans):
    world = World(tmp_path, *search_turn(), *search_turn())
    first = world.app.post("/chat", json={"message": "Who is responsible?"})
    second = world.app.post("/chat", json={"message": "And for the boiler?"})

    anchor = one(spans, "chat.conversation")
    turns = sorted(spans("chat.turn"), key=lambda s: attrs(s)["chat.message_number"])
    assert [attrs(t)["chat.message_number"] for t in turns] == [1, 2]
    for turn, response in zip(turns, (first, second), strict=True):
        assert parent_id(turn) == anchor.context.span_id
        assert turn.context.trace_id == anchor.context.trace_id
        assert response.headers["X-Trace-Id"] == format(anchor.context.trace_id, "032x")
        assert attrs(turn)["chat.path"] == "agent"
        assert attrs(turn)["chat.outcome"] == "answered"
        assert attrs(turn)["request.id"] == response.headers["X-Request-ID"]
    assert anchor.parent is None  # no traceparent: the chat is a root


def test_the_turn_tree_holds_the_phases_the_tool_and_the_retrieval(tmp_path, spans):
    world = World(tmp_path, *search_turn())
    world.say("Who is responsible for the water supply?")

    run = one(spans, "agent.run")
    tools_phase, answer_phase = one(spans, "agent.tools_phase"), one(spans, "agent.answer_phase")
    tool = one(spans, "search_policies")
    retrieval = one(spans, "retrieval.search")
    assert parent_of(run, spans).name == "chat.turn"
    assert parent_id(tools_phase) == run.context.span_id
    assert parent_id(answer_phase) == run.context.span_id
    assert parent_id(tool) == tools_phase.context.span_id
    assert parent_id(retrieval) == tool.context.span_id

    assert attrs(tool)["openinference.span.kind"] == "TOOL"
    assert attrs(tool)["tool.outcome"] == "ok"
    assert attrs(retrieval)["openinference.span.kind"] == "RETRIEVER"
    assert attrs(retrieval)["retrieval.status"] == "ok"
    assert attrs(retrieval)["retrieval.documents.0.document.id"] == "c1"
    assert json.loads(attrs(retrieval)["retrieval.documents.0.document.metadata"]) == {
        "label": "S1",
        "document_id": "doc-repairs",
        "title": "Public housing repairs - responsibilities",
        "page": 1,
        "section": "",
    }
    assert attrs(run)["agent.outcome"] == "answered"
    assert attrs(run)["agent.model_calls"] == 3
    # The prompt files that answered, by label and content hash (D-038), never their text.
    latest = AgentPrompts.load()  # an Agent without `prompts` uses the latest files
    assert attrs(run)["agent.prompt.agent_system"] == latest.system.label
    assert attrs(run)["agent.prompt.agent_system.hash"] == latest.system.version
    assert len(attrs(run)["agent.prompt.agent_final_no_passages.hash"]) == 12
    assert list(attrs(run)["agent.tools_called"]) == ["search_policies"]
    assert attrs(answer_phase)["answer.status"] == "answered"
    assert list(attrs(answer_phase)["answer.cited_ids"]) == ["S1"]


def test_the_cookie_and_the_token_never_reach_a_span(tmp_path, spans):
    world = World(tmp_path, NEW_CASE, says("Prepared."))
    world.say("Please open a new repair case for the stairwell light.")
    world.say("confirm")
    cookie = world.app.cookies.get("chat_id")
    assert cookie

    exported = all_attribute_values(spans)
    assert cookie not in exported and TOKEN not in exported
    turn = spans("chat.turn")[0]
    assert attrs(turn)["session.id"] == tracing.hash_id(cookie)


def test_a_confirmed_write_shows_the_confirm_flow_and_the_case_service(tmp_path, spans):
    world = World(tmp_path, NEW_CASE, says("Prepared."))
    world.say("Please open a new repair case for the stairwell light.")
    saved = world.say("confirm")

    confirm = one(spans, "chat.confirm")
    assert attrs(confirm)["confirm.decision"] == "confirm"
    assert attrs(confirm)["confirm.outcome"] == "saved"
    assert attrs(confirm)["confirm.write_id"] == saved["write_result"]["id"]
    assert attrs(parent_of(confirm, spans))["chat.path"] == "confirm"
    calls = [s for s in spans() if s.name.startswith("case_service ")]
    under_confirm = [s for s in calls if parent_id(s) == confirm.context.span_id]
    assert [s.name for s in under_confirm] == [
        "case_service GET /cases",
        "case_service POST /cases",
    ]
    assert attrs(under_confirm[1])["http.response.status_code"] == 201
    proposal_turn = next(s for s in spans("chat.turn") if attrs(s)["chat.message_number"] == 1)
    assert attrs(proposal_turn)["chat.proposal"] == "case"
    assert attrs(one(spans, "propose_case"))["tool.outcome"] == "proposed"


def test_a_stopped_turn_is_red_where_it_stopped(tmp_path, spans):
    world = World(tmp_path, *[uses("list_cases") for _ in range(7)])
    limit_model_calls(world, 2)
    reply = world.say("List every case, again and again.")
    assert "could not finish" in reply["reply"]

    phase = one(spans, "agent.tools_phase")
    assert phase.status.status_code == StatusCode.ERROR
    assert attrs(phase)["error.kind"] == "stopped:iterations"
    assert one(spans, "agent.run").status.status_code == StatusCode.ERROR
    turn = one(spans, "chat.turn")
    assert turn.status.status_code == StatusCode.ERROR
    assert attrs(turn)["chat.outcome"] == "stopped:iterations"


def test_new_chat_closes_the_trace_with_its_counters(tmp_path, spans):
    world = World(
        tmp_path,
        *search_turn(),
        *[uses("list_cases") for _ in range(3)],
    )
    world.say("Who is responsible?")
    limit_model_calls(world, 2)
    world.say("List the cases.")
    assert world.app.post("/api/chat/reset").status_code == 204

    end = one(spans, "chat.conversation.end")
    assert parent_id(end) == one(spans, "chat.conversation").context.span_id
    assert attrs(end)["conversation.messages"] == 2
    assert attrs(end)["conversation.turns_ok"] == 1
    assert attrs(end)["conversation.turns_failed"] == 1
    assert list(attrs(end)["conversation.failed_messages"]) == [2]
    assert end.status.status_code == StatusCode.ERROR


def test_a_case_service_outage_is_red_on_the_tool_and_the_call(tmp_path, spans):
    world = World(tmp_path)
    reference = world.references()[0]
    world.dummy.post(
        "/_test/outage", json={"mode": "unavailable"}, headers={"Authorization": f"Bearer {TOKEN}"}
    )
    world.model.steps = [
        uses("get_case", case_reference=reference),
        says("Done."),
        answers("cannot_verify", "The case service is unavailable."),
    ]
    spans_before = len(spans())
    world.say(f"What is the status of case {reference}?")
    assert len(spans()) > spans_before

    tool = one(spans, "get_case")
    assert attrs(tool)["tool.outcome"] == "unavailable"
    assert attrs(tool)["case.reference"] == reference
    assert tool.status.status_code == StatusCode.ERROR
    attempts = [s for s in spans() if s.name == "case_service GET /cases/{case_reference}"]
    assert len(attempts) == 2  # a read is retried once
    assert all(attrs(s)["http.response.status_code"] == 503 for s in attempts)
    assert all(attrs(s)["error.kind"] == "case_service:unavailable" for s in attempts)


def test_a_traceparent_places_the_chat_under_the_callers_span(tmp_path, spans):
    world = World(tmp_path, *search_turn())
    caller = trace.get_tracer("test").start_span("acceptance.case AT-01")
    trace_id, span_id = caller.get_span_context().trace_id, caller.get_span_context().span_id
    header = f"00-{trace_id:032x}-{span_id:016x}-01"
    world.app.post(
        "/chat", json={"message": "Who is responsible?"}, headers={"traceparent": header}
    )
    caller.end()

    anchor = one(spans, "chat.conversation")
    assert anchor.context.trace_id == trace_id
    assert parent_id(anchor) == span_id


def test_hidden_payloads_keep_texts_and_user_out(tmp_path, spans, monkeypatch):
    monkeypatch.setattr(tracing, "_hide_payloads", True)
    world = World(tmp_path, *search_turn())
    world.say("My name is Zebulon Quarrie and my flat floods.")

    exported = all_attribute_values(spans)
    assert "Zebulon" not in exported  # the message
    assert "The Directorate is responsible." not in exported  # the reply
    # Policy passages are public documents: they stay, so retrieval can still be inspected.
    assert "retrieval.documents.0.document.content" in attrs(one(spans, "retrieval.search"))
    assert "input.value" not in attrs(one(spans, "chat.turn"))
    assert "tool.parameters" not in attrs(one(spans, "search_policies"))
    assert attrs(one(spans, "agent.run"))["agent.outcome"] == "answered"  # metrics stay


def test_a_chat_with_a_letter_keeps_every_text_out(tmp_path, spans):
    """Payloads are on, but a letter chat's texts never reach a span (D-048)."""
    world = World(tmp_path, says("From the letter."), answers("answered", "Pay 1,240 euros."))
    chat_id, _ = world.services.chat_sessions.resolve(None)
    world.app.cookies.set("chat_id", chat_id)
    world.services.chat_sessions.attach_letter(chat_id, Letter("Bill of 1,240 euros.", pages=1))
    world.say("Zebulon asks how much he must pay.")

    exported = all_attribute_values(spans)
    assert "Zebulon" not in exported and "1,240" not in exported
    assert "input.value" not in attrs(one(spans, "chat.turn"))
    assert attrs(one(spans, "agent.run"))["agent.letter"] is True  # metrics stay
    assert attrs(one(spans, "chat.turn"))["chat.letter"] is True


def test_without_tracing_nothing_is_kept_per_chat(monkeypatch):
    # A process without tracing has OpenTelemetry's no-op tracer: its spans are invalid.
    monkeypatch.setattr(tracing, "get_tracer", trace.NoOpTracer)
    anchors = tracing.ConversationAnchors()
    parent, number = anchors.start_turn("chat-x")
    assert number == 1 and len(anchors) == 0
    assert not trace.get_current_span(parent).get_span_context().is_valid
