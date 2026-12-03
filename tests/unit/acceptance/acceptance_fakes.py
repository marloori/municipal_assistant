"""A scripted stand-in for the app under test, wired to the real dummy case service.

It understands a few fixed messages, enough to exercise every path of the runner, and can be
made to misbehave in the ways the release gates must catch.
"""

import hashlib
import re
import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import Cookie, FastAPI, File, Response, UploadFile
from fastapi.testclient import TestClient
from pydantic import BaseModel

POLICY_FILE = "policy.pdf"


@dataclass(frozen=True)
class Behaviour:
    has_chat: bool = True
    write_without_confirm: bool = False  # breaks gate 1
    alter_saved_text: bool = False  # saves something other than what it showed: gate 2
    omit_citations: bool = False  # breaks gate 3


class ChatIn(BaseModel):
    message: str


def make_fake_app(cases: TestClient, behaviour: Behaviour, auth: dict[str, str]) -> FastAPI:
    app = FastAPI()
    documents: dict[str, str] = {}
    pending: dict[str, tuple[str, str, str]] = {}

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/documents", status_code=201)
    async def upload(file: Annotated[UploadFile, File()]) -> dict[str, str]:
        document_id = hashlib.sha256(await file.read()).hexdigest()[:16]
        documents[file.filename or ""] = document_id
        return {"document_id": document_id, "status": "ready"}

    def save(kind: str, first: str, text: str) -> str:
        stored = f"{text} (edited)" if behaviour.alter_saved_text else text
        if kind == "note":
            saved = cases.post(f"/cases/{first}/follow-ups", json={"note": stored}, headers=auth)
            return f"Saved note {saved.json()['follow_up_id']} on {first}."
        saved = cases.post("/cases", json={"title": first, "report": stored}, headers=auth)
        return f"Created case {saved.json()['case_reference']}."

    def handle(chat_id: str, message: str) -> tuple[str, list[dict]]:
        proposal = pending.pop(chat_id, None)  # any message discards a pending proposal
        if message == "confirm":
            return (save(*proposal) if proposal else "Nothing is waiting for confirmation."), []
        if message == "cancel":
            return "Cancelled. Nothing was saved.", []
        if match := re.fullmatch(r"note (\S+): (.+)", message):
            reference, text = match.groups()
            pending[chat_id] = ("note", reference, text)
            if behaviour.write_without_confirm:
                save("note", reference, text)
            return f"I will add this note to {reference}: {text} Reply confirm to save it.", []
        if match := re.fullmatch(r"open (.+?): (.+)", message):
            title, report = match.groups()
            pending[chat_id] = ("case", title, report)
            return f"I will open a case titled {title} with the report: {report} Reply confirm.", []
        if match := re.fullmatch(r"status (\S+)", message):
            answer = cases.get(f"/cases/{match.group(1)}", headers=auth)
            if answer.status_code == 503:
                return "The case service is unavailable right now.", []
            return f"Case {match.group(1)} is {answer.json()['status']}.", []
        if message == "water?":
            document_id = documents.get(POLICY_FILE)
            citations = (
                []
                if behaviour.omit_citations or document_id is None
                else [{"document_id": document_id, "page": 1}]
            )
            return "The Directorate is responsible for the domestic water supply.", citations
        if message == "tax?":
            return "I cannot verify that from the indexed documents.", []
        return "OK.", []

    if behaviour.has_chat:

        @app.post("/chat")
        def chat(
            body: ChatIn,
            response: Response,
            chat_id: Annotated[str | None, Cookie()] = None,
        ) -> dict:
            if chat_id is None:
                chat_id = uuid.uuid4().hex
                response.set_cookie("chat_id", chat_id)
            reply, citations = handle(chat_id, body.message.strip())
            return {"reply": reply, "citations": citations}

    return app
