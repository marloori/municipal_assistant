"""Acknowledgements of the AI and data-protection notice (D-023).

A user acknowledges each notice version once. The row keeps the SHA-256 of the
text they were shown, so the Council can prove which text it was. The table is
append-only (a trigger in infra/postgres/init.sql), like the audit log.

This is an acknowledgement, not a consent: the Council processes the data for
a public task (GDPR Art. 6(1)(e)), so the service does not depend on the
user's consent (Recital 43).
"""

import re
from typing import Protocol

from psycopg_pool import ConnectionPool

from municipal_assistant.db.users import normalise_username

# The same rules as the CHECK constraints of the table.
NOTICE_VERSION_PATTERN = re.compile(r"^v[1-9][0-9]{0,3}$")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


class InvalidNotice(ValueError):
    """The version or the SHA-256 has the wrong format."""


class UnknownUser(LookupError):
    """No user with this username: there is nobody to record an acknowledgement for."""


def validate_notice(version: str, sha256: str) -> None:
    """Raise `InvalidNotice` unless `version` is like "v1" and `sha256` is 64 hex digits."""
    if not NOTICE_VERSION_PATTERN.match(version):
        raise InvalidNotice(f"Notice version must look like 'v1', got {version!r}")
    if not SHA256_PATTERN.match(sha256):
        raise InvalidNotice("Notice SHA-256 must be 64 lower-case hexadecimal digits")


class NoticeStore(Protocol):
    """What the API needs from the acknowledgement store (PostgreSQL, or memory in tests)."""

    def has_acknowledged(self, username: str, version: str) -> bool: ...

    def acknowledge(self, username: str, version: str, sha256: str) -> bool: ...


class NoticeRepository:
    def __init__(self, pool: ConnectionPool) -> None:
        self._pool = pool

    def has_acknowledged(self, username: str, version: str) -> bool:
        """True when the user has acknowledged this notice version."""
        with self._pool.connection() as connection:
            row = connection.execute(
                "SELECT EXISTS (SELECT 1 FROM notice_acknowledgements a "
                "JOIN users u ON u.id = a.user_id "
                "WHERE u.username = %s AND a.notice_version = %s)",
                (normalise_username(username), version),
            ).fetchone()
        return bool(row and row[0])

    def acknowledge(self, username: str, version: str, sha256: str) -> bool:
        """Record the acknowledgement; idempotent.

        Returns:
            True when a row was written now, False when this user had already
            acknowledged this version (the first row is kept unchanged).

        Raises:
            InvalidNotice: the version or the hash has the wrong format.
            UnknownUser: no user has this username.
        """
        validate_notice(version, sha256)
        name = normalise_username(username)
        with self._pool.connection() as connection:
            written = connection.execute(
                "INSERT INTO notice_acknowledgements (user_id, notice_version, notice_sha256) "
                "SELECT id, %s, %s FROM users WHERE username = %s "
                "ON CONFLICT (user_id, notice_version) DO NOTHING RETURNING id",
                (version, sha256, name),
            ).fetchone()
            if written is not None:
                return True
            # Nothing written: either a repeat or a user that does not exist.
            exists = connection.execute(
                "SELECT 1 FROM users WHERE username = %s", (name,)
            ).fetchone()
        if exists is None:
            raise UnknownUser(name)
        return False
