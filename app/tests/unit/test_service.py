from collections.abc import Callable

import httpx2 as httpx  # the transport openai>=3 is built on (as in L19)
import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)

from municipal_assistant.chat.history import SUMMARY_PREFIX
from municipal_assistant.chat.service import ChatError, ChatService
from tests.unit.fakes import FakeOpenRouter, response_json

MakeService = Callable[..., ChatService]

# Small budgets so the WordCounter (1 token/word) hits the limits quickly.
# The system prompt is ~141 words.
SMALL = {
    "CONTEXT_WINDOW": 1000,
    "MAX_OUTPUT_TOKENS": 100,
    "CONTEXT_MARGIN": 0,
    "SYSTEM_INSTRUCTION_BUDGET": 200,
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
        **SMALL | {"CONTEXT_WINDOW": 420},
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
        **SMALL | {"CONTEXT_WINDOW": 420}, HISTORY_STRATEGY="truncate"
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


async def test_truncated_answer_is_flagged(
    make_service: MakeService, fake_api: FakeOpenRouter
) -> None:
    fake_api.responder = lambda body: httpx.Response(
        200,
        json=response_json(
            "Partial",
            body["model"],
            status="incomplete",
            incomplete_reason="max_output_tokens",
        ),
    )
    reply = await make_service().reply("s", "hello")
    assert reply.truncated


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
