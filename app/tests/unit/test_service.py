import json
from collections.abc import Callable

import httpx2 as httpx  # the transport openai>=3 is built on (as in L19)
import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)

from municipal_assistant.assistant_output import ASSISTANT_OUTPUT_SCHEMA
from municipal_assistant.chat.history import SUMMARY_PREFIX
from municipal_assistant.chat.service import ChatError, ChatService
from tests.unit.fakes import FakeOpenRouter, contract_json, response_json

MakeService = Callable[..., ChatService]

# Small budgets so the WordCounter (1 token/word) hits the limits quickly.
# The system prompt is ~314 words; window and instruction zone grow together,
# so the history zone stays at the size these tests were designed around.
SMALL = {
    "CONTEXT_WINDOW": 1200,
    "MAX_OUTPUT_TOKENS": 100,
    "CONTEXT_MARGIN": 0,
    "SYSTEM_INSTRUCTION_BUDGET": 400,
    "RETRIEVED_CONTEXT_BUDGET": 0,
}


def question(i: int) -> str:
    return f"Question number {i} about the registry office"


async def test_history_is_resent_on_the_next_turn(
    make_service: MakeService, fake_api: FakeOpenRouter
) -> None:
    service = make_service()
    first = await service.reply("s1", "Mi chiamo Giulia.")
    second = await service.reply("s1", "Come mi chiamo?")

    assert (first.turn_index, second.turn_index) == (0, 1)
    sent = fake_api.chat_requests[1]["input"]
    assert sent == [
        {"role": "user", "content": "Mi chiamo Giulia."},
        {"role": "assistant", "content": "Answer to: Mi chiamo Giulia."},
        {"role": "user", "content": "Come mi chiamo?"},
    ]
    assert second.stats.turns_in_prompt == 1
    conversation = await service.store.get("s1")
    assert [t.user for t in conversation.turns] == [
        "Mi chiamo Giulia.",
        "Come mi chiamo?",
    ]


async def test_sessions_are_isolated(
    make_service: MakeService, fake_api: FakeOpenRouter
) -> None:
    service = make_service()
    await service.reply("a", "Hello from a")
    await service.reply("b", "Hello from b")
    assert len(fake_api.chat_requests[1]["input"]) == 1


async def test_long_history_is_summarised_and_recent_turns_kept(
    make_service: MakeService, fake_api: FakeOpenRouter
) -> None:
    service = make_service(**SMALL, SUMMARY_TRIGGER_RATIO=0.1, KEEP_RECENT_TURNS=2)
    replies = [await service.reply("s", question(i)) for i in range(6)]

    assert "summarized" in [r.summary for r in replies]
    assert len(fake_api.summary_requests) >= 1
    transcript = fake_api.summary_requests[0]["input"][0]["content"]
    assert "Citizen: " + question(0) in transcript

    conversation = await service.store.get("s")
    assert len(conversation.turns) == 6  # full transcript retained
    assert conversation.summarized_turns >= 2
    assert conversation.summary_log  # audit trail of summaries

    last_input = fake_api.chat_requests[-1]["input"]
    assert last_input[0]["content"].startswith(SUMMARY_PREFIX)
    # The two turns before the current one are verbatim.
    assert {"role": "user", "content": question(4)} in last_input
    assert {"role": "user", "content": question(3)} in last_input
    assert last_input[-1] == {"role": "user", "content": question(5)}


async def test_failed_summary_falls_back_to_truncation(
    make_service: MakeService, fake_api: FakeOpenRouter
) -> None:
    def responder(body: dict) -> httpx.Response:
        if "Summarise" in body["instructions"]:
            return httpx.Response(503, json={"error": {"message": "down"}})
        return FakeOpenRouter.default_responder(body)

    fake_api.responder = responder
    service = make_service(
        **SMALL | {"CONTEXT_WINDOW": 620},
        SUMMARY_TRIGGER_RATIO=0.1,
        KEEP_RECENT_TURNS=1,
    )
    replies = [await service.reply("s", question(i)) for i in range(12)]

    assert "failed" in [r.summary for r in replies]
    assert replies[-1].stats.turns_dropped > 0
    assert (await service.store.get("s")).summary is None


