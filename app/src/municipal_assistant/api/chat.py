"""`POST /chat` (contract) and `POST /api/chat/reset` (docs/ui-api.md; D-029).

`POST /chat` takes `{"message": "..."}` and returns `{reply, citations}`, plus the UI
fields `proposal`, `write_result` and `case_reference`. It is unauthenticated, as the
Delivery Pack requires: the tests call it without signing in. A signed-in user's role
selects the tools (a resident gets only the policy search, D-028); an anonymous caller
gets the staff tools, the documented gap of the contract API (technical documentation §5).

One turn, in order:
1. The `chat_id` cookie selects the chat; a missing, unknown or expired one starts a
   new chat with a new server-made id (`ChatSessions`).
2. The confirm flow runs first (D-026): `confirm` or `cancel` is answered by code, and
   any other message discards a pending proposal.
3. Otherwise the agent answers (D-028). A proposal it makes is stored for the chat,
   shown word for word, and executed only by a later `confirm`.
4. The turn is audited (never its text): `chat` with the agent's outcome, or
   `chat_confirm` with the confirm flow's outcome and the saved record's id.

With tracing on, the turn is a `chat.turn` span in its chat's trace, and the response
carries `X-Trace-Id` (api/trace_context.py, docs/tracing.md).

When a letter is attached to the chat (`POST /api/letters/explain`, D-048), the agent sees
it with every message; `chat_cookie` and `agent_turn` are shared with that endpoint.
"""

import logging
from contextlib import nullcontext
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from municipal_assistant.agent.confirm import DISCARDED, FAILED_OUTCOMES, Handled
from municipal_assistant.agent.proposals import Proposal, proposal_payload
from municipal_assistant.api.auth import optional_user, record_event
from municipal_assistant.api.sessions import CHAT_COOKIE
from municipal_assistant.api.trace_context import TurnTrace, end_conversation, traced_turn
from municipal_assistant.db.users import User
from municipal_assistant.tracing import private_payloads

logger = logging.getLogger(__name__)

router = APIRouter()

MESSAGE_MAX = 4000


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: Annotated[str, Field(min_length=1, max_length=MESSAGE_MAX)]


class CitationOut(BaseModel):
    document_id: str
    page: int


class ChatResponse(BaseModel):
    reply: str
    citations: list[CitationOut]
    proposal: dict[str, str] | None = None
    write_result: dict[str, str] | None = None
    case_reference: str | None = None


def chat_cookie(request: Request, response: Response) -> str:
    """The chat of this request's cookie; a new chat (and a new cookie) when there is none."""
    services = request.app.state.services
    chat_id, is_new = services.chat_sessions.resolve(request.cookies.get(CHAT_COOKIE))
    if is_new:
        response.set_cookie(
            CHAT_COOKIE,
            chat_id,
            path="/",
            httponly=True,
            samesite="lax",
            secure=request.app.state.auth.cookie_secure,
        )
    return chat_id


def agent_turn(
    request: Request,
    chat_id: str,
    user: User | None,
    message: str,
    turn: TurnTrace,
    *,
    discarded: Proposal | None = None,
    action: str = "chat",
) -> ChatResponse:
    """Answer `message` with the agent, store its proposal, audit and remember the turn.

    The chat's letter, if any, goes with the message (D-048).

    Args:
        discarded: A pending proposal this message discarded: said in the reply.
        action: The audit action (`chat`, or `explain_letter` for the letter's first turn).
    """
    services = request.app.state.services
    model_config = services.model_config or None
    if discarded is not None:
        record_event(request, "chat_confirm", "discarded", user=user, model_config=model_config)
        turn.span.add_event("proposal.discarded", {"proposal": discarded.kind})
    history = services.chat_sessions.history(chat_id)
    letter = services.chat_sessions.letter(chat_id)
    answer = services.agent.run(message, history, user.role if user else None, letter=letter)
    reply = f"{DISCARDED} {answer.reply}" if discarded is not None else answer.reply
    if answer.proposal is not None:
        services.proposals.put(chat_id, answer.proposal)
    result = ChatResponse(
        reply=reply,
        citations=[CitationOut.model_validate(c) for c in answer.contract_citations()],
        proposal=proposal_payload(answer.proposal) if answer.proposal else None,
        case_reference=answer.case_reference,
    )
    record_event(
        request,
        action,
        answer.outcome,
        user=user,
        target=answer.case_reference,
        model_config=model_config,
    )
    turn.finish(
        path="agent",
        outcome=answer.outcome,
        reply=reply,
        failed=answer.outcome.startswith(("stopped:", "error:")),
        attributes={
            "chat.citations": len(answer.citations),
            "chat.proposal": answer.proposal.kind if answer.proposal else None,
            "case.reference": answer.case_reference,
            "chat.letter": letter is not None,
        },
    )
    # Turns answered by code (a proposal, a confirm, a cancel) stay out of the history. Given
    # their texts, or even neutral notes about them, the model copied their form and wrote a
    # "proposal" without calling the tool (Step 7b browser check, D-033).
    if answer.proposal is None:
        services.chat_sessions.append(chat_id, message, reply)
    return result


@router.post("/chat", response_model=ChatResponse)
def chat(request: Request, body: ChatRequest, response: Response) -> ChatResponse:
    """One chat turn (sync: FastAPI runs it in a worker thread, like the model call)."""
    services = request.app.state.services
    if services.agent is None:
        raise HTTPException(503, "The assistant is not configured.")
    user = optional_user(request)
    model_config = services.model_config or None
    chat_id = chat_cookie(request, response)
    # A chat with a letter keeps every text out of the traces, the turn's own span included:
    # the message and the reply may quote the letter (D-048).
    private = services.chat_sessions.letter(chat_id) is not None

    with (
        private_payloads() if private else nullcontext(),
        traced_turn(request, response, chat_id, user, body.message) as turn,
    ):
        step = services.confirm_flow().handle(chat_id, body.message)
        if isinstance(step, Handled):
            result = ChatResponse(
                reply=step.reply,
                citations=[],
                proposal=proposal_payload(step.pending) if step.pending else None,
                write_result=step.write_result.payload() if step.write_result else None,
                case_reference=step.case_reference,
            )
            target = step.write_result.id if step.write_result else step.case_reference
            record_event(
                request,
                "chat_confirm",
                step.outcome,
                user=user,
                target=target,
                model_config=model_config,
            )
            # Answered by code: kept out of the history (D-033).
            turn.finish(
                path="confirm",
                outcome=step.outcome,
                reply=step.reply,
                failed=step.outcome in FAILED_OUTCOMES,
                attributes={"case.reference": step.case_reference},
            )
        else:
            result = agent_turn(
                request, chat_id, user, body.message, turn, discarded=step.discarded
            )
    return result


@router.post("/api/chat/reset", status_code=204)
def reset_chat(request: Request) -> Response:
    """Forget the chat and its pending proposal, and clear the cookie (anyone; idempotent)."""
    services = request.app.state.services
    chat_id = request.cookies.get(CHAT_COOKIE)
    if chat_id:
        services.chat_sessions.clear(chat_id)
        services.proposals.clear(chat_id)
        end_conversation(request, chat_id)
    response = Response(status_code=204)
    response.delete_cookie(
        CHAT_COOKIE,
        path="/",
        httponly=True,
        samesite="lax",
        secure=request.app.state.auth.cookie_secure,
    )
    return response
