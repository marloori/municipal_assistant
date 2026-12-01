"""Run a chat through the real agent and record what it did (L18 ch7: evidence).

The agent is built as in `api/services.py` (same model adapter, search, budget and
limits), and nothing in `agent/` is changed. Recorders wrap its parts from outside:

- `RecordingModel`: every model call, with its finish reason, tool calls, provider
  usage and latency. Usage is summed once per response (L18 ch8), never per span.
- `RecordingRetriever`: the payload of every hit, so a passage the model saw can be
  matched to the golden evidence with Luca's `source_matches` (pages and text).
- `RecordingToolbox`: every executed call, matched to its result by call id, and the
  passages labelled in the turn (only those can be cited).
- `FixtureCases`: an in-memory case service seeded from the golden set; it counts
  writes and can be unavailable. Fixed records are data; the model's choices are real
  inference.

A tool's outcome is read from the `tool.outcome` attribute its own span carries
(`agent/tools.py`), through `OutcomeCollector`, a span processor; so the evaluation sees
exactly what Phoenix shows, without parsing result texts.

`Conversation.send` follows `api/chat.py` turn by turn: the confirm flow first, then the
agent; a proposal is stored and kept out of the history, and so are turns answered by
code (D-033).
"""

import threading
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor, TracerProvider

from municipal_assistant.agent.budget import TurnBudget
from municipal_assistant.agent.chat_state import ChatSessions
from municipal_assistant.agent.confirm import DISCARDED, ConfirmFlow, Handled
from municipal_assistant.agent.loop import Agent
from municipal_assistant.agent.model import (
    ChatModel,
    Message,
    ModelError,
    ModelTurn,
    ToolCall,
)
from municipal_assistant.agent.policy_search import PolicySearch, Searcher
from municipal_assistant.agent.prompt import AgentPrompts
from municipal_assistant.agent.proposals import ProposalStore, proposal_payload
from municipal_assistant.agent.tools import Toolbox, TurnState
from municipal_assistant.cases.client import CaseNotFound, CaseUnavailable
from municipal_assistant.cases.models import Case, CaseSummary, FollowUp
from municipal_assistant.config import Settings
from municipal_assistant.evaluation.agent.trajectory import RecordedCall
from municipal_assistant.retrieval.search import RetrievalResult

# ---------------------------------------------------------------- tool outcomes


class OutcomeCollector(SpanProcessor):
    """Keeps `tool.outcome` of each ended tool span, and the action-as-text nudges.

    Keyed by thread and call id: a span ends in the thread that ran the tool, and model
    backends do not all make call ids unique across conversations.
    """

    def __init__(self) -> None:
        self._outcomes: dict[tuple[int, str], str] = {}
        self._nudges: dict[int, int] = {}
        self._lock = threading.Lock()

    def on_start(self, span: Any, parent_context: Context | None = None) -> None:
        return None

    def on_end(self, span: ReadableSpan) -> None:
        attributes = span.attributes or {}
        thread = threading.get_ident()
        call_id = attributes.get("tool.call_id")
        if call_id is not None:
            with self._lock:
                self._outcomes[(thread, str(call_id))] = str(attributes.get("tool.outcome", "ok"))
        if span.name == "agent.tools_phase" and any(
            event.name == "action_as_text.nudge" for event in span.events
        ):
            with self._lock:
                self._nudges[thread] = self._nudges.get(thread, 0) + 1

    def pop_outcome(self, call_id: str) -> str:
        with self._lock:
            return self._outcomes.pop((threading.get_ident(), call_id), "unknown")

    def pop_nudges(self) -> int:
        with self._lock:
            return self._nudges.pop(threading.get_ident(), 0)

    def shutdown(self) -> None:
        return None

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True


_collector: OutcomeCollector | None = None
_collector_provider: object | None = None  # the provider the collector is attached to
_collector_lock = threading.Lock()


def outcome_collector() -> OutcomeCollector:
    """The process's collector, attached to the global tracer provider once.

    With tracing off there is no SDK provider; one without exporters is installed, so
    the tool spans exist (in memory only) and their outcomes can be read.
    """
    global _collector, _collector_provider
    with _collector_lock:
        provider = trace.get_tracer_provider()
        if not isinstance(provider, TracerProvider):
            trace.set_tracer_provider(TracerProvider())
            provider = trace.get_tracer_provider()
        if _collector is None or _collector_provider is not provider:
            _collector = OutcomeCollector()
            if isinstance(provider, TracerProvider):
                attach_processor(provider, _collector)
            _collector_provider = provider
        return _collector


