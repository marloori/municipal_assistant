"""Multi-turn chat: load history, manage the context budget, call the model, save.

Per turn (budget recomputed every time, L7 ch5):
1. if history exceeds `SUMMARY_TRIGGER_RATIO` of its zone, fold the older turns
   into a rolling summary, keeping the last `KEEP_RECENT_TURNS` verbatim
   (L7 ch6); if summarising fails, fall back to truncation;
2. assemble the prompt, dropping whole oldest turns if it still does not fit;
3. call the model with the output contract enforced (`assistant_output.py`):
   strict JSON schema at the API, then `validate_assistant_output` in code (L9);
4. on success append the turn and save it. The citizen-facing `answer` is what
   the reply text and the stored history contain; the extracted fields and the
   urgency assessment are returned in `ChatReply.output` and recorded in the trace.

A failed turn (API error or contract violation) is never stored, so history
always holds complete pairs.
"""

from collections.abc import Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Literal

from openinference.instrumentation import (
    using_metadata,
    using_prompt_template,
    using_session,
)
from openinference.semconv.trace import SpanAttributes
from opentelemetry import context, trace
from opentelemetry.trace import Span, Status, StatusCode

from municipal_assistant.assistant_output import (
    ASSISTANT_OUTPUT_FORMAT,
    EXTRACTION_FIELDS,
    AssistantOutput,
    ValidationResult,
    validate_assistant_output,
)
from municipal_assistant.chat.budget import ContextBudget, ContextOverflowError
from municipal_assistant.chat.context import (
    AssembledPrompt,
    ContextStats,
    assemble_prompt,
    history_tokens,
)
from municipal_assistant.chat.history import (
    Conversation,
    ConversationStore,
    ConversationSummary,
    InMemoryConversationStore,
    Turn,
)
from municipal_assistant.config import Settings
from municipal_assistant.llm.client import LLMClient, LLMError, LLMResult
from municipal_assistant.llm.tokens import TiktokenCounter, TokenCounter
from municipal_assistant.prompts.loader import PromptTemplate, load_prompt
from municipal_assistant.tracing import (
    get_tracer,
    record_error,
    set_attributes,
    set_chain_kind,
)

SummaryOutcome = Literal["disabled", "not_needed", "summarized", "failed"]

# User-facing messages per failure kind. TODO: confirm reply language (CLAUDE.md).
_USER_MESSAGES: dict[str, str] = {
    "empty_message": "Please write a question.",
    "context_overflow": "Your message is too long. Please shorten it.",
    "rate_limit": "The service is busy right now. Please try again in a moment.",
    "connection": "The assistant is temporarily unreachable. Please try again later.",
    "timeout": "The assistant is temporarily unreachable. Please try again later.",
    "server": "The assistant is temporarily unreachable. Please try again later.",
    "empty_response": "I could not produce an answer. Please rephrase your question.",
    "invalid_output": "I could not produce a valid answer. Please try again.",
}
_DEFAULT_USER_MESSAGE = (
    "The assistant is not available right now. Please try again later."
)


class ChatError(Exception):
    """A turn failed; `user_message` is safe to show, `kind` is for logs/traces."""

    def __init__(
        self,
        kind: str,
        *,
        raw_output: str | None = None,
        contract_errors: Sequence[str] = (),
        llm: LLMResult | None = None,
    ) -> None:
        self.kind = kind
        self.user_message = _USER_MESSAGES.get(kind, _DEFAULT_USER_MESSAGE)
        # Set for "invalid_output": what the model returned and why it was rejected.
        self.raw_output = raw_output
        self.contract_errors = list(contract_errors)
        # The model call behind a contract violation: its tokens were still paid.
        self.llm = llm
        detail = f" ({'; '.join(self.contract_errors)})" if self.contract_errors else ""
        super().__init__(f"{kind}: {self.user_message}{detail}")


@dataclass
class _ConversationStats:
    """Per-session counters shown on the `chat.conversation` span."""

    messages: int = 0  # every attempt, including failed ones
    ok: int = 0
    failed: list[tuple[int, str]] = field(default_factory=list)  # (number, kind)


@dataclass(frozen=True)
class ChatReply:
    session_id: str
    turn_index: int  # 0-based index of this turn in the conversation
    text: str  # the natural-language answer shown to the citizen
    output: AssistantOutput  # full validated contract: answer, fields, urgency
    truncated: bool  # answer cut by max_output_tokens
    summary: SummaryOutcome
    stats: ContextStats
    llm: LLMResult


