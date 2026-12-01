"""Smoke tests of the chat critical path (L2 ch6): structure and stability,
not answer quality (that is the golden set's job, L5/L16)."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from municipal_assistant.assistant_output import ALLOWED_URGENCY_LEVELS
from municipal_assistant.chat.service import ChatService
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)

pytestmark = pytest.mark.live

MakeService = Callable[..., ChatService]

CONVERSATIONS: list[list[str]] = json.loads(
    (Path(__file__).parent / "smoke_conversations.json").read_text(encoding="utf-8")
)


@pytest.mark.parametrize("messages", CONVERSATIONS)
async def test_multi_turn_conversation_completes(
    make_live_service: MakeService, messages: list[str]
) -> None:
    service = make_live_service()
    for index, message in enumerate(messages):
        reply = await service.reply("smoke", message)
        assert reply.text != "", f"Empty reply to {message!r}"
        # The contract was enforced and validated; the citizen sees prose.
        assert reply.output["urgency_level"] in ALLOWED_URGENCY_LEVELS
        assert not reply.text.lstrip().startswith("{"), "JSON leaked into answer"
        assert not reply.truncated, "Answer cut by MAX_OUTPUT_TOKENS"
        assert reply.turn_index == index
        # The previous turns were actually resent to the model.
        assert reply.stats.turns_in_prompt == index
        assert reply.stats.estimated_input_tokens <= reply.stats.input_budget
    conversation = await service.store.get("smoke")
    assert len(conversation.turns) == len(messages)


async def test_turn_emits_business_and_llm_spans(
    make_live_service: MakeService, span_exporter: InMemorySpanExporter
) -> None:
    span_exporter.clear()
    await make_live_service().reply("smoke-span", "Dove si trova il municipio?")

    spans = span_exporter.get_finished_spans()
    names = [s.name for s in spans]
    assert "chat.turn" in names, f"Spans found: {names}"
    turn = next(s for s in spans if s.name == "chat.turn")
    llm = [s for s in spans if dict(s.attributes or {}).get("openinference.span.kind") == "LLM"]
    assert llm, f"No LLM span; spans found: {names}"
    assert llm[0].parent is not None
    assert llm[0].parent.span_id == turn.context.span_id
    assert int(dict(turn.attributes or {})["chat.llm.input_tokens"]) > 0  # ty: ignore[invalid-argument-type]


async def test_long_history_is_summarised_live(make_live_service: MakeService) -> None:
    # A small window, so that three turns trigger a summary. The instruction zone is the
    # app's default (800): the real prompt must fit it whole (it is never truncated),
    # and it has grown past 400 tokens. History gets what is left, as before:
    # 4400 - 1200 output - 800 instructions = 2400, minus the margin.
    service = make_live_service(
        CONTEXT_WINDOW=4400,
        MAX_OUTPUT_TOKENS=1200,
        SYSTEM_INSTRUCTION_BUDGET=800,
        RETRIEVED_CONTEXT_BUDGET=0,
        SUMMARY_TRIGGER_RATIO=0.05,
        KEEP_RECENT_TURNS=1,
    )
    messages = [
        "Mi chiamo Giulia Rossi e abito in Via Roma 12.",
        "Ho bisogno di rinnovare la carta d'identità.",
        "Ricordami il mio indirizzo.",
    ]
    replies = [await service.reply("smoke-summary", m) for m in messages]

    assert replies[-1].summary == "summarized"
    conversation = await service.store.get("smoke-summary")
    assert conversation.summary is not None and conversation.summary.text
    assert replies[-1].stats.summary_in_prompt