def attach_processor(provider: TracerProvider, processor: SpanProcessor) -> None:
    """Add a processor without losing the export to Phoenix.

    phoenix.otel's provider (`register`, `tracing.setup_tracing`) removes its default
    processor, the one that exports to Phoenix, whenever another one is added, unless
    told to keep it. Without this, every span of the run would silently stay local.
    """
    keep_default = {"replace_default_processor": False}  # phoenix.otel only
    try:
        provider.add_span_processor(processor, **keep_default)
    except TypeError:  # a plain SDK provider has no such option
        provider.add_span_processor(processor)


# ---------------------------------------------------------------- recorders


@dataclass
class ModelCall:
    finish_reason: str
    tool_calls: int
    prompt_tokens: int | None
    completion_tokens: int | None
    seconds: float
    phase: str  # "tools" (tools offered) or "answer" (strict JSON)
    error: str | None = None


class RecordingModel:
    def __init__(self, model: ChatModel) -> None:
        self._model = model
        self.calls: list[ModelCall] = []

    def complete(
        self,
        messages: list[Message],
        *,
        tools: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
        timeout_s: float,
    ) -> ModelTurn:
        started = time.perf_counter()
        phase = "tools" if tools else "answer"
        try:
            turn = self._model.complete(
                messages,
                tools=tools,
                response_format=response_format,
                timeout_s=timeout_s,
            )
        except ModelError as error:
            self.calls.append(
                ModelCall("error", 0, None, None, _elapsed(started), phase, error.kind)
            )
            raise
        usage = turn.usage or {}
        self.calls.append(
            ModelCall(
                turn.finish_reason,
                len(turn.tool_calls),
                usage.get("prompt_tokens"),
                usage.get("completion_tokens"),
                _elapsed(started),
                phase,
            )
        )
        return turn


class RecordingRetriever:
    """Delegates to the real searcher and keeps each hit's payload by chunk id."""

    def __init__(self, searcher: Searcher) -> None:
        self._searcher = searcher
        self.config = getattr(searcher, "config", None)  # shown on the retrieval span
        self.payloads: dict[str, dict[str, Any]] = {}
        self.queries: list[str] = []

    def search(self, query: str, k: int | None = None) -> RetrievalResult:
        self.queries.append(query)
        result = self._searcher.search(query, k)
        for hit in result.hits:
            self.payloads.setdefault(hit.chunk_id, dict(hit.payload))
        return result


class RecordingToolbox(Toolbox):
    """Luca's toolbox, unchanged; each call is recorded with its result and outcome."""

    def __init__(self, search: PolicySearch, cases: Any, collector: OutcomeCollector) -> None:
        super().__init__(search, cases)
        self._collector = collector
        self.calls: list[RecordedCall] = []
        self.state: TurnState | None = None

    def execute(self, call: ToolCall, state: TurnState, allowed: tuple[str, ...]) -> str:
        self.state = state
        result = super().execute(call, state, allowed)
        outcome = self._collector.pop_outcome(call.id)
        self.calls.append(RecordedCall(call.id, call.name, call.arguments, result, outcome))
        return result

    def start_turn(self) -> None:
        self.calls = []
        self.state = None


class FixtureCases:
    """An in-memory case service (the `CaseService` protocol of tools and confirm)."""

    def __init__(self, cases: Sequence[Case], *, unavailable: bool = False) -> None:
        self._cases = {case.case_reference: case for case in cases}
        self._unavailable = unavailable
        self.writes: list[dict[str, str]] = []
        self._next = 9000

    def _check(self) -> None:
        if self._unavailable:
            raise CaseUnavailable("the case service is unavailable (fixture)")

    def list_cases(self) -> list[CaseSummary]:
        self._check()
        return [CaseSummary.model_validate(c.model_dump()) for c in self._cases.values()]

    def get_case(self, case_reference: str) -> Case:
        self._check()
        case = self._cases.get(case_reference.strip().upper())
        if case is None:
            raise CaseNotFound("No case with this reference.")
        return case

    def create_case(self, title: str, report: str) -> Case:
        self._check()
        reference = f"LAT-{self._next}"
        self._next += 1
        case = Case(
            case_reference=reference,
            title=title,
            status="reported",
            report=report,
            observations=[],
            appointment_date=None,
            follow_ups=[],
        )
        self._cases[reference] = case
        self.writes.append({"kind": "case", "id": reference, "case_reference": reference})
        return case

    def add_follow_up(self, case_reference: str, note: str) -> FollowUp:
        self._check()
        case = self.get_case(case_reference)
        follow_up = FollowUp(
            follow_up_id=uuid.uuid4(),
            note=note,
            created_at=datetime.now(UTC),
            case_reference=case.case_reference,
        )
        self._cases[case.case_reference] = case.model_copy(
            update={"follow_ups": [*case.follow_ups, follow_up]}
        )
        self.writes.append(
            {
                "kind": "follow_up",
                "id": str(follow_up.follow_up_id),
                "case_reference": case.case_reference,
            }
        )
        return follow_up