class ChatService:
    def __init__(
        self,
        *,
        settings: Settings,
        llm: LLMClient,
        counter: TokenCounter,
        store: ConversationStore | None = None,
        budget: ContextBudget | None = None,
        system_prompt: PromptTemplate | None = None,
        summary_prompt: PromptTemplate | None = None,
    ) -> None:
        self._settings = settings
        self._llm = llm
        self._counter = counter
        self._store: ConversationStore = store or InMemoryConversationStore()
        self._budget = budget or ContextBudget.from_settings(settings)
        self._system = system_prompt or load_prompt("chat_system")
        self._summary_prompt = summary_prompt or load_prompt("summarize_history")
        self._stats: dict[str, _ConversationStats] = {}
        # Instructions are never truncated: fail at startup, not on turn nine.
        system_tokens = counter.count_text(self._system.text)
        if system_tokens > self._budget.system_instruction:
            raise ContextOverflowError(
                f"System prompt '{self._system.name}' uses {system_tokens} tokens, "
                f"over SYSTEM_INSTRUCTION_BUDGET={self._budget.system_instruction}"
            )

    @classmethod
    def from_settings(
        cls, settings: Settings, store: ConversationStore | None = None
    ) -> "ChatService":
        counter = TiktokenCounter(
            settings.tokenizer_encoding, settings.message_overhead_tokens
        )
        return cls(
            settings=settings, llm=LLMClient(settings), counter=counter, store=store
        )

    @property
    def store(self) -> ConversationStore:
        return self._store

    async def aclose(self) -> None:
        await self._llm.aclose()

    @contextmanager
    def conversation(self, session_id: str) -> Generator[Span]:
        """Group every `reply()` inside under one `chat.conversation` trace.

        Trace tree:

            chat.conversation              (anchor, exported immediately)
            ├─ chat.turn #1                (failed turns included, in red)
            │  ├─ chat.summarize_history   (only when history is compressed)
            │  ├─ chat.assemble_context
            │  └─ LLM call (auto-instrumented)
            ├─ chat.turn #2 ...
            └─ chat.conversation.end       (counters; ERROR if any turn failed)

        A span reaches Phoenix only once it has ended. A root kept open for the
        whole session would arrive only at /exit, so until then the turns would
        show up as separate traces, and forever if the process were killed.
        The root is therefore ended at once and used only as the parent; the
        totals go into `chat.conversation.end` when the conversation closes.

        Without this wrapper each turn is its own trace (the API case: one
        request per turn), still grouped by `session.id` in Phoenix's Sessions view.
        """
        stats = self._stats.setdefault(session_id, _ConversationStats())
        tracer = get_tracer()
        with using_session(session_id):
            root = tracer.start_span("chat.conversation")
            set_chain_kind(root)
            set_attributes(
                root,
                {
                    SpanAttributes.SESSION_ID: session_id,
                    "conversation.first_message_number": stats.messages + 1,
                },
            )
            root.end()
            token = context.attach(trace.set_span_in_context(root))
            try:
                yield root
            finally:
                with tracer.start_as_current_span("chat.conversation.end") as end:
                    set_chain_kind(end)
                    set_attributes(
                        end,
                        {
                            SpanAttributes.SESSION_ID: session_id,
                            "conversation.messages": stats.messages,
                            "conversation.turns_ok": stats.ok,
                            "conversation.turns_failed": len(stats.failed),
                        },
                    )
                    for number, kind in stats.failed:
                        end.add_event(
                            "turn.failed",
                            {"message_number": number, "error.kind": kind},
                        )
                    if stats.failed:
                        end.set_attribute(
                            "conversation.failed_messages",
                            [number for number, _ in stats.failed],
                        )
                        end.set_status(
                            Status(
                                StatusCode.ERROR,
                                f"{len(stats.failed)} of {stats.messages} turns failed",
                            )
                        )
                context.detach(token)

    async def reply(
        self,
        session_id: str,
        message: str,
        retrieved_chunks: Sequence[str] = (),
    ) -> ChatReply:
        message = message.strip()
        conversation = await self._store.get(session_id)
        turn_index = len(conversation.turns)
        stats = self._stats.setdefault(session_id, _ConversationStats())
        stats.messages += 1
        message_number = stats.messages  # 1-based, counts failed attempts too
        tracer = get_tracer()
        with (
            using_session(session_id),
            using_metadata(self._trace_metadata()),
            tracer.start_as_current_span("chat.turn") as span,
        ):
            set_chain_kind(span)
            set_attributes(
                span,
                {
                    SpanAttributes.SESSION_ID: session_id,
                    "chat.message_number": message_number,
                    # Position the turn takes in the stored history. A retry after
                    # a failure reuses the index of the failed message.
                    "chat.turn_index": turn_index,
                    "chat.history_strategy": self._settings.history_strategy,
                    "chat.prompt.name": self._system.name,
                    "chat.prompt.version": self._system.version,
                },
            )
            self._set_payload(span, SpanAttributes.INPUT_VALUE, message)
            try:
                if not message:
                    raise ChatError("empty_message")
                outcome = await self._maybe_summarize(
                    conversation, message, retrieved_chunks
                )
                span.set_attribute("chat.summary_outcome", outcome)
                prompt = self._assemble(conversation, message, retrieved_chunks)
                # On the turn span too, so a failed call still shows the budget.
                set_attributes(span, prompt.stats.as_attributes())
                with using_prompt_template(
                    template=self._system.text, version=self._system.version
                ):
                    result = await self._llm.generate(
                        instructions=prompt.instructions,
                        input=prompt.input,
                        max_output_tokens=self._budget.output_buffer,
                        text_format=ASSISTANT_OUTPUT_FORMAT,
                    )
                self._record_result(span, prompt.stats, result)
                validation = validate_assistant_output(result.text)
                self._record_contract(span, validation, result.text)
                output = validation["output"]
                if not validation["valid"] or output is None:
                    raise ChatError(
                        "invalid_output",
                        raw_output=result.text,
                        contract_errors=validation["errors"],
                        llm=result,
                    )
            except ChatError as exc:
                self._fail(span, stats, message_number, exc, exc.kind)
                raise
            except ContextOverflowError as exc:
                self._fail(span, stats, message_number, exc, "context_overflow")
                raise ChatError("context_overflow") from exc
            except LLMError as exc:
                self._fail(span, stats, message_number, exc, exc.kind)
                raise ChatError(exc.kind) from exc

            answer = output["answer"].strip()
            self._set_payload(span, SpanAttributes.OUTPUT_VALUE, answer)
            # History keeps the natural answer, not the JSON envelope.
            conversation.turns.append(Turn(user=message, assistant=answer))
            await self._store.save(conversation)
            span.set_attribute("chat.turns_stored", len(conversation.turns))
            stats.ok += 1

        return ChatReply(
            session_id=session_id,
            turn_index=turn_index,
            text=answer,
            output=output,
            truncated=result.truncated,
            summary=outcome,
            stats=prompt.stats,
            llm=result,
        )

    # -- steps -------------------------------------------------------------------

    @staticmethod
    def _fail(
        span: Span,
        stats: _ConversationStats,
        message_number: int,
        exc: BaseException,
        kind: str,
    ) -> None:
        record_error(span, exc, kind)
        stats.failed.append((message_number, kind))

    def _assemble(
        self,
        conversation: Conversation,
        message: str,
        retrieved_chunks: Sequence[str],
    ) -> AssembledPrompt:
        with get_tracer().start_as_current_span("chat.assemble_context") as span:
            set_chain_kind(span)
            prompt = assemble_prompt(
                instructions=self._system.text,
                summary=conversation.summary,
                active_turns=conversation.active_turns,
                turns_total=len(conversation.turns),
                retrieved_chunks=retrieved_chunks,
                user_request=message,
                budget=self._budget,
                counter=self._counter,
            )
            stats = prompt.stats
            set_attributes(span, stats.as_attributes())
            if stats.turns_dropped:
                span.add_event("history.truncated", {"turns": stats.turns_dropped})
            if stats.chunks_kept < stats.chunks_supplied:
                span.add_event(
                    "evidence.chunks_dropped",
                    {"chunks": stats.chunks_supplied - stats.chunks_kept},
                )
            if conversation.summary and not stats.summary_in_prompt:
                span.add_event("history.summary_dropped")
            return prompt

    async def _maybe_summarize(
        self,
        conversation: Conversation,
        message: str,
        retrieved_chunks: Sequence[str],
    ) -> SummaryOutcome:
        if self._settings.history_strategy != "summarize":
            return "disabled"
        active = conversation.active_turns
        fold = len(active) - self._settings.keep_recent_turns
        if fold <= 0:
            return "not_needed"
        zone = self._budget.history_budget(self._counter.count_text(message))
        used = history_tokens(self._counter, conversation.summary, active)
        threshold = int(self._settings.summary_trigger_ratio * zone)
        if used <= threshold:
            return "not_needed"

        model = self._settings.effective_summary_model
        with get_tracer().start_as_current_span("chat.summarize_history") as span:
            set_chain_kind(span)
            set_attributes(
                span,
                {
                    "summary.model": model,
                    "summary.turns_folded": fold,
                    "summary.history_tokens_before": used,
                    "summary.history_zone_tokens": zone,
                    "summary.trigger_threshold_tokens": threshold,
                    "summary.max_output_tokens": self._settings.summary_max_tokens,
                    "summary.prompt.version": self._summary_prompt.version,
                },
            )
            transcript = _transcript(conversation.summary, active[:fold])
            try:
                with using_prompt_template(
                    template=self._summary_prompt.text,
                    version=self._summary_prompt.version,
                ):
                    result = await self._llm.generate(
                        instructions=self._summary_prompt.text,
                        input=[{"role": "user", "content": transcript}],
                        max_output_tokens=self._settings.summary_max_tokens,
                        model=model,
                    )
                if result.status != "completed":
                    # A cut summary silently loses facts: treat it as a failure.
                    raise LLMError(f"Summary incomplete: {result.incomplete_reason}")
            except LLMError as exc:
                # Fall back to truncation in assembly; the turn itself goes on.
                record_error(span, exc, f"summary_{exc.kind}")
                return "failed"

            summary = ConversationSummary(
                text=result.text,
                covers_turns=conversation.summarized_turns + fold,
                model=result.model,
            )
            conversation.set_summary(summary)
            await self._store.save(conversation)
            set_attributes(
                span,
                {
                    "summary.covers_turns": summary.covers_turns,
                    "summary.tokens": self._counter.count_text(summary.text),
                    "summary.history_tokens_after": history_tokens(
                        self._counter, summary, conversation.active_turns
                    ),
                    "summary.cost": result.cost,
                },
            )
            self._set_payload(span, SpanAttributes.OUTPUT_VALUE, summary.text)
            return "summarized"

    # -- tracing helpers -----------------------------------------------------------

    def _record_result(
        self, span: Span, stats: ContextStats, result: LLMResult
    ) -> None:
        set_attributes(span, stats.as_attributes())
        estimate_error = (
            result.input_tokens - stats.estimated_input_tokens
            if result.input_tokens is not None
            else None
        )
        set_attributes(
            span,
            {
                "chat.llm.requested_model": result.requested_model,
                "chat.llm.response_model": result.model,
                # L2 ch2: a typo can silently route to another model.
                "chat.llm.model_mismatch": not result.model.startswith(
                    result.requested_model
                ),
                "chat.llm.provider": result.provider,
                "chat.llm.response_id": result.response_id,
                "chat.llm.status": result.status,
                "chat.llm.incomplete_reason": result.incomplete_reason,
                "chat.llm.truncated": result.truncated,
                "chat.llm.latency_seconds": round(result.latency_seconds, 3),
                "chat.llm.input_tokens": result.input_tokens,
                "chat.llm.output_tokens": result.output_tokens,
                "chat.llm.reasoning_tokens": result.reasoning_tokens,
                "chat.llm.cached_tokens": result.cached_tokens,
                "chat.llm.cost": result.cost,
                # Calibrates MESSAGE_OVERHEAD_TOKENS against provider usage (L7 ch4).
                "tokens.local_estimate": stats.estimated_input_tokens,
                "tokens.estimate_error": estimate_error,
            },
        )
        if result.truncated:
            span.add_event("output.truncated", {"limit": self._budget.output_buffer})

    def _record_contract(
        self, span: Span, validation: ValidationResult, raw_output: str
    ) -> None:
        """Contract outcome on the turn span. Labels are always recorded; values
        that may contain personal data follow TRACE_HIDE_PAYLOADS."""
        span.set_attribute("chat.output.contract_valid", validation["valid"])
        output = validation["output"]
        if not validation["valid"] or output is None:
            span.set_attribute("chat.output.contract_errors", validation["errors"])
            span.add_event(
                "output.contract_violation", {"errors": validation["errors"]}
            )
            self._set_payload(span, "chat.output.raw", raw_output)
            return
        fields = output["fields"]
        span.set_attribute("chat.output.urgency_level", output["urgency_level"])
        span.set_attribute(
            "chat.output.fields_present",
            [name for name in EXTRACTION_FIELDS if fields[name] is not None],
        )
        self._set_payload(
            span, "chat.output.urgency_rationale", output["urgency_rationale"]
        )
        for name in EXTRACTION_FIELDS:
            if fields[name] is not None:
                self._set_payload(span, f"chat.output.fields.{name}", str(fields[name]))

    def _set_payload(self, span: Span, key: str, value: str) -> None:
        if not self._settings.trace_hide_payloads:
            span.set_attribute(key, value)

    def _trace_metadata(self) -> dict[str, str | int | float]:
        """Run configuration attached to every LLM span (L7 ch9: log profile,
        prompt version and budget together)."""
        s = self._settings
        return {
            "model": s.model_name,
            "reasoning_effort": s.llm_reasoning_effort,
            "prompt_version": self._system.version,
            "history_strategy": s.history_strategy,
            "context_window": s.context_window,
            "max_output_tokens": s.max_output_tokens,
            "tokenizer": s.tokenizer_encoding,
        }


def _transcript(summary: ConversationSummary | None, turns: Sequence[Turn]) -> str:
    parts = [f"Previous summary:\n{summary.text}"] if summary else []
    parts += [f"Citizen: {t.user}\nAssistant: {t.assistant}" for t in turns]
    return "\n\n".join(parts)
