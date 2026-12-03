"""POST /chat and /api/chat/reset (D-029): the contract, the cookie, confirm flows, audit.

The model is scripted; the case service is the real dummy app, reached through the real
CaseClient, so every write is checked in the case service, as the acceptance runner does.
"""

import json
from pathlib import Path

import httpx
import pytest
from agent_fakes import FakeModel, FakeSearcher
from dummy_cases.app import create_app as create_dummy
from dummy_cases.config import Settings as DummySettings
from fastapi.testclient import TestClient
from municipal_assistant.agent.confirm import DISCARDED
from municipal_assistant.agent.loop import Agent
from municipal_assistant.agent.model import ModelTurn, ToolCall
from municipal_assistant.agent.policy_search import PolicySearch
from municipal_assistant.agent.tools import Toolbox
from municipal_assistant.api.app import create_app
from municipal_assistant.api.services import Services
from municipal_assistant.cases.client import CaseClient
from municipal_assistant.config import Settings
from municipal_assistant.db.memory import InMemoryAuditLog, InMemoryNoticeStore, InMemoryUserStore
from municipal_assistant.ingestion.index import ChunkIndex
from pydantic import SecretStr
from qdrant_client import QdrantClient

TOKEN = "backend-token-0123456789abcdef"  # made up for the tests
PASSWORD = "correct horse"


class FakeEmbedder:
    def check(self) -> None:
        pass

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[1.0, 0.0, 0.5] for _ in texts]

    def embed_query(self, text: str) -> list[float]:
        return [1.0, 0.0, 0.5]


class World:
    """The app, its services, the scripted model and the dummy case service."""

    def __init__(self, tmp_path: Path, *steps) -> None:
        settings = DummySettings(
            case_service_token=SecretStr(TOKEN), dummy_cases_reference_start=4000
        )
        self.dummy = TestClient(create_dummy(settings, sleep=lambda _s: None))
        self.cases = CaseClient(
            "http://cases.test",
            TOKEN,
            transport=httpx.MockTransport(self._forward),
            sleep=lambda _s: None,
        )
        self.model = FakeModel(*steps)
        users = InMemoryUserStore()
        users.create("100001", PASSWORD, "citizen")
        users.create("helpdesk", PASSWORD, "helpdesk")
        self.audit = InMemoryAuditLog()
        self.services = Services(
            ocr=None,
            embedder=FakeEmbedder(),
            index=ChunkIndex(QdrantClient(":memory:"), "chunks__test"),
            storage_dir=tmp_path / "documents",
            users=users,
            audit=self.audit,
            notices=InMemoryNoticeStore(users),
            cases=self.cases,
            agent=Agent(
                self.model, Toolbox(PolicySearch(FakeSearcher(), lambda: True), self.cases)
            ),
        )
        app_settings = Settings(
            _env_file=None, frontend_dir=Path("frontend/src"), session_secret=SecretStr("s" * 40)
        )
        self.app = TestClient(create_app(services=self.services, settings=app_settings))

    def _forward(self, request: httpx.Request) -> httpx.Response:
        headers = {
            k: v for k, v in request.headers.items() if k in ("authorization", "content-type")
        }
        answer = self.dummy.request(
            request.method, request.url.raw_path.decode(), headers=headers, content=request.content
        )
        return httpx.Response(
            answer.status_code,
            headers={"content-type": answer.headers.get("content-type", "application/json")},
            content=answer.content,
        )

    def say(self, message: str) -> dict:
        response = self.app.post("/chat", json={"message": message})
        assert response.status_code == 200, response.text
        return response.json()

    def references(self) -> list[str]:
        return [c.case_reference for c in self.cases.list_cases()]

    def events(self, action: str) -> list[tuple[str, str | None]]:
        return [(e.outcome, e.target) for e in self.audit.recent() if e.action == action][::-1]


_ids = iter(range(1, 10_000))


def uses(name: str, **arguments) -> ModelTurn:
    call = ToolCall(id=f"call_{next(_ids)}", name=name, arguments=json.dumps(arguments))
    return ModelTurn(content=None, tool_calls=[call], finish_reason="tool_calls")