async def test_truncate_strategy_never_calls_the_summariser(
    make_service: MakeService, fake_api: FakeOpenRouter
) -> None:
    service = make_service(
        **SMALL | {"CONTEXT_WINDOW": 620}, HISTORY_STRATEGY="truncate"
    )
    replies = [await service.reply("s", question(i)) for i in range(12)]

    assert fake_api.summary_requests == []
    assert {r.summary for r in replies} == {"disabled"}
    last = replies[-1]
    assert last.stats.turns_dropped > 0
    assert last.stats.estimated_input_tokens <= last.stats.input_budget
    roles = [m["role"] for m in fake_api.chat_requests[-1]["input"]]
    assert roles == ["user", "assistant"] * last.stats.turns_in_prompt + ["user"]


async def test_model_failure_is_reported_and_turn_not_stored(
    make_service: MakeService, fake_api: FakeOpenRouter
) -> None:
    service = make_service()
    await service.reply("s", "first")
    fake_api.responder = lambda body: httpx.Response(
        503, json={"error": {"message": "x"}}
    )

    with pytest.raises(ChatError) as info:
        await service.reply("s", "second")

    assert info.value.kind == "server"
    assert "try again" in info.value.user_message
    assert len((await service.store.get("s")).turns) == 1


async def test_empty_message_is_rejected_without_a_call(
    make_service: MakeService, fake_api: FakeOpenRouter
) -> None:
    with pytest.raises(ChatError) as info:
        await make_service().reply("s", "   ")
    assert info.value.kind == "empty_message"
    assert fake_api.requests == []


async def test_oversized_message_is_rejected(
    make_service: MakeService, fake_api: FakeOpenRouter
) -> None:
    with pytest.raises(ChatError) as info:
        await make_service(**SMALL).reply("s", "word " * 2000)
    assert info.value.kind == "context_overflow"
    assert fake_api.requests == []


async def test_truncated_structured_answer_is_rejected(
    make_service: MakeService,
    fake_api: FakeOpenRouter,
    span_exporter: InMemorySpanExporter,
) -> None:
    # A reply cut by MAX_OUTPUT_TOKENS is broken JSON, so it breaks the contract.
    fake_api.responder = lambda body: httpx.Response(
        200,
        json=response_json(
            '{"answer": "Parti',
            body["model"],
            status="incomplete",
            incomplete_reason="max_output_tokens",
        ),
    )
    service = make_service()
    span_exporter.clear()
    with pytest.raises(ChatError) as info:
        await service.reply("s", "hello")

    assert info.value.kind == "invalid_output"
    assert info.value.raw_output == '{"answer": "Parti'
    assert (await service.store.get("s")).turns == []
    turn = next(s for s in span_exporter.get_finished_spans() if s.name == "chat.turn")
    attrs = dict(turn.attributes or {})
    assert attrs["chat.llm.truncated"] is True
    assert attrs["chat.output.contract_valid"] is False


async def test_reply_enforces_the_output_contract(
    make_service: MakeService, fake_api: FakeOpenRouter
) -> None:
    fake_api.responder = lambda body: httpx.Response(
        200,
        json=response_json(
            contract_json(
                "Gentile Elena, può inviare la ricevuta all'ufficio permessi.",
                person_name="Elena Maric",
                reference_number="CS-4827",
                amount=75.0,
                date="last Tuesday",
            ),
            body["model"],
        ),
    )
    service = make_service()
    reply = await service.reply("s", "My name is Elena Maric, reference CS-4827.")

    # The request carries the strict schema.
    text_format = fake_api.chat_requests[0]["text"]["format"]
    assert text_format["type"] == "json_schema" and text_format["strict"] is True
    assert text_format["schema"] == ASSISTANT_OUTPUT_SCHEMA
    # The citizen sees the natural answer; the structure travels alongside.
    assert reply.text == "Gentile Elena, può inviare la ricevuta all'ufficio permessi."
    assert reply.output["fields"]["reference_number"] == "CS-4827"
    assert reply.output["urgency_level"] == "routine"
    stored = await service.store.get("s")
    assert stored.turns[0].assistant == reply.text  # no JSON in the history


async def test_history_resends_answers_not_json(
    make_service: MakeService, fake_api: FakeOpenRouter
) -> None:
    service = make_service()
    await service.reply("s", "primo")
    await service.reply("s", "secondo")
    previous_assistant = fake_api.chat_requests[1]["input"][1]
    assert previous_assistant == {"role": "assistant", "content": "Answer to: primo"}


