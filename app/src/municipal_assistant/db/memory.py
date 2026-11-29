"""In-memory user, audit and notice stores with the same contract as the PostgreSQL ones.

They back the API unit tests, which must not need the Docker stack, and are
shared by test packages in different folders, which is why they live here
rather than in a test helper. The running application always uses PostgreSQL
(`db/users.py`, `db/audit.py`, `db/notices.py`); the behaviour these classes imitate is
verified against PostgreSQL by tests/integration/test_postgres_store.py.
"""

import threading
from datetime import UTC, datetime

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError

from municipal_assistant.db.audit import MAX_FIELD_LENGTH, MAX_LIMIT, AuditEntry
from municipal_assistant.db.notices import UnknownUser, validate_notice
from municipal_assistant.db.users import (
    AuthResult,
    User,
    UserExists,
    normalise_username,
    validate_new_user,
)

# Cheap parameters: these stores exist for tests, not to protect real passwords.
_FAST_HASHER = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)


class InMemoryUserStore:
    def __init__(self) -> None:
        self._users: dict[str, tuple[User, str]] = {}
        self._lock = threading.Lock()
        self.fail_with: Exception | None = None  # set to simulate a database outage

    def _maybe_fail(self) -> None:
        if self.fail_with is not None:
            raise self.fail_with

    def create(self, username: str, password: str, role: str) -> User:
        self._maybe_fail()
        name = validate_new_user(username, password, role)
        with self._lock:
            if name in self._users:
                raise UserExists(name)
            user = User(name, role, True, datetime.now(UTC))  # ty: ignore[invalid-argument-type]
            self._users[name] = (user, _FAST_HASHER.hash(password))
        return user

    def get(self, username: str) -> User | None:
        self._maybe_fail()
        entry = self._users.get(normalise_username(username))
        return entry[0] if entry else None

    def list_users(self) -> list[User]:
        self._maybe_fail()
        return sorted((user for user, _ in self._users.values()), key=lambda u: u.created_at)

    def authenticate(self, username: str, password: str) -> AuthResult:
        self._maybe_fail()
        entry = self._users.get(normalise_username(username))
        if entry is None:
            return AuthResult(None, "unknown_user")
        user, password_hash = entry
        try:
            _FAST_HASHER.verify(password_hash, password)
        except VerificationError:
            return AuthResult(None, "wrong_password")
        if not user.active:
            return AuthResult(None, "inactive")
        return AuthResult(user, "ok")

    def set_active(self, username: str, active: bool) -> None:
        """Test helper: what an administrator's deactivation would do."""
        name = normalise_username(username)
        user, password_hash = self._users[name]
        self._users[name] = (
            User(user.username, user.role, active, user.created_at),
            password_hash,
        )


class InMemoryAuditLog:
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []
        self._lock = threading.Lock()
        self.fail_with: Exception | None = None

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
        if self.fail_with is not None:
            raise self.fail_with

        def cap(value: str | None) -> str | None:
            return value[:MAX_FIELD_LENGTH] if value is not None else None

        entry = AuditEntry(
            ts=datetime.now(UTC),
            request_id=request_id,
            actor=actor,
            role=role,
            action=action,
            target=cap(target),
            outcome=outcome,
            latency_ms=max(0, latency_ms) if latency_ms is not None else None,
            model_config=model_config,
        )
        with self._lock:
            self.entries.append(entry)

    def recent(self, limit: int = 100) -> list[AuditEntry]:
        limit = min(max(limit, 1), MAX_LIMIT)
        return list(reversed(self.entries))[:limit]


class InMemoryNoticeStore:
    """Acknowledgements keyed by (username, version); the first one is kept.

    Args:
        users: The user store, to refuse acknowledgements for unknown users as
            the PostgreSQL foreign key does. None accepts any username.
    """

    def __init__(self, users: InMemoryUserStore | None = None) -> None:
        self._users = users
        self.rows: dict[tuple[str, str], tuple[str, datetime]] = {}
        self._lock = threading.Lock()
        self.fail_with: Exception | None = None

    def has_acknowledged(self, username: str, version: str) -> bool:
        if self.fail_with is not None:
            raise self.fail_with
        return (normalise_username(username), version) in self.rows

    def acknowledge(self, username: str, version: str, sha256: str) -> bool:
        if self.fail_with is not None:
            raise self.fail_with
        validate_notice(version, sha256)
        name = normalise_username(username)
        if self._users is not None and self._users.get(name) is None:
            raise UnknownUser(name)
        with self._lock:
            if (name, version) in self.rows:
                return False
            self.rows[(name, version)] = (sha256, datetime.now(UTC))
        return True