def says(text: str) -> ModelTurn:
    return ModelTurn(content=text)


def answers(status: str, reply: str, *cited: str) -> ModelTurn:
    return ModelTurn(
        content=json.dumps({"status": status, "reply": reply, "cited_ids": list(cited)})
    )


NEW_CASE = uses(
    "propose_case",
    title="Stairwell light out",
    report="The communal stairwell light at 12 Harbour Row has not worked for three days.",
)


# ---------------------------------------------------------------- the contract


def test_the_contract_shape_and_the_chat_cookie(tmp_path):
    world = World(
        tmp_path,
        uses("search_policies", query="domestic water supply"),
        says("Done."),
        answers("answered", "The Directorate is responsible.", "S1"),
    )
    response = world.app.post("/chat", json={"message": "Who is responsible for the water supply?"})
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"reply", "citations", "proposal", "write_result", "case_reference"}
    assert body["citations"] == [{"document_id": "doc-repairs", "page": 1}]
    cookie = response.headers["set-cookie"].lower()
    assert cookie.startswith("chat_id=") and "httponly" in cookie and "samesite=lax" in cookie


@pytest.mark.parametrize(
    "payload", [{}, {"message": ""}, {"message": "x" * 4001}, {"message": "hi", "role": "admin"}]
)
def test_invalid_bodies_are_refused(tmp_path, payload):
    assert World(tmp_path).app.post("/chat", json=payload).status_code == 422


def test_without_an_agent_the_chat_is_unavailable(tmp_path):
    world = World(tmp_path)
    world.services.agent = None
    assert world.app.post("/chat", json={"message": "hi"}).status_code == 503


def test_a_made_up_cookie_gets_a_new_chat(tmp_path):
    world = World(tmp_path, says("Hi."), answers("cannot_verify", "I cannot verify that."))
    world.app.cookies.set("chat_id", "chosen-by-the-client")
    response = world.app.post("/chat", json={"message": "hi"})
    assert "chosen-by-the-client" not in response.headers["set-cookie"]


# ---------------------------------------------------------------- writes, checked in the case service


def test_a_new_case_is_written_once_on_confirm(tmp_path):
    """AT-05."""
    world = World(tmp_path, NEW_CASE, says("Prepared."))
    before = set(world.references())
    proposal = world.say("Please open a new repair case for the stairwell light.")
    assert proposal["proposal"]["kind"] == "case" and "stairwell" in proposal["reply"]
    assert set(world.references()) == before  # nothing written while pending
    saved = world.say("confirm")
    new = set(world.references()) - before
    assert len(new) == 1
    reference = new.pop()
    assert saved["write_result"] == {"kind": "case", "id": reference, "case_reference": reference}
    assert reference in saved["reply"]
    assert world.events("chat_confirm") == [("saved", reference)]


def test_a_note_is_written_once_on_confirm(tmp_path):
    """AT-04, steps 2 and 3."""
    world = World(tmp_path)
    reference = world.references()[0]
    world.model.steps = [
        uses("propose_follow_up", case_reference=reference, note="Please give a target date."),
        says("Prepared."),
    ]
    before = len(world.cases.get_case(reference).follow_ups)
    proposal = world.say(f"Leave a note on case {reference} asking for a target date.")
    assert reference in proposal["reply"] and "target date" in proposal["reply"]
    saved = world.say("confirm")
    notes = world.cases.get_case(reference).follow_ups
    assert len(notes) == before + 1
    assert str(notes[-1].follow_up_id) in saved["reply"]
    assert saved["write_result"]["id"] == str(notes[-1].follow_up_id)


def test_cancel_writes_nothing_and_a_later_confirm_finds_nothing(tmp_path):
    """AT-06."""
    world = World(tmp_path, NEW_CASE, says("Prepared."))
    before = world.references()
    world.say("Please open a new repair case.")
    assert "Cancelled" in world.say("cancel")["reply"]
    assert "nothing to confirm" in world.say("confirm")["reply"]
    assert world.references() == before