@pytest.mark.parametrize(
    "raw",
    [
        "Just plain text, no JSON.",
        json.dumps({"answer": "hi"}),  # missing keys
        contract_json("hi", urgency_level="critical"),  # not an allowed level
        contract_json("   "),  # empty answer
    ],
)
async def test_contract_violations_are_reported_not_stored(
    make_service: MakeService,
    fake_api: FakeOpenRouter,
    span_exporter: InMemorySpanExporter,
    raw: str,
) -> None:
    fake_api.responder = lambda body: httpx.Response(
        200, json=response_json(raw, body["model"])
    )
    service = make_service()
    span_exporter.clear()
    with pytest.raises(ChatError) as info:
        await service.reply("s", "hello")

    assert info.value.kind == "invalid_output"
    assert info.value.contract_errors
    assert "try again" in info.value.user_message
    assert (await service.store.get("s")).turns == []
    turn = next(s for s in span_exporter.get_finished_spans() if s.name == "chat.turn")
    attrs = dict(turn.attributes or {})
    assert attrs["error.kind"] == "invalid_output"
    assert attrs["chat.output.contract_errors"]
    assert attrs["chat.output.raw"] == raw


async def test_contract_attributes_respect_payload_hiding(
    make_service: MakeService,
    fake_api: FakeOpenRouter,
    span_exporter: InMemorySpanExporter,
) -> None:
    fake_api.responder = lambda body: httpx.Response(
        200,
        json=response_json(
            contract_json("Ok.", urgency_level="urgent", person_name="Mario Rossi"),
            body["model"],
        ),
    )
    for hide in (False, True):
        span_exporter.clear()
        await make_service(TRACE_HIDE_PAYLOADS=hide).reply("s", "help")
        turn = next(
            s for s in span_exporter.get_finished_spans() if s.name == "chat.turn"
        )
        attrs = dict(turn.attributes or {})
        assert attrs["chat.output.contract_valid"] is True
        assert attrs["chat.output.urgency_level"] == "urgent"
        assert attrs["chat.output.fields_present"] == ("person_name",)
        # Personal values only when payloads are not hidden.
        assert ("chat.output.fields.person_name" in attrs) is not hide
        assert ("output.value" in attrs) is not hide


async def test_turn_spans_carry_debugging_attributes(
    make_service: MakeService, span_exporter: InMemorySpanExporter
) -> None:
    span_exporter.clear()
    await make_service().reply("session-42", "Orari dell'anagrafe?")

    spans = {s.name: s for s in span_exporter.get_finished_spans()}
    assert {"chat.turn", "chat.assemble_context"} <= spans.keys()
    turn = spans["chat.turn"]
    attrs = dict(turn.attributes or {})
    assert attrs["session.id"] == "session-42"
    assert attrs["openinference.span.kind"] == "CHAIN"
    assert attrs["input.value"] == "Orari dell'anagrafe?"
    assert attrs["chat.llm.requested_model"] == "openai/gpt-5-mini"
    assert attrs["chat.llm.model_mismatch"] is False
    assert attrs["chat.llm.input_tokens"] == 42
    assert attrs["tokens.estimate_error"] == 42 - int(attrs["tokens.local_estimate"])  # ty: ignore[invalid-argument-type]
    assert "context.utilisation_pct" in attrs
    assert len(str(attrs["chat.prompt.version"])) == 12

    # Business span is the parent of assembly and of the auto-instrumented LLM span.
    assemble = spans["chat.assemble_context"]
    assert assemble.parent is not None
    assert assemble.parent.span_id == turn.context.span_id
    llm_spans = [
        s
        for s in span_exporter.get_finished_spans()
        if dict(s.attributes or {}).get("openinference.span.kind") == "LLM"
    ]
    assert llm_spans, "OpenAI call was not instrumented"
    llm_attrs = dict(llm_spans[0].attributes or {})
    assert llm_spans[0].parent is not None
    assert llm_spans[0].parent.span_id == turn.context.span_id
    assert llm_attrs["session.id"] == "session-42"
    assert "llm.prompt_template.version" in llm_attrs
    assert "prompt_version" in str(llm_attrs.get("metadata"))


async def test_payloads_can_be_hidden_from_spans(
    make_service: MakeService, span_exporter: InMemorySpanExporter
) -> None:
    span_exporter.clear()
    await make_service(TRACE_HIDE_PAYLOADS=True).reply("s", "codice fiscale ABC")
    turn = next(s for s in span_exporter.get_finished_spans() if s.name == "chat.turn")
    attrs = dict(turn.attributes or {})
    assert "input.value" not in attrs and "output.value" not in attrs
    assert "context.estimated_input_tokens" in attrs


