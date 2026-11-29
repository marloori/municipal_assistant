"""The AI and data-protection notice: current version, its hash, the acknowledgement (D-023).

Before using the web UI, every user reads a short notice (they are using an AI
system; their data are processed under the GDPR) and acknowledges it. The
texts are two Markdown files served with the frontend:

    frontend/src/legal/ai-notice-<version>.md        the short notice (screen)
    frontend/src/legal/ai-notice-<version>-full.md   the full notice (modal)

A new text means a new version and new files: the old ones stay, so every
stored acknowledgement can be matched to the exact text by its SHA-256. A unit
test pins the hash of each published version.

Only the UI-only endpoints require the acknowledgement (`require_user` in
api/auth.py). The contract endpoints (/health, /documents, /chat) never do:
the tests call them without signing in (docs/technical-documentation.md §2.1).
"""

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from municipal_assistant.api.auth import (
    DATABASE_ERRORS,
    NOTICE_UNAVAILABLE,
    SIGN_IN_UNAVAILABLE,
    record_event,
    require_signed_in,
)
from municipal_assistant.db.users import User

logger = logging.getLogger(__name__)

# The version users must acknowledge. Bump it (v2, v3...) and add new files
# whenever the text changes; never edit the files of a published version.
NOTICE_VERSION = "v1"
NOTICE_OUTDATED = "notice_outdated"
_LEGAL_DIR = "legal"


@dataclass(frozen=True)
class Notice:
    """The notice in force: what the UI shows and what an acknowledgement refers to."""

    version: str
    sha256: str
    summary_url: str
    full_url: str


def notice_digest(summary: bytes, full: bytes) -> str:
    """SHA-256 of the two texts, so one value identifies everything the user was shown.

    The texts are hashed as UTF-8 with LF line endings (a Windows checkout with
    CRLF gives the same value), joined by one NUL byte: summary, NUL, full text.
    """

    def normalised(data: bytes) -> bytes:
        return data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")

    return hashlib.sha256(normalised(summary) + b"\x00" + normalised(full)).hexdigest()


def load_notice(frontend_dir: Path, version: str = NOTICE_VERSION) -> Notice | None:
    """The notice of `version`, read from the frontend folder.

    Returns:
        None when the frontend folder does not exist (an API-only deployment,
        or tests): the UI-only endpoints then answer 503, fail closed.

    Raises:
        FileNotFoundError: the frontend exists but a notice file is missing, a
            deployment error that must stop the app at start-up.
        UnicodeDecodeError: a notice file is not UTF-8.
    """
    if not frontend_dir.is_dir():
        return None
    summary_name = f"{_LEGAL_DIR}/ai-notice-{version}.md"
    full_name = f"{_LEGAL_DIR}/ai-notice-{version}-full.md"
    summary = (frontend_dir / summary_name).read_bytes()
    full = (frontend_dir / full_name).read_bytes()
    return Notice(
        version=version,
        sha256=notice_digest(summary, full),
        summary_url=summary_name,
        full_url=full_name,
    )


class NoticeOut(BaseModel):
    version: str
    sha256: str
    summary_url: str
    full_url: str


class Acknowledgement(BaseModel):
    """What the user saw: the version and hash that GET /api/notice returned."""

    model_config = ConfigDict(extra="forbid")

    version: str = Field(min_length=1, max_length=16)
    sha256: str = Field(min_length=1, max_length=64)


def _current(request: Request) -> Notice:
    notice = getattr(request.app.state, "notice", None)
    if notice is None:
        raise HTTPException(503, NOTICE_UNAVAILABLE)
    return notice


router = APIRouter()


@router.get("/api/notice", response_model=NoticeOut)
def get_notice(request: Request) -> NoticeOut:
    """The notice in force. Public: the texts are public too."""
    notice = _current(request)
    return NoticeOut(
        version=notice.version,
        sha256=notice.sha256,
        summary_url=notice.summary_url,
        full_url=notice.full_url,
    )


@router.post("/api/notice/acknowledge", status_code=204)
def acknowledge(
    body: Acknowledgement,
    request: Request,
    user: Annotated[User, Depends(require_signed_in)],
) -> Response:
    """Record that the signed-in user has read the notice in force.

    204 also when repeated. 409 `notice_outdated` when the version or the hash
    is not the current one: the page showed an old text and must reload it.
    """
    notice = _current(request)
    if body.version != notice.version or body.sha256 != notice.sha256:
        record_event(
            request, "notice_acknowledge", "denied:outdated", user=user, target=body.version
        )
        raise HTTPException(409, NOTICE_OUTDATED)
    store = request.app.state.services.notices
    if store is None:
        raise HTTPException(503, SIGN_IN_UNAVAILABLE)
    try:
        created = store.acknowledge(user.username, notice.version, notice.sha256)
    except DATABASE_ERRORS as error:
        logger.warning("Recording an acknowledgement failed: %s", type(error).__name__)
        raise HTTPException(503, SIGN_IN_UNAVAILABLE) from error
    record_event(
        request,
        "notice_acknowledge",
        "ok" if created else "duplicate",
        user=user,
        target=notice.version,
    )
    return Response(status_code=204)
