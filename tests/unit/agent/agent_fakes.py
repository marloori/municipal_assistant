"""Test doubles shared by the agent tests: the case service, the search and the model.

Named `agent_fakes`, not `conftest`, because `tests/unit/ingestion/conftest.py` is
imported as the module `conftest` too.
"""

import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from municipal_assistant.agent.model import Message, ModelError, ModelTurn, ToolCall
from municipal_assistant.cases.client import CaseNotFound, WriteOutcomeUnknown
from municipal_assistant.cases.models import Case, CaseSummary, FollowUp
from municipal_assistant.ingestion.index import SearchHit
from municipal_assistant.retrieval.search import RetrievalResult


class FakeCases:
    """An in-memory case service that can fail on command.

    `fail[method]` raises before the method does anything. `lose_answer[method]`
    stores the write, then raises WriteOutcomeUnknown, as when the answer is lost.
    `drop[method]` raises WriteOutcomeUnknown without storing.
    """

    def __init__(self) -> None:
        self.cases: dict[str, Case] = {
            "LAT-4000": Case(
                case_reference="LAT-4000",
                title="Kitchen tap leaking",
                status="repair_pending",
                report="The kitchen tap leaks.",
                observations=["Inspection visit: washer worn."],
                appointment_date=None,
                follow_ups=[
                    FollowUp(
                        follow_up_id=uuid.uuid4(),
                        note="Older note.",
                        created_at=datetime.now(UTC),
                    )
                ],
            )
        }
        self.fail: dict[str, list[Exception]] = {}
        self.lose_answer: set[str] = set()
        self.drop: set[str] = set()
        self.writes = 0
        self.reads: list[str] = []
        self.next_number = 4001

    def _maybe_fail(self, method: str) -> None:
        queue = self.fail.get(method)
        if queue:
            raise queue.pop(0)

    def list_cases(self) -> list[CaseSummary]:
        self.reads.append("list_cases")
        self._maybe_fail("list_cases")
        return [CaseSummary.model_validate(c.model_dump()) for c in self.cases.values()]

    def get_case(self, case_reference: str) -> Case:
        self.reads.append(f"get_case {case_reference}")
        self._maybe_fail("get_case")
        if case_reference not in self.cases:
            raise CaseNotFound("No case with this reference.")
        return self.cases[case_reference]

    def create_case(self, title: str, report: str) -> Case:
        self._maybe_fail("create_case")
        if "create_case" in self.drop:
            raise WriteOutcomeUnknown("lost before storing")
        reference = f"LAT-{self.next_number}"
        self.next_number += 1
        self.cases[reference] = Case(
            case_reference=reference,
            title=title,
            status="reported",
            report=report,
            observations=[],
            appointment_date=None,
            follow_ups=[],
        )
        self.writes += 1
        if "create_case" in self.lose_answer:
            raise WriteOutcomeUnknown("stored, answer lost")
        return self.cases[reference]

    def add_follow_up(self, case_reference: str, note: str) -> FollowUp:
        self._maybe_fail("add_follow_up")
        if "add_follow_up" in self.drop:
            raise WriteOutcomeUnknown("lost before storing")
        follow_up = FollowUp(
            follow_up_id=uuid.uuid4(),
            note=note,
            created_at=datetime.now(UTC),
            case_reference=case_reference,
        )
        case = self.cases[case_reference]
        self.cases[case_reference] = case.model_copy(
            update={"follow_ups": [*case.follow_ups, follow_up]}
        )
        self.writes += 1
        if "add_follow_up" in self.lose_answer:
            raise WriteOutcomeUnknown("stored, answer lost")
        return follow_up

    def notes(self, case_reference: str = "LAT-4000") -> list[str]:
        return [f.note for f in self.cases[case_reference].follow_ups]


RESPONSIBILITY = (
    "The Directorate is responsible for the domestic water supply in a directorate home."
)


class FakeSearcher:
    def __init__(self, hits: list[SearchHit] | None = None, error: Exception | None = None) -> None:
        self.hits = hits if hits is not None else [policy_hit("c1")]
        self.error = error
        self.queries: list[str] = []

    def search(self, query: str, k: int | None = None) -> RetrievalResult:
        self.queries.append(query)
        if self.error:
            raise self.error
        return RetrievalResult(self.hits[: k or 10], {"embed": 0.01, "search": 0.002})


def policy_hit(chunk_id: str, page: int = 1, document_id: str = "doc-repairs") -> SearchHit:
    payload = {
        "document_id": document_id,
        "title": "Public housing repairs - responsibilities",
        "page": page,
        "text": RESPONSIBILITY,
    }
    return SearchHit(chunk_id=chunk_id, score=1.0, payload=payload)


# ---------------------------------------------------------------- the model

Step = ModelTurn | Exception | Callable[..., ModelTurn]


class FakeModel:
    """A model that plays a script, one step per call, and records every call."""

    def __init__(self, *steps: Step) -> None:
        self.steps = list(steps)
        self.calls: list[dict[str, Any]] = []

    def complete(
        self,
        messages: list[Message],
        *,
        tools: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
        timeout_s: float,
    ) -> ModelTurn:
        self.calls.append(
            {
                "messages": [dict(m) for m in messages],
                "tools": [t["function"]["name"] for t in tools] if tools else None,
                "response_format": response_format,
                "timeout_s": timeout_s,
            }
        )
        if not self.steps:
            raise AssertionError("the model was called more often than scripted")
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        if callable(step) and not isinstance(step, ModelTurn):
            return step(messages=messages, tools=tools, response_format=response_format)
        return step


_ids = iter(range(1, 10_000))


def call(name: str, **arguments: Any) -> ToolCall:
    return ToolCall(id=f"call_{next(_ids)}", name=name, arguments=json.dumps(arguments))


def raw_call(name: str, arguments: str) -> ToolCall:
    return ToolCall(id=f"call_{next(_ids)}", name=name, arguments=arguments)


def uses(*calls: ToolCall) -> ModelTurn:
    return ModelTurn(content=None, tool_calls=list(calls), finish_reason="tool_calls")


def says(content: str, finish_reason: str = "stop") -> ModelTurn:
    return ModelTurn(content=content, finish_reason=finish_reason)


def answers(status: str, reply: str, *cited: str) -> ModelTurn:
    return ModelTurn(
        content=json.dumps({"status": status, "reply": reply, "cited_ids": list(cited)})
    )


def unavailable() -> ModelError:
    return ModelError("unavailable", "endpoint down")
