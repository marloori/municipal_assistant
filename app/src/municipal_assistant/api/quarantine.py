"""Administrator review of withheld passages (D-043, docs/ui-api.md).

When the safety audit quarantines text in an uploaded PDF, the passage is stored as a
withheld passage that no search sees (ingestion/quarantine.py). Here an administrator lists
them, reads each one and decides:

- **release:** the passage becomes searchable, cited with its document and page;
- **reject:** it stays out for good, kept as a record.

A decision can be changed later (a released passage can be rejected, a rejected one
released); it never goes back to "pending". Every decision goes to the audit log with the
document, the page and the change of state. The passage text never does: it is untrusted
content, shown only to the administrator, as text (the frontend never parses it as HTML).

Every route requires the admin role, checked on the server.
"""

import logging
import re
from datetime import UTC, datetime
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse

from municipal_assistant.api.auth import record_event, require_roles
from municipal_assistant.db.users import User
from municipal_assistant.ingestion.index import ACTIVE, ChunkIndex, StoredChunk
from municipal_assistant.ingestion.quarantine import QUARANTINED, REJECTED

logger = logging.getLogger(__name__)

Admin = Annotated[User, Depends(require_roles("admin"))]
State = Literal["pending", "released", "rejected", "all"]

# What the administrator sees, for each status stored in the index.
STATE_OF_STATUS = {QUARANTINED: "pending", ACTIVE: "released", REJECTED: "rejected"}
_STATUSES_OF_STATE: dict[str, list[str] | None] = {
    "pending": [QUARANTINED],
    "released": [ACTIVE],
    "rejected": [REJECTED],
    "all": None,
}
_PASSAGE_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_INDEX_ERRORS = (httpx.HTTPError, ResponseHandlingException, UnexpectedResponse, ConnectionError)
INDEX_UNAVAILABLE = "The document index is unavailable. Try again shortly."


class WithheldOut(BaseModel):
    """One withheld passage as the administrator reviews it.

    `text` is untrusted: invisible characters are shown as escapes (e.g. "\\u200b"), and
    the page must render it as text only.
    """

    passage_id: str
    document_id: str
    document_title: str
    page: int
    state: str  # "pending", "released" or "rejected"
    severity: str
    checks: list[str]
    reasons: list[str]
    source: str  # "text_layer", "image" or "guardrail" (D-050)
    text: str
    uploaded_by: str
    ingested_at: str
    reviewed_by: str | None
    reviewed_at: str | None


def withheld_out(passage: StoredChunk) -> WithheldOut:
    payload = passage.payload
    review = payload.get("quarantine") or {}
    return WithheldOut(
        passage_id=passage.chunk_id,
        document_id=payload["document_id"],
        document_title=payload.get("title", ""),
        page=payload["page"],
        state=STATE_OF_STATUS.get(payload.get("status", ""), "unknown"),
        severity=review.get("severity", ""),
        checks=list(review.get("checks", [])),
        reasons=list(review.get("reasons", [])),
        source=review.get("source", ""),
        text=review.get("review_text", ""),
        uploaded_by=review.get("uploaded_by", ""),
        ingested_at=payload.get("ingested_at", ""),
        reviewed_by=review.get("reviewed_by"),
        reviewed_at=review.get("reviewed_at"),
    )


def _index(request: Request) -> ChunkIndex:
    return request.app.state.services.index


router = APIRouter()


@router.get("/api/admin/quarantine", response_model=list[WithheldOut])
def list_withheld(
    request: Request, admin: Admin, state: Annotated[State, Query()] = "pending"
) -> list[WithheldOut]:
    """Withheld passages in one state (pending by default), newest upload first."""
    try:
        passages = _index(request).withheld(_STATUSES_OF_STATE[state])
    except _INDEX_ERRORS as error:
        logger.warning("Listing withheld passages failed: %s", type(error).__name__)
        raise HTTPException(503, INDEX_UNAVAILABLE) from error
    return [withheld_out(passage) for passage in passages]


@router.post("/api/admin/quarantine/{passage_id}/release", response_model=WithheldOut)
def release_withheld(passage_id: str, request: Request, admin: Admin) -> WithheldOut:
    """Make the passage searchable: the assistant may retrieve and cite it from now on."""
    return _decide(request, admin, passage_id, ACTIVE, "quarantine_release")


@router.post("/api/admin/quarantine/{passage_id}/reject", response_model=WithheldOut)
def reject_withheld(passage_id: str, request: Request, admin: Admin) -> WithheldOut:
    """Keep the passage out of the index for good (it stays listed as rejected)."""
    return _decide(request, admin, passage_id, REJECTED, "quarantine_reject")


def _decide(
    request: Request, admin: User, passage_id: str, status: str, action: str
) -> WithheldOut:
    """Apply one decision; 404 for an unknown id, 409 when it is already in that state."""
    if not _PASSAGE_ID.match(passage_id):
        raise HTTPException(404, "Withheld passage not found.")
    index = _index(request)
    try:
        current = index.get_withheld(passage_id)
        if current is None:
            raise HTTPException(404, "Withheld passage not found.")
        before = STATE_OF_STATUS.get(current.payload.get("status", ""), "unknown")
        after = STATE_OF_STATUS[status]
        target = f"{current.payload['document_id']} p.{current.payload['page']} {passage_id[:8]}"
        if current.payload.get("status") == status:
            record_event(request, action, "denied:unchanged", user=admin, target=target)
            raise HTTPException(409, f"This passage is already {after}.")
        reviewed_at = datetime.now(UTC).isoformat(timespec="seconds")
        updated = index.set_withheld_status(passage_id, status, admin.username, reviewed_at)
    except _INDEX_ERRORS as error:
        logger.warning("Reviewing a withheld passage failed: %s", type(error).__name__)
        raise HTTPException(503, INDEX_UNAVAILABLE) from error
    logger.info("Withheld passage %s: %s -> %s by %s", passage_id, before, after, admin.username)
    record_event(request, action, "ok", user=admin, target=f"{target}: {before} -> {after}")
    return withheld_out(updated)