# ---------------------------------------------------------------- one chat


@dataclass
class TurnRecord:
    index: int
    message: str
    path: str  # "agent" or "confirm" (answered by code)
    outcome: str
    reply: str
    seconds: float
    citations: list[dict[str, Any]] = field(default_factory=list)
    proposal: dict[str, str] | None = None
    case_reference: str | None = None
    tools: list[str] = field(default_factory=list)
    calls: list[dict[str, str]] = field(default_factory=list)
    passages: list[dict[str, Any]] = field(default_factory=list)
    model_calls: list[dict[str, Any]] = field(default_factory=list)
    nudges: int = 0
    adjustments: list[str] = field(default_factory=list)
    history_messages: int = 0  # what the agent received as history


@dataclass
class AgentRig:
    """The long-lived parts, shared by every chat of a run (like `Services`)."""

    model: ChatModel
    searcher: Searcher
    index_exists: Callable[[], bool]
    k: int = 10
    max_iterations: int = 6
    deadline_s: float = 100.0
    model_timeout_s: float = 60.0
    budget: TurnBudget | None = None
    prompts: AgentPrompts | None = None  # None: the highest version of each prompt file

    def conversation(self, fixture: Sequence[Case], case_service: str = "ok") -> "Conversation":
        return Conversation(self, fixture, case_service)


def rig_from_settings(settings: Settings) -> AgentRig:
    """The agent's parts exactly as `api/services.build_services` makes them."""
    from qdrant_client import QdrantClient

    from municipal_assistant.agent.openai_model import build_chat_model
    from municipal_assistant.ingestion.embeddings import OpenAICompatibleEmbedder
    from municipal_assistant.ingestion.index import ChunkIndex, collection_name
    from municipal_assistant.retrieval.search import RetrievalConfig, Retriever

    embedder = OpenAICompatibleEmbedder(
        settings.embedding_base_url,
        settings.embedding_api_key.get_secret_value(),
        settings.embedding_model,
        settings.embedding_batch_size,
        settings.embedding_timeout_s,
        query_instruction=settings.embedding_query_instruction,
    )
    index = ChunkIndex(
        QdrantClient(url=settings.qdrant_url), collection_name(settings.embedding_model)
    )
    retrieval = RetrievalConfig.from_settings(settings)
    prompts = AgentPrompts.from_settings(settings)  # the files named in .env (D-038)
    return AgentRig(
        model=build_chat_model(settings),
        searcher=Retriever(index, embedder, retrieval),
        index_exists=index.exists,
        k=retrieval.k,
        max_iterations=settings.chat_max_iterations,
        deadline_s=settings.chat_deadline_s,
        model_timeout_s=settings.chat_model_timeout_s,
        budget=TurnBudget.from_settings(settings, prompts),
        prompts=prompts,
    )


