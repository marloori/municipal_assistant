"""Sign-in, roles, the notice gate and audit events for the web UI (docs/ui-api.md).

Roles are always checked here, on the server; hiding panels in the page is
cosmetic. The contract endpoints (/health, /documents, /chat) stay
unauthenticated, as the Delivery Pack requires: they only *read* the session,
to record who acted.

Two dependencies give the signed-in user:

* `require_user`, the default for every UI-only endpoint: signed in *and*
  the current information notice acknowledged (D-023), else 403
  `notice_required`. `require_roles` builds on it.
* `require_signed_in`, without the notice check: only for the endpoints a
  user needs before acknowledging (`/api/auth/me`, `/api/notice/acknowledge`).

Messages are safe to show: one 401 for every failed sign-in, whatever the
reason. The reason goes to the audit log only, and the typed username is not
recorded when no such user exists, because people sometimes type their
password into the username field.
"""

import logging
import math
import time
from dataclasses import dataclass
from typing import Annotated, cast

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from municipal_assistant.api.sessions import (
    CHAT_COOKIE,
    SESSION_COOKIE,
    LoginThrottle,
    SessionSigner,
    clear_cookies,
    set_session_cookie,
)
from municipal_assistant.db.users import User, normalise_username

logger = logging.getLogger(__name__)

# Every failure of the database client, connection timeouts included.
DATABASE_ERRORS = (psycopg.Error,)
NOT_RECOGNISED = "Username or password not recognised."
SIGN_IN_UNAVAILABLE = "Sign-in is temporarily unavailable. Please try again shortly."
# A code, not a sentence: the page reacts to it by showing the notice screen.
NOTICE_REQUIRED = "notice_required"
NOTICE_UNAVAILABLE = "The information notice is unavailable, so the assistant cannot be used now."
_UNSET = object()


@dataclass
class AuthConfig:
    signer: SessionSigner
    throttle: LoginThrottle
    cookie_secure: bool


class Credentials(BaseModel):
    username: str = Field(max_length=200)
    password: str = Field(max_length=2048)


class NoticeState(BaseModel):
    """Whether the user has acknowledged the notice in force."""

    version: str
    acknowledged: bool


class SessionUser(BaseModel):
    username: str
    role: str
    # None only when the app has no notice to show (no frontend deployed).
    notice: NoticeState | None


def _services(request: Request):
    return request.app.state.services


def _auth(request: Request) -> AuthConfig:
    return request.app.state.auth


def _lookup_user(request: Request, strict: bool) -> User | None:
    """The active user behind the session cookie, re-read from the store.

    `strict` decides what a database failure means: an error (503) for
    endpoints that need the user, or "anonymous" for the contract endpoints,
    which must keep working without the database.
    """
    cached = getattr(request.state, "user", _UNSET)
    if cached is not _UNSET:
        return cast(User | None, cached)
    users = _services(request).users
    token = request.cookies.get(SESSION_COOKIE)
    username = _auth(request).signer.read(token) if token else None
    user = None
    if username is not None and users is not None:
        try:
            found = users.get(username)
        except DATABASE_ERRORS as error:
            logger.warning("User lookup failed: %s", type(error).__name__)
            if strict:
                raise HTTPException(503, SIGN_IN_UNAVAILABLE) from error
            return None
        user = found if found is not None and found.active else None
    request.state.user = user
    return user


def optional_user(request: Request) -> User | None:
    """The signed-in user, or None (also when the database is down)."""
    return _lookup_user(request, strict=False)


def require_signed_in(request: Request) -> User:
    """The signed-in, active user, or 401. No notice check: see the module docstring."""
    user = _lookup_user(request, strict=True)
    if user is None:
        raise HTTPException(401, "Please sign in.")
    return user


def notice_state(request: Request, user: User) -> NoticeState | None:
    """Whether `user` has acknowledged the notice in force, read once per request.

    Returns None when the app has no notice (no frontend deployed).

    Raises:
        HTTPException: 503 when the acknowledgement store is unavailable.
    """
    notice = getattr(request.app.state, "notice", None)
    if notice is None:
        return None
    cached = getattr(request.state, "notice_state", None)
    if isinstance(cached, NoticeState):
        return cached
    store = _services(request).notices
    if store is None:
        raise HTTPException(503, SIGN_IN_UNAVAILABLE)
    try:
        acknowledged = store.has_acknowledged(user.username, notice.version)
    except DATABASE_ERRORS as error:
        logger.warning("Notice lookup failed: %s", type(error).__name__)
        raise HTTPException(503, SIGN_IN_UNAVAILABLE) from error
    state = NoticeState(version=notice.version, acknowledged=acknowledged)
    request.state.notice_state = state
    return state


