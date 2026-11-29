"""Administrator endpoints: users and the audit log (docs/ui-api.md, Step 4b).

Every route requires the admin role, checked on the server. Password hashes
never leave the user store: the response models have no field for them.
"""

import logging
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from municipal_assistant.api.auth import (
    DATABASE_ERRORS,
    SIGN_IN_UNAVAILABLE,
    record_event,
    require_roles,
)
from municipal_assistant.db.audit import MAX_LIMIT
from municipal_assistant.db.users import InvalidUser, User, UserExists

logger = logging.getLogger(__name__)

Admin = Annotated[User, Depends(require_roles("admin"))]


def _store(request: Request, name: str):
    """The user or audit store; 503 when the app runs without one."""
    store = getattr(request.app.state.services, name)
    if store is None:
        raise HTTPException(503, SIGN_IN_UNAVAILABLE)
    return store


class NewUser(BaseModel):
    username: str = Field(max_length=200)
    password: str = Field(max_length=2048)
    role: str = Field(max_length=32)


class UserOut(BaseModel):
    username: str
    role: str
    active: bool
    created_at: datetime


class AuditOut(BaseModel):
    ts: datetime
    actor: str
    role: str | None
    action: str
    target: str | None
    outcome: str
    latency_ms: int | None


def _user_out(user: User) -> UserOut:
    return UserOut(
        username=user.username, role=user.role, active=user.active, created_at=user.created_at
    )


router = APIRouter()


@router.get("/api/admin/users", response_model=list[UserOut])
def list_users(request: Request, admin: Admin) -> list[UserOut]:
    try:
        users = _store(request, "users").list_users()
    except DATABASE_ERRORS as error:
        logger.warning("Listing users failed: %s", type(error).__name__)
        raise HTTPException(503, SIGN_IN_UNAVAILABLE) from error
    return [_user_out(user) for user in users]


@router.post("/api/admin/users", status_code=201, response_model=UserOut)
def create_user(body: NewUser, request: Request, admin: Admin) -> UserOut:
    """201 with the user; 409 if the username is taken; 422 with the broken rule."""
    try:
        user = _store(request, "users").create(body.username, body.password, body.role)
    except InvalidUser as error:
        record_event(request, "user_create", "denied:invalid", user=admin)
        raise HTTPException(422, str(error)) from error
    except UserExists as error:
        record_event(request, "user_create", "denied:exists", user=admin, target=str(error))
        raise HTTPException(409, "A user with this username already exists.") from error
    except DATABASE_ERRORS as error:
        logger.warning("Creating a user failed: %s", type(error).__name__)
        raise HTTPException(503, SIGN_IN_UNAVAILABLE) from error
    record_event(request, "user_create", "ok", user=admin, target=f"{user.username} ({user.role})")
    return _user_out(user)


@router.get("/api/admin/audit", response_model=list[AuditOut])
def audit_log(
    request: Request, admin: Admin, limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 100
) -> list[AuditOut]:
    """The newest audit records first."""
    try:
        entries = _store(request, "audit").recent(limit)
    except DATABASE_ERRORS as error:
        logger.warning("Reading the audit log failed: %s", type(error).__name__)
        raise HTTPException(503, SIGN_IN_UNAVAILABLE) from error
    return [
        AuditOut(
            ts=e.ts,
            actor=e.actor,
            role=e.role,
            action=e.action,
            target=e.target,
            outcome=e.outcome,
            latency_ms=e.latency_ms,
        )
        for e in entries
    ]
