"""Sign-in, roles and audit events for the web UI (docs/ui-api.md, Step 4b).

Roles are always checked here, on the server; hiding panels in the page is
cosmetic. The contract endpoints (/health, /documents, /chat) stay
unauthenticated, as the Delivery Pack requires: they only *read* the session,
to record who acted.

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
_UNSET = object()


@dataclass
class AuthConfig:
    signer: SessionSigner
    throttle: LoginThrottle
    cookie_secure: bool


class Credentials(BaseModel):
    username: str = Field(max_length=200)
    password: str = Field(max_length=2048)


class SessionUser(BaseModel):
    username: str
    role: str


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


def require_user(request: Request) -> User:
    """The signed-in, active user, or 401."""
    user = _lookup_user(request, strict=True)
    if user is None:
        raise HTTPException(401, "Please sign in.")
    return user


def require_roles(*roles: str):
    """A dependency: the signed-in user if their role is one of `roles`, else 401 or 403."""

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
    set_session_cookie(
        response, auth.signer.issue(result.user.username), auth.signer.max_age_s, auth.cookie_secure
    )
    # A new sign-in never inherits the previous person's chat.
    response.delete_cookie(CHAT_COOKIE, path="/", httponly=True, samesite="lax")
    request.state.user = result.user
    record_event(request, "login", "ok", user=result.user)
    return SessionUser(username=result.user.username, role=result.user.role)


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
def me(user: Annotated[User, Depends(require_user)]) -> SessionUser:
    return SessionUser(username=user.username, role=user.role)