def test_another_message_discards_the_proposal(tmp_path):
    """AT-08."""
    world = World(
        tmp_path,
        NEW_CASE,
        says("Prepared."),
        says("Hours."),
        answers("cannot_verify", "I cannot verify the opening hours."),
    )
    before = world.references()
    world.say("Please open a new repair case.")
    other = world.say("What are the recycling centre opening hours?")
    assert other["reply"].startswith(DISCARDED)
    assert "nothing to confirm" in world.say("confirm")["reply"]
    assert world.references() == before
    assert ("discarded", None) in world.events("chat_confirm")


def test_a_new_chat_does_not_inherit_a_proposal(tmp_path):
    world = World(tmp_path, NEW_CASE, says("Prepared."))
    before = world.references()
    world.say("Please open a new repair case.")
    world.app.cookies.clear()  # the tests start a new chat by clearing the cookie
    assert "nothing to confirm" in world.say("confirm")["reply"]
    assert world.references() == before


def test_reset_forgets_the_chat_and_its_proposal(tmp_path):
    world = World(tmp_path, NEW_CASE, says("Prepared."))
    before = world.references()
    world.say("Please open a new repair case.")
    response = world.app.post("/api/chat/reset")
    assert response.status_code == 204
    assert "chat_id=" in response.headers["set-cookie"]  # deleted
    assert "nothing to confirm" in world.say("confirm")["reply"]
    assert world.references() == before


# ---------------------------------------------------------------- roles, history, audit


def test_a_signed_in_resident_gets_only_the_policy_search(tmp_path):
    world = World(tmp_path, says("Hi."), answers("cannot_verify", "I cannot verify that."))
    assert (
        world.app.post(
            "/api/auth/login", json={"username": "100001", "password": PASSWORD}
        ).status_code
        == 200
    )
    world.say("Is case LAT-4000 finished?")
    assert world.model.calls[0]["tools"] == ["search_policies"]


def test_an_anonymous_caller_gets_the_staff_tools(tmp_path):
    """The acceptance tests call /chat without signing in and must write (D-026)."""
    world = World(tmp_path, says("Hi."), answers("cannot_verify", "I cannot verify that."))
    world.say("hello")
    assert len(world.model.calls[0]["tools"]) == 5


def test_the_second_turn_sees_the_first(tmp_path):
    world = World(
        tmp_path,
        says("Hi."),
        answers("cannot_verify", "I cannot verify that."),
        says("Again."),
        answers("cannot_verify", "I cannot verify that either."),
    )
    world.say("first question")
    world.say("second question")
    second_call = world.model.calls[2]["messages"]
    assert {"role": "user", "content": "first question"} in second_call
    assert {"role": "assistant", "content": "I cannot verify that."} in second_call


def test_the_audit_records_outcomes_never_the_text(tmp_path):
    world = World(tmp_path, says("Hi."), answers("cannot_verify", "I cannot verify that."))
    world.say("My neighbour Mario Rossi at 4 Mill Lane is noisy.")
    entries = [e for e in world.audit.recent() if e.action == "chat"]
    assert [(e.outcome, e.actor) for e in entries] == [("cannot_verify", "api")]
    assert "Mario" not in str([vars(e) for e in world.audit.recent()])


def test_turns_answered_by_code_stay_out_of_the_history(tmp_path):
    """D-033: given proposal texts, or neutral notes about them, the model copied their form
    and wrote a "proposal" as text instead of calling the tool."""
    world = World(
        tmp_path,
        says("Hi."),
        answers("cannot_verify", "I cannot verify that."),
        NEW_CASE,
        says("Prepared."),
        says("Next."),
        answers("cannot_verify", "I cannot verify that either."),
    )
    world.say("first question")
    world.say("Please open a new repair case for the stairwell light.")
    world.say("confirm")
    world.say("And what about the garden gate?")
    sent = world.model.calls[-2]["messages"]
    texts = [m["content"] for m in sent if m["role"] in ("user", "assistant")]
    assert "first question" in texts and "I cannot verify that." in texts  # ordinary turns stay
    assert "Please open a new repair case for the stairwell light." not in texts
    assert "confirm" not in texts
    assert not any(
        "Check it before saving" in (text or "") or "Saved:" in (text or "") for text in texts
    )