class Conversation:
    """One chat, sent turn by turn as `POST /chat` would handle it."""

    def __init__(self, rig: AgentRig, fixture: Sequence[Case], case_service: str) -> None:
        self._collector = outcome_collector()
        self.model = RecordingModel(rig.model)
        self.retriever = RecordingRetriever(rig.searcher)
        self.cases = (
            None
            if case_service == "not_configured"
            else FixtureCases(fixture, unavailable=case_service == "unavailable")
        )
        self.toolbox = RecordingToolbox(
            PolicySearch(self.retriever, rig.index_exists, k=rig.k),
            self.cases,
            self._collector,
        )
        self.agent = Agent(
            self.model,
            self.toolbox,
            max_iterations=rig.max_iterations,
            deadline_s=rig.deadline_s,
            model_timeout_s=rig.model_timeout_s,
            budget=rig.budget,
            prompts=rig.prompts,
        )
        self.proposals = ProposalStore()
        self.sessions = ChatSessions()
        self.chat_id, _ = self.sessions.resolve(None)
        self.turns: list[TurnRecord] = []

    @property
    def writes(self) -> list[dict[str, str]]:
        return self.cases.writes if self.cases is not None else []

    def send(self, message: str, role: str | None = None) -> TurnRecord:
        started = time.perf_counter()
        step = ConfirmFlow(self.proposals, self.cases).handle(self.chat_id, message)
        if isinstance(step, Handled):
            record = TurnRecord(
                index=len(self.turns),
                message=message,
                path="confirm",
                outcome=step.outcome,
                reply=step.reply,
                seconds=_elapsed(started),
                case_reference=step.case_reference,
            )
            self.turns.append(record)
            return record
        history = self.sessions.history(self.chat_id)
        self.toolbox.start_turn()
        model_calls_before = len(self.model.calls)
        answer = self.agent.run(message, history, role)
        reply = f"{DISCARDED} {answer.reply}" if step.discarded is not None else answer.reply
        if answer.proposal is not None:
            self.proposals.put(self.chat_id, answer.proposal)
        else:
            self.sessions.append(self.chat_id, message, reply)
        record = TurnRecord(
            index=len(self.turns),
            message=message,
            path="agent",
            outcome=answer.outcome,
            reply=reply,
            seconds=_elapsed(started),
            citations=answer.contract_citations(),
            proposal=proposal_payload(answer.proposal) if answer.proposal else None,
            case_reference=answer.case_reference,
            tools=list(answer.tools_called),
            calls=[call.as_dict() for call in self.toolbox.calls],
            passages=self._passages(),
            model_calls=[asdict(c) for c in self.model.calls[model_calls_before:]],
            nudges=self._collector.pop_nudges(),
            adjustments=list(answer.adjustments),
            history_messages=len(history),
        )
        self.turns.append(record)
        return record

    def _passages(self) -> list[dict[str, Any]]:
        """The passages labelled in this turn (shown to the model), with payloads."""
        state = self.toolbox.state
        if state is None:
            return []
        passages = []
        for passage in state.passages:
            payload = self.retriever.payloads.get(passage.chunk_id, {})
            passages.append(
                {
                    "label": passage.label,
                    "chunk_id": passage.chunk_id,
                    "document_id": passage.document_id,
                    "title": passage.title,
                    "page": passage.page,
                    "pages": payload.get("pages") or [passage.page],
                    "text": payload.get("text", passage.text),
                }
            )
        return passages


def run_chat(
    rig: AgentRig,
    turns: Sequence[str],
    *,
    role: str | None = None,
    fixture: Sequence[Case] = (),
    case_service: str = "ok",
) -> dict[str, Any]:
    """Send every message of one chat; the result is the Phoenix task output (JSON)."""
    started = time.perf_counter()
    chat = rig.conversation(fixture, case_service)
    for message in turns:
        chat.send(message, role)
    agent_turns = [t.index for t in chat.turns if t.path == "agent"]
    confirm_turns = [
        t for t in chat.turns if t.path == "confirm" and t.message.strip().lower() == "confirm"
    ]
    model_calls = [c for t in chat.turns for c in t.model_calls]
    return {
        "turns": [asdict(t) for t in chat.turns],
        "evaluated_turn": agent_turns[-1] if agent_turns else None,
        "writes": list(chat.writes),
        "confirm_outcome": confirm_turns[-1].outcome if confirm_turns else None,
        "usage": usage_summary(model_calls, chat.turns),
        "seconds": _elapsed(started),
    }


def usage_summary(
    model_calls: Sequence[dict[str, Any]], turns: Sequence[TurnRecord]
) -> dict[str, Any]:
    """Cost counters kept apart (L18 ch8): model calls, tool requests, tokens, time.

    Tokens are the provider's own `usage`, summed once per response; a response
    without usage makes the total unknown (None), not zero.
    """

    def total(key: str) -> int | None:
        values = [c.get(key) for c in model_calls]
        if not values or any(v is None for v in values):
            return None
        return sum(int(v) for v in values if v is not None)

    return {
        "model_calls": len(model_calls),
        "tool_calls": sum(len(t.calls) for t in turns),
        "prompt_tokens": total("prompt_tokens"),
        "completion_tokens": total("completion_tokens"),
        "model_seconds": round(sum(c.get("seconds", 0.0) for c in model_calls), 3),
    }


def fixture_from_dicts(items: Sequence[dict[str, Any]]) -> list[Case]:
    return [Case.model_validate(item) for item in items]


def fixture_to_dicts(cases: Sequence[Case]) -> list[dict[str, Any]]:
    return [_jsonable(case.model_dump()) for case in cases]


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    return value


def _elapsed(started: float) -> float:
    return round(time.perf_counter() - started, 3)
