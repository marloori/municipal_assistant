"""The audit log: one row per security-relevant event, append-only.

The table refuses UPDATE, DELETE and TRUNCATE (a trigger in
infra/postgres/init.sql), so a record, once written, cannot be changed by the
application. Callers pass only safe values: never a password, a token, or
message text. Free-text fields are capped so a client cannot flood the log.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

MAX_FIELD_LENGTH = 200
MAX_LIMIT = 1000


@dataclass(frozen=True)
class AuditEntry:
    ts: datetime
    request_id: str
    actor: str
    role: str | None
    action: str
    target: str | None
    outcome: str
    latency_ms: int | None
    model_config: dict | None


class AuditStore(Protocol):
    """What the API needs from the audit log (PostgreSQL in production, memory in tests)."""

    def record(
        self,
        *,
        request_id: str,
        actor: str,
        action: str,
        outcome: str,
        role: str | None = None,
        target: str | None = None,
        latency_ms: int | None = None,
        model_config: dict | None = None,
    ) -> None: ...

    def recent(self, limit: int = 100) -> list[AuditEntry]: ...


def _cap(value: str | None) -> str | None:
    return value[:MAX_FIELD_LENGTH] if value is not None else None


class AuditLog:
    def __init__(self, pool: ConnectionPool) -> None:
        self._pool = pool

    def record(
        self,
        *,
        request_id: str,
        actor: str,
        action: str,
        outcome: str,
        role: str | None = None,
        target: str | None = None,
        latency_ms: int | None = None,
        model_config: dict | None = None,
    ) -> None:
        """Append one event. `actor` is the signed-in username, or "api"."""
        with self._pool.connection() as connection:
            connection.execute(
                "INSERT INTO audit_log (request_id, actor, role, action, target, outcome, "
                "latency_ms, model_config) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    _cap(request_id),
                    _cap(actor),
                    _cap(role),
                    _cap(action),
                    _cap(target),
                    _cap(outcome),
                    max(0, latency_ms) if latency_ms is not None else None,
                    Jsonb(model_config) if model_config is not None else None,
                ),
            )

    def recent(self, limit: int = 100) -> list[AuditEntry]:
        """The newest events first; `limit` is clamped to 1..1000."""
        limit = min(max(limit, 1), MAX_LIMIT)
        with self._pool.connection() as connection:
            rows = connection.execute(
                "SELECT ts, request_id, actor, role, action, target, outcome, latency_ms, "
                "model_config FROM audit_log ORDER BY ts DESC, id DESC LIMIT %s",
                (limit,),
            ).fetchall()
        return [AuditEntry(*row) for row in rows]
