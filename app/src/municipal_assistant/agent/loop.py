"""The tool loop: one chat turn, from the staff member's message to the reply (D-028).

A turn has two phases:
1. **Tools.** The model is called with the tools of the role, and its tool calls are
   validated and executed, up to `max_iterations` model calls. Phase 1 ends when the
   model answers with text instead of tool calls.
2. **Answer.** One more call, without tools, asks for the final answer as the strict
   JSON of `citations.ANSWER_SCHEMA`; code then builds the citations (`finalize`).

Two phases because a JSON schema imposed on a call with tools breaks tool calling on
backends that enforce the schema by guided decoding (vLLM), and because D-022 tested
the two kinds of call separately. When the model proposed a write in phase 1, there is
no phase 2: the reply is the exact proposal, written by code (`proposal_text`).

A turn stops, and says so, on:
- `finish_reason == "length"` (an answer cut short is not an answer);
- the deadline of the whole request, or the iteration cap;
- a tool call written as text instead of a real call (D-022: Ministral on Ollama);
- an invalid final answer, or a model endpoint that fails.

None of these writes anything: the agent has no write path at all. Writes happen only
in `agent/confirm.py`, on a later `confirm`.

A chat with a letter attached (D-048, `agent/letter.py`) shows the model the letter with
every message, takes its room from the retrieved-text zone, may answer from the letter
alone (and then says so), and runs with no payload in the traces.
"""

import logging
import re
import time
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass, field
from typing import Any, Literal

from openinference.instrumentation import using_attributes
from openinference.semconv.trace import SpanAttributes
from opentelemetry import trace
from opentelemetry.trace import Span

from municipal_assistant.agent.budget import ContextOverflowError, TurnBudget
from municipal_assistant.agent.citations import (
    NO_EVIDENCE_REPLY,
    Citation,
    InvalidAnswer,
    answer_response_format,
    finalize,
    parse_answer,
)
from municipal_assistant.agent.letter import (
    LETTER_ONLY_NOTE,
    LetterPrompts,
    letter_message,
    letter_room_chars,
    letter_tokens,
)
from municipal_assistant.agent.model import (
    ChatModel,
    Message,
    ModelError,
    ModelTurn,
    assistant_message,
    tool_message,
)
from municipal_assistant.agent.prompt import AgentPrompts
from municipal_assistant.agent.proposals import Proposal, proposal_text
from municipal_assistant.agent.tools import STAFF_TOOLS, Toolbox, TurnState, tool_specs, tools_for
from municipal_assistant.ingestion.letter import Letter
from municipal_assistant.tracing import (
    get_tracer,
    mark_failed,
    private_payloads,
    set_attributes,
    set_chain_kind,
    set_payload,
)

logger = logging.getLogger(__name__)

Outcome = Literal[
    "answered",
    "partial",
    "cannot_verify",
    "proposal",
    "stopped:length",
    "stopped:deadline",
    "stopped:iterations",
    "stopped:tool_call_as_text",
    "stopped:invalid_answer",
    "stopped:context",
    "stopped:action_as_text",
    "error:model_unavailable",
]

STOPPED = "I could not finish this request, so nothing was done and nothing was saved. "
_STOPPED_REPLIES: dict[str, str] = {
    "stopped:length": STOPPED + "My answer was cut short. Please ask again, more briefly.",
    "stopped:deadline": STOPPED + "It took too long. Please try again.",
    "stopped:iterations": STOPPED + "It needed too many steps. Please split the request.",
    "stopped:tool_call_as_text": STOPPED + "Please try again.",
    "stopped:action_as_text": STOPPED + "Please ask again for the note or the case.",
    "stopped:invalid_answer": STOPPED + "Please try again.",
    "stopped:context": STOPPED
    + "The conversation is too long for the assistant. Start a new chat, or ask more briefly.",
    "error:model_unavailable": "The assistant is temporarily unavailable, so nothing was done "
    "and nothing was saved. Please try again later.",
}
CASE_UNAVAILABLE_NOTE = (
    "The case service is unavailable right now, so I could not check the case. "
    "This does not mean the case is missing."
)
_UNAVAILABLE_WORDS = re.compile(r"unavailable|not available|could not (?:check|reach)", re.I)

