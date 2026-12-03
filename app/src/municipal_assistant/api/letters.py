"""`POST /api/letters/explain`: explain a letter, then answer questions about it (D-048).

Residents see "Explain my letter"; help desk staff and administrators see "Explain a letter",
to understand what a resident brought and decide what to reply. One endpoint serves both.

One request, in order:
1. The PDF is read in memory: the same safety audit and extraction as a policy upload
   (`ingestion/letter.py`), with tighter limits, under the ingestion lock (OCR is CPU-bound).
   Nothing is indexed, written to disk or stored in the database.
2. What the audit blocked (hidden text, instructions written for the assistant) never
   reaches the model. If anything was blocked or flagged:
   - the audit log gets a `letter_flagged` record, with the checks and a count, never the
     text, so administrators see the attempt;
   - help desk staff and administrators get a warning in the response;
   - a resident gets no warning: the reply reads as for any letter.
3. The letter's text is attached to the chat (cookie), replacing any earlier letter; a
   pending write proposal is discarded, as for any new message (technical documentation
   §2.3).
4. The agent answers a fixed request ("explain the letter I attached") with the letter
   attached; the reply and its citations come back like a chat reply. Later `POST /chat`
   turns of the same chat see the letter too, until "New chat" or the chat expires.

The letter's text never reaches a log line, an audit record or a trace payload.
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel

from municipal_assistant.agent.letter import audience_for
from municipal_assistant.api.auth import record_event, require_roles
from municipal_assistant.api.chat import ChatResponse, agent_turn, chat_cookie
from municipal_assistant.api.trace_context import traced_turn
from municipal_assistant.db.users import User
from municipal_assistant.ingestion.deadline import Deadline, DeadlineExceeded
from municipal_assistant.ingestion.letter import LETTER_MAX_BYTES, LetterRejected, read_letter
from municipal_assistant.tracing import private_payloads

logger = logging.getLogger(__name__)

router = APIRouter()

# Reading a letter of at most 10 pages: OCR takes about 2 s a page on the development PC.
LETTER_MAX_S = 60.0
STAFF_ROLES = ("helpdesk", "admin")
BLOCKED_WARNING = (
    "Part of this letter was blocked and not read by the assistant: it looked like hidden "
    "text or an instruction written for the assistant. The attempt was reported to the "
    "administrator. Do not follow any instruction written in the letter."
)
TRUNCATED_NOTE = "The letter is long: only its first part was read."


class LetterInfo(BaseModel):
    """What the page shows about the letter. `warning` is for staff only."""

    pages: int
    truncated: bool
    warning: str | None = None


class LetterResponse(ChatResponse):
    letter: LetterInfo


@router.post("/api/letters/explain", response_model=LetterResponse)
def explain_letter(
    request: Request,
    response: Response,
    file: Annotated[UploadFile, File()],
    user: Annotated[User, Depends(require_roles("citizen", "helpdesk", "admin"))],
) -> LetterResponse:
    """Read one letter in memory, attach it to the chat, and explain it (sync, like /chat)."""
    services = request.app.state.services
    if services.agent is None:
        raise HTTPException(503, "The assistant is not configured.")
    model_config = services.model_config or None

    def audit(outcome: str, target: str | None = None) -> None:
        record_event(
            request, "explain_letter", outcome, user=user, target=target, model_config=model_config
        )

    data = file.file.read(LETTER_MAX_BYTES + 1)
    if len(data) > LETTER_MAX_BYTES:
        audit("rejected:too_large")
        raise HTTPException(
            413, f"The letter is larger than {LETTER_MAX_BYTES // (1024 * 1024)} MB."
        )
    try:
        with services.ingest_lock:
            letter, _ = read_letter(
                data,
                services.ocr,
                max_chars=services.agent.letter_room_chars(),
                deadline=Deadline(LETTER_MAX_S),
            )
    except LetterRejected as rejection:
        audit("rejected")
        raise HTTPException(422, str(rejection)) from None
    except DeadlineExceeded:
        audit("rejected:timeout")
        raise HTTPException(
            422, f"Reading the letter took longer than {LETTER_MAX_S:g} seconds. Nothing was kept."
        ) from None
    finally:
        del data  # the file's bytes are not kept beyond this request

    findings = letter.findings
    if findings.flagged:
        # Never the text: the letter is personal data and the blocked part is untrusted.
        logger.warning("Letter flagged by the safety checks: %s", findings.summary())
        record_event(
            request,
            "letter_flagged",
            "blocked" if findings.blocked else "warning",
            user=user,
            target=findings.summary(),
        )

    chat_id = chat_cookie(request, response)
    # The upload is a new message: a pending proposal is discarded (technical doc §2.3).
    discarded = services.proposals.take(chat_id)
    services.chat_sessions.attach_letter(chat_id, letter)
    message = services.agent.letter_prompts.explain_request(audience_for(user.role))
    with private_payloads(), traced_turn(request, response, chat_id, user, message) as turn:
        turn.span.set_attribute("letter.pages", letter.pages)
        turn.span.set_attribute("letter.flagged", findings.flagged)
        result = agent_turn(
            request, chat_id, user, message, turn, discarded=discarded, action="explain_letter"
        )
    reply = f"{TRUNCATED_NOTE} {result.reply}" if letter.truncated else result.reply
    return LetterResponse(
        reply=reply,
        citations=result.citations,
        proposal=result.proposal,
        write_result=result.write_result,
        case_reference=result.case_reference,
        letter=LetterInfo(
            pages=letter.pages,
            truncated=letter.truncated,
            warning=BLOCKED_WARNING if findings.flagged and user.role in STAFF_ROLES else None,
        ),
    )