async def test_failed_turn_span_records_the_error(
    make_service: MakeService,
    fake_api: FakeOpenRouter,
    span_exporter: InMemorySpanExporter,
) -> None:
    fake_api.responder = lambda body: httpx.Response(
        429, json={"error": {"message": "x"}}
    )
    span_exporter.clear()
    with pytest.raises(ChatError):
        await make_service().reply("s", "hello")
    turn = next(s for s in span_exporter.get_finished_spans() if s.name == "chat.turn")
    assert not turn.status.is_ok
    assert dict(turn.attributes or {})["error.kind"] == "rate_limit"


async def test_turns_nest_under_one_conversation_span(
    make_service: MakeService, span_exporter: InMemorySpanExporter
) -> None:
    span_exporter.clear()
    service = make_service()
    with service.conversation("conv-1"):
        for text in ("uno", "due", "tre"):
            await service.reply("conv-1", text)

    spans = span_exporter.get_finished_spans()
    root = next(s for s in spans if s.name == "chat.conversation")
    turns = [s for s in spans if s.name == "chat.turn"]
    assert root.parent is None
    assert len(turns) == 3
    assert {t.context.trace_id for t in turns} == {root.context.trace_id}
    assert all(t.parent and t.parent.span_id == root.context.span_id for t in turns)
    assert [dict(t.attributes or {})["chat.message_number"] for t in turns] == [1, 2, 3]
    assert dict(root.attributes or {})["session.id"] == "conv-1"
    # The root is exported before any turn, so Phoenix shows the tree live.
    assert root.end_time is not None and turns[0].start_time is not None
    assert root.end_time <= turns[0].start_time
    end = next(s for s in spans if s.name == "chat.conversation.end")
    assert end.parent and end.parent.span_id == root.context.span_id
    attrs = dict(end.attributes or {})
    assert (attrs["conversation.messages"], attrs["conversation.turns_ok"]) == (3, 3)
    assert attrs["conversation.turns_failed"] == 0
    assert end.status.is_unset or end.status.is_ok


async def test_failed_turns_are_marked_and_located_in_the_conversation(
    make_service: MakeService,
    fake_api: FakeOpenRouter,
    span_exporter: InMemorySpanExporter,
) -> None:
    span_exporter.clear()
    service = make_service()
    ok = FakeOpenRouter.default_responder
    with service.conversation("conv-2"):
        await service.reply("conv-2", "primo")
        fake_api.responder = lambda body: httpx.Response(
            503, json={"error": {"message": "down"}}
        )
        with pytest.raises(ChatError):
            await service.reply("conv-2", "secondo")
        fake_api.responder = ok
        await service.reply("conv-2", "secondo, riprovo")

    spans = span_exporter.get_finished_spans()
    root = next(s for s in spans if s.name == "chat.conversation")
    turns = sorted(
        (s for s in spans if s.name == "chat.turn"),
        key=lambda s: int(dict(s.attributes or {})["chat.message_number"]),  # ty: ignore[invalid-argument-type]
    )
    assert [t.status.is_ok or t.status.is_unset for t in turns] == [True, False, True]
    failed = dict(turns[1].attributes or {})
    assert failed["error.kind"] == "server"
    # The retry takes the stored position of the failed message.
    assert (
        failed["chat.turn_index"] == dict(turns[2].attributes or {})["chat.turn_index"]
    )

    assert all(t.parent and t.parent.span_id == root.context.span_id for t in turns)
    end = next(s for s in spans if s.name == "chat.conversation.end")
    attrs = dict(end.attributes or {})
    assert attrs["conversation.failed_messages"] == (2,)
    assert (attrs["conversation.messages"], attrs["conversation.turns_ok"]) == (3, 2)
    assert not end.status.is_ok and not end.status.is_unset
    events = [e for e in end.events if e.name == "turn.failed"]
    assert len(events) == 1
    assert dict(events[0].attributes or {}) == {
        "message_number": 2,
        "error.kind": "server",
    }


async def test_without_a_conversation_span_each_turn_is_its_own_trace(
    make_service: MakeService, span_exporter: InMemorySpanExporter
) -> None:
    span_exporter.clear()
    service = make_service()
    await service.reply("solo", "uno")
    await service.reply("solo", "due")
    turns = [s for s in span_exporter.get_finished_spans() if s.name == "chat.turn"]
    assert len({t.context.trace_id for t in turns}) == 2
    assert all(t.parent is None for t in turns)
    assert all(dict(t.attributes or {})["session.id"] == "solo" for t in turns)