# A tool call the model wrote as text instead of calling the tool (D-022, Ministral on
# Ollama: "propose_case[ARGS]{...}"). Plain prose that names a tool does not match.
_TOOL_NAMES = "|".join(STAFF_TOOLS)
# A proposal or a save written as text instead of a tool call: the model copied the form of
# the replies code writes (Step 7b browser check, D-033). Nothing is stored behind such text.
_TEXT_ACTION = re.compile(
    r"check it before saving|reply confirm to save|\bsaved: (?:note|new case)\b", re.IGNORECASE
)
_ACTION_NUDGE = (
    "You wrote a proposal or a save as text. Text saves nothing and staff cannot confirm it. "
    "To prepare a note or a new case, call propose_follow_up or propose_case; otherwise answer "
    "the question."
)

_TEXT_TOOL_CALL = re.compile(
    rf"\b(?:{_TOOL_NAMES})\s*(?:\[ARGS\]|\(|\{{)|<tool_call>|\[TOOL_CALLS\]"
    rf'|"name"\s*:\s*"(?:{_TOOL_NAMES})"'
)


@dataclass(frozen=True)
class AgentReply:
    """The agent's answer to one message, before the API adds UI fields."""

    reply: str
    outcome: Outcome
    citations: list[Citation] = field(default_factory=list)
    proposal: Proposal | None = None
    case_reference: str | None = None
    iterations: int = 0
    tools_called: list[str] = field(default_factory=list)
    adjustments: list[str] = field(default_factory=list)

    def contract_citations(self) -> list[dict[str, str | int]]:
        return [citation.contract() for citation in self.citations]