def require_user(request: Request, user: Annotated[User, Depends(require_signed_in)]) -> User:
    """The signed-in user who has acknowledged the notice in force.

    401 when not signed in, 403 `notice_required` before the acknowledgement,
    and 503 when there is no notice to acknowledge (fail closed).
    """
    state = notice_state(request, user)
    if state is None:
        raise HTTPException(503, NOTICE_UNAVAILABLE)
    if not state.acknowledged:
        raise HTTPException(403, NOTICE_REQUIRED)
    return user


def require_roles(*roles: str):
    """A dependency: the user of `require_user` if their role is one of `roles`, else 403."""

    def dependency(user: Annotated[User, Depends(require_user)]) -> User:
        if user.role not in roles:
            raise HTTPException(403, "Not allowed for your role.")
        return user

    return dependency


def record_event(
    request: Request,
    action: str,
    outcome: str,
    *,
    user: User | None = None,
    target: str | None = None,
    model_config: dict | None = None,
) -> None:
    """Append an audit record for this request; a failing audit log never fails the request.

    The failure is logged as an error (without the record's content), so it
    is visible to the operator instead of being swallowed.
    """
    audit = _services(request).audit
    if audit is None:
        return
    started = getattr(request.state, "started", None)
    try:
        audit.record(
            request_id=getattr(request.state, "request_id", "-"),
            actor=user.username if user else "api",
            role=user.role if user else None,
            action=action,
            outcome=outcome,
            target=target,
            latency_ms=int((time.perf_counter() - started) * 1000) if started else None,
            model_config=model_config,
        )
    except Exception as error:  # logged below: the audit must not take the request down
        logger.error("Audit write failed (%s): %s %s", type(error).__name__, action, outcome)


router = APIRouter()


@router.post("/api/auth/login", response_model=SessionUser)
def login(body: Credentials, request: Request, response: Response) -> SessionUser:
    """Check the credentials; on success set the session cookie and start a new chat."""
    users = _services(request).users
    auth = _auth(request)
    if users is None:
        raise HTTPException(503, SIGN_IN_UNAVAILABLE)
    key = normalise_username(body.username)
    retry_after = auth.throttle.retry_after(key)
    if retry_after is not None:
        record_event(request, "login", "denied:throttled")
        raise HTTPException(
            429,
            "Too many failed sign-in attempts. Please try again later.",
            headers={"Retry-After": str(math.ceil(retry_after))},
        )
    try:
        result = users.authenticate(body.username, body.password)
    except DATABASE_ERRORS as error:
        logger.warning("Authentication failed: %s", type(error).__name__)
        raise HTTPException(503, SIGN_IN_UNAVAILABLE) from error
    if result.user is None:
        auth.throttle.failure(key)
        target = None if result.reason == "unknown_user" else key
        record_event(request, "login", f"denied:{result.reason}", target=target)
        raise HTTPException(401, NOT_RECOGNISED)
    auth.throttle.success(key)
    # Read before the cookie is set: if it fails (503), the user is not signed in half-way.
    notice = notice_state(request, result.user)
    set_session_cookie(
        response, auth.signer.issue(result.user.username), auth.signer.max_age_s, auth.cookie_secure
    )
    # A new sign-in never inherits the previous person's chat.
    response.delete_cookie(CHAT_COOKIE, path="/", httponly=True, samesite="lax")
    request.state.user = result.user
    record_event(request, "login", "ok", user=result.user)
    return SessionUser(username=result.user.username, role=result.user.role, notice=notice)


@router.post("/api/auth/logout", status_code=204)
def logout(request: Request) -> Response:
    """Delete the session and chat cookies; idempotent (204 even when not signed in)."""
    user = optional_user(request)
    response = Response(status_code=204)
    clear_cookies(response, _auth(request).cookie_secure)
    if user is not None:
        record_event(request, "logout", "ok", user=user)
    return response


@router.get("/api/auth/me", response_model=SessionUser)
def me(request: Request, user: Annotated[User, Depends(require_signed_in)]) -> SessionUser:
    """The signed-in user, with the notice state the page needs to choose its screen."""
    return SessionUser(username=user.username, role=user.role, notice=notice_state(request, user))