class Agent:
    """Args:
    model: The chat model (an adapter, or a fake in tests).
    toolbox: Executes the tools.
    max_iterations: Model calls allowed in the tools phase.
    deadline_s: The whole turn, both phases; the acceptance runner waits 180 s and the
        web page 120 s, so the server always answers first.
    model_timeout_s: Longest single model call (never more than the time left).
    prompts: The prompt files in use (D-038); None: the highest version of each.
    phase2_history: Phase 2 sees the earlier turns too. False: only the current turn (its
        message, tool results and phase-1 draft), which already used the history; against
        the previous turn's answer coming back (D-045, D-049).
    letter_prompts: The letter prompt files (D-048); None: the highest version of each,
        read at the first letter (`build_services` passes them, so a missing file stops
        the start-up).
    """

    def __init__(
        self,
        model: ChatModel,
        toolbox: Toolbox,
        *,
        max_iterations: int = 6,
        deadline_s: float = 100.0,
        model_timeout_s: float = 60.0,
        budget: TurnBudget | None = None,
        prompts: AgentPrompts | None = None,
        letter_prompts: LetterPrompts | None = None,
        phase2_history: bool = True,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        """`budget`: the context budget (D-031); None only in tests of the loop alone."""
        self._model = model
        self._toolbox = toolbox
        self._max_iterations = max_iterations
        self._deadline_s = deadline_s
        self._model_timeout_s = model_timeout_s
        self._budget = budget
        self._prompts = prompts or AgentPrompts.load()
        self._letter_prompts = letter_prompts
        self._phase2_history = phase2_history
        self._clock = clock

    @property
    def prompts(self) -> AgentPrompts:
        return self._prompts

    @property
    def letter_prompts(self) -> LetterPrompts:
        if self._letter_prompts is None:
            self._letter_prompts = LetterPrompts.load()
        return self._letter_prompts

    def letter_room_chars(self) -> int:
        """The most letter text one turn can carry (D-048), from the context budget."""
        retrieved = self._budget.retrieved_tokens if self._budget is not None else 6_000
        return letter_room_chars(retrieved, self.letter_prompts)

    def run(
        self,
        message: str,
        history: list[Message],
        role: str | None,
        letter: Letter | None = None,
    ) -> AgentReply:
        """Answer one staff message. `history` holds earlier user and assistant texts.

        Traced as `agent.run` (docs/tracing.md): `agent.tools_phase` holds the model
        calls and the tool spans, `agent.answer_phase` the strict-JSON answer. A turn
        that stops is red on the phase where it stopped and on `agent.run`.

        Args:
            letter: The letter attached to this chat, if any (D-048). The turn then
                keeps every text out of the traces (`private_payloads`).
        """
        allowed = tools_for(role)
        state = TurnState()
        with (
            private_payloads() if letter is not None else nullcontext(),
            get_tracer().start_as_current_span("agent.run") as span,
            using_attributes(metadata={"agent.role": role or "anonymous"}),
        ):
            set_chain_kind(span)
            set_attributes(
                span,
                {
                    "agent.role": role or "anonymous",
                    "agent.tools_offered": list(allowed),
                    "agent.max_iterations": self._max_iterations,
                    "agent.deadline_s": self._deadline_s,
                    "context.history_messages": len(history),
                    "agent.letter": letter is not None,
                    # Which prompt files answered (label and content hash): filter on them.
                    **self._prompts.attributes("agent.prompt"),
                },
            )
            set_payload(span, SpanAttributes.INPUT_VALUE, message)
            reply = self._run(message, history, allowed, state, span, letter)
            _record_reply(span, reply, state)
            return reply

    def _run(
        self,
        message: str,
        history: list[Message],
        allowed: tuple[str, ...],
        state: TurnState,
        span: Span,
        letter: Letter | None = None,
    ) -> AgentReply:
        end = self._clock() + self._deadline_s
        specs = tool_specs(allowed)
        iterations = 0
        # A letter rides with the current message and takes its room from the retrieved zone.
        model_message, letter_cost = message, 0
        if letter is not None:
            model_message = letter_message(self.letter_prompts, letter, message)
            letter_cost = letter_tokens(self.letter_prompts, letter)
            span.set_attribute("context.letter_tokens", letter_cost)
        if self._budget is not None:
            state.retrieved_budget = max(0, self._budget.retrieved_tokens - letter_cost)
            span.set_attribute("context.input_budget_tokens", self._budget.input_tokens)
            try:
                history = self._budget.fit_history(
                    history, model_message, counted_as_retrieved=letter_cost
                )
            except ContextOverflowError:
                logger.warning("Turn stopped: stopped:context (the message does not fit)")
                return AgentReply(_STOPPED_REPLIES["stopped:context"], "stopped:context")
        span.set_attribute("context.history_kept", len(history))
        messages: list[Message] = [
            {"role": "system", "content": self._prompts.system.text},
            *history,
            {"role": "user", "content": model_message},
        ]

        nudged = False

        def fits(tools: list[dict[str, Any]] | None) -> bool:
            return self._budget is None or self._budget.fits(messages, tools)

        def stop(outcome: Outcome) -> AgentReply:
            logger.warning("Turn stopped: %s after %d model calls", outcome, iterations)
            mark_failed(trace.get_current_span(), outcome)  # the phase where it stopped
            return AgentReply(
                _STOPPED_REPLIES[outcome],
                outcome,
                case_reference=state.case_reference,
                iterations=iterations,
                tools_called=state.calls,
            )

        # Phase 1: tools.
        with get_tracer().start_as_current_span("agent.tools_phase") as phase:
            set_chain_kind(phase)
            while True:
                if iterations >= self._max_iterations:
                    return stop("stopped:iterations")
                remaining = end - self._clock()
                if remaining <= 0:
                    return stop("stopped:deadline")
                if not fits(specs):
                    return stop("stopped:context")
                try:
                    turn = self._model.complete(
                        messages, tools=specs, timeout_s=min(self._model_timeout_s, remaining)
                    )
                except ModelError as error:
                    logger.error("Model call failed: %s", error.kind)
                    return stop("error:model_unavailable")
                iterations += 1
                if turn.finish_reason == "length":
                    return stop("stopped:length")
                if not turn.tool_calls:
                    if turn.content and _TEXT_TOOL_CALL.search(turn.content):
                        return stop("stopped:tool_call_as_text")
                    if (
                        turn.content
                        and state.proposal is None
                        and _TEXT_ACTION.search(turn.content)
                    ):
                        # A proposal or a save written as text, with no tool call behind it (D-033).
                        if nudged:
                            return stop("stopped:action_as_text")
                        nudged = True
                        logger.info("A proposal or a save was written as text; asking for the tool")
                        phase.add_event("action_as_text.nudge")
                        messages.append(assistant_message(turn))
                        messages.append({"role": "user", "content": _ACTION_NUDGE})
                        continue
                    break
                messages.append(assistant_message(turn))
                for call in turn.tool_calls:
                    messages.append(tool_message(call, self._toolbox.execute(call, state, allowed)))
            phase.set_attribute("agent.model_calls", iterations)

        if state.proposal is not None:
            return AgentReply(
                proposal_text(state.proposal),
                "proposal",
                proposal=state.proposal,
                case_reference=state.case_reference,
                iterations=iterations,
                tools_called=state.calls,
            )

        # Phase 2: the final answer, as strict JSON.
        with get_tracer().start_as_current_span("agent.answer_phase") as phase:
            set_chain_kind(phase)
            remaining = end - self._clock()
            if remaining <= 0:
                return stop("stopped:deadline")
            messages.append(assistant_message(ModelTurn(content=turn.content or "")))
            # Without passages in this turn, say so: otherwise the model looked for them in the
            # history and repeated an earlier policy answer (D-033). Both texts are fixed.
            final_instruction = self._prompts.final_instruction(bool(len(state.passages)))
            if letter is not None:
                final_instruction = f"{final_instruction}\n{self.letter_prompts.final.text}"
            messages.append({"role": "user", "content": final_instruction})
            if not fits(None):
                return stop("stopped:context")
            # Without the history, phase 2 cannot pick up an earlier turn's answer (D-049): the
            # system prompt, then this turn only (message, tool calls and results, draft).
            final_messages = (
                messages if self._phase2_history else [messages[0], *messages[1 + len(history) :]]
            )
            phase.set_attribute("agent.phase2_history", self._phase2_history)
            try:
                final = self._model.complete(
                    final_messages,
                    response_format=answer_response_format(),
                    timeout_s=min(self._model_timeout_s, remaining),
                )
            except ModelError as error:
                logger.error("Model call failed: %s", error.kind)
                return stop("error:model_unavailable")
            iterations += 1
            if final.finish_reason == "length":
                return stop("stopped:length")
            try:
                answer = parse_answer(final.content)
            except InvalidAnswer as error:
                logger.warning("Invalid final answer: %s", error)
                return stop("stopped:invalid_answer")
            result = finalize(
                answer,
                state.passages,
                used_case_data=state.used_case_data,
                used_letter=letter is not None,
            )
            reply = result.reply
            adjustments = list(result.adjustments)
            if (
                letter is not None
                and result.status != "cannot_verify"
                and not result.citations
                and not state.used_case_data
            ):
                # Nothing checked it against the policies or a record: say where it comes from.
                reply = f"{reply}\n\n{LETTER_ONLY_NOTE}"
            if state.case_unavailable and reply == NO_EVIDENCE_REPLY:
                # The turn failed on the case service, not on the policy documents: say only that.
                reply = CASE_UNAVAILABLE_NOTE
                adjustments.append("case service unavailable: the reply says only that")
            elif state.case_unavailable and not _UNAVAILABLE_WORDS.search(reply):
                reply = f"{reply} {CASE_UNAVAILABLE_NOTE}"
                adjustments.append("case service unavailable: said so")
            if adjustments:
                logger.info("Answer adjusted: %s", "; ".join(adjustments))
            set_attributes(
                phase,
                {
                    "agent.final_instruction": "passages" if len(state.passages) else "no_passages",
                    "answer.status": answer.status,
                    "answer.cited_ids": list(answer.cited_ids),
                    "answer.citations": len(result.citations),
                    "answer.adjustments": adjustments or None,
                },
            )
        return AgentReply(
            reply,
            result.status,
            result.citations,
            case_reference=state.case_reference,
            iterations=iterations,
            tools_called=state.calls,
            adjustments=adjustments,
        )


def _record_reply(span: Span, reply: AgentReply, state: TurnState) -> None:
    """The turn's outcome on `agent.run`: what the agent did, never the case data."""
    set_attributes(
        span,
        {
            "agent.outcome": reply.outcome,
            "agent.model_calls": reply.iterations,
            "agent.tools_called": reply.tools_called or None,
            "agent.citations": len(reply.citations),
            "agent.proposal": reply.proposal.kind if reply.proposal else None,
            "agent.case_reference": reply.case_reference,
            "agent.adjustments": reply.adjustments or None,
            "context.passages": len(state.passages),
            "context.retrieved_tokens_used": state.retrieved_used,
            "context.retrieved_budget_tokens": state.retrieved_budget,
        },
    )
    set_payload(span, SpanAttributes.OUTPUT_VALUE, reply.reply)
    if reply.outcome.startswith(("stopped:", "error:")):
        mark_failed(span, reply.outcome)
