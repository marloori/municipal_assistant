"""Users and roles: creation, password check, role lookup.

Passwords are hashed with argon2id (argon2-cffi defaults, the RFC 9106
low-memory profile) and never stored or logged in clear. Authentication
spends the same work whether or not the user exists, and the caller gets the
same answer for "unknown user" and "wrong password", so the login endpoint
cannot be used to find out which usernames exist (OWASP: authentication).
"""

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from psycopg import errors
from psycopg_pool import ConnectionPool

logger = logging.getLogger(__name__)

Role = Literal["citizen", "helpdesk", "admin"]
ROLES: tuple[Role, ...] = ("citizen", "helpdesk", "admin")
_USERNAME = re.compile(r"^[A-Za-z0-9._-]{3,64}$")
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 1024  # bounds the hashing work an attacker can request


class InvalidUser(ValueError):
    """The username, password or role breaks a rule; the message is safe to show."""


class UserExists(Exception):
    """A user with this username already exists."""


@dataclass(frozen=True)
class User:
    username: str
    role: Role
    active: bool
    created_at: datetime


class UserStore(Protocol):
    """What the API needs from a user store (PostgreSQL in production, memory in tests)."""

    def create(self, username: str, password: str, role: str) -> "User": ...

    def get(self, username: str) -> "User | None": ...

    def list_users(self) -> "list[User]": ...

    def authenticate(self, username: str, password: str) -> "AuthResult": ...


@dataclass(frozen=True)
class AuthResult:
    """The outcome of a login attempt.

    `reason` is for the audit log only ("ok", "unknown_user",
    "wrong_password", "inactive"); the client must see one message for every
    failure.
    """

    user: User | None
    reason: str


def normalise_username(username: str) -> str:
    """Usernames are compared and stored in lower case, without surrounding spaces."""
    return username.strip().lower()


def validate_new_user(username: str, password: str, role: str) -> str:
    """The normalised username, or `InvalidUser` with a message safe to show."""
    name = normalise_username(username)
    if not _USERNAME.match(name):
        raise InvalidUser("Username: 3-64 characters, letters, digits, dot, dash or underscore.")
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise InvalidUser(f"Password: at least {MIN_PASSWORD_LENGTH} characters.")
    if role not in ROLES:
        raise InvalidUser(f"Role: one of {', '.join(ROLES)}.")
    return name


def _user(row: tuple) -> User:
    """A User from the columns (username, role, active, created_at), in that order."""
    username, role, active, created_at = row
    return User(username, role, active, created_at)


class UserRepository:
    def __init__(self, pool: ConnectionPool, hasher: PasswordHasher | None = None) -> None:
        self._pool = pool
        self._hasher = hasher or PasswordHasher()
        # Verified against when the user does not exist, so both paths cost the same.
        self._dummy_hash = self._hasher.hash("not-a-real-password")

    def create(self, username: str, password: str, role: str) -> User:
        """Create an active user.

        Raises:
            InvalidUser: a rule is broken (see `validate_new_user`).
            UserExists: the username is taken.
        """
        name = validate_new_user(username, password, role)
        password_hash = self._hasher.hash(password)
        try:
            with self._pool.connection() as connection:
                row = connection.execute(
                    "INSERT INTO users (username, password_hash, role) VALUES (%s, %s, %s) "
                    "RETURNING username, role, active, created_at",
                    (name, password_hash, role),
                ).fetchone()
        except errors.UniqueViolation as error:
            raise UserExists(name) from error
        if row is None:  # INSERT ... RETURNING always returns the row it wrote
            raise RuntimeError("INSERT returned no row")
        return _user(row)

    def get(self, username: str) -> User | None:
        """The user (active or not), or None. Used on every request to re-check the role."""
        with self._pool.connection() as connection:
            row = connection.execute(
                "SELECT username, role, active, created_at FROM users WHERE username = %s",
                (normalise_username(username),),
            ).fetchone()
        return _user(row) if row else None

    def list_users(self) -> list[User]:
        """Every user, oldest first. Password hashes never leave this module."""
        with self._pool.connection() as connection:
            rows = connection.execute(
                "SELECT username, role, active, created_at FROM users ORDER BY created_at, id"
            ).fetchall()
        return [_user(row) for row in rows]

    def authenticate(self, username: str, password: str) -> AuthResult:
        """Check a password; never raises for bad credentials."""
        name = normalise_username(username)
        with self._pool.connection() as connection:
            row = connection.execute(
                "SELECT username, role, active, created_at, password_hash "
                "FROM users WHERE username = %s",
                (name,),
            ).fetchone()
        if row is None or len(password) > MAX_PASSWORD_LENGTH:
            self._verify(self._dummy_hash, password[:MAX_PASSWORD_LENGTH])
            return AuthResult(None, "unknown_user" if row is None else "wrong_password")
        user, password_hash = _user(row[:4]), row[4]
        if not self._verify(password_hash, password):
            return AuthResult(None, "wrong_password")
        if not user.active:
            return AuthResult(None, "inactive")
        if self._hasher.check_needs_rehash(password_hash):
            self._rehash(name, password)
        return AuthResult(user, "ok")

    def _verify(self, password_hash: str, password: str) -> bool:
        try:
            return self._hasher.verify(password_hash, password)
        except VerificationError:
            return False
        except InvalidHashError:
            # A corrupted hash in the database: deny, and tell the operator (no secret logged).
            logger.error("Stored password hash is not a valid argon2 hash")
            return False

    def _rehash(self, username: str, password: str) -> None:
        """Upgrade a hash made with older parameters, after a successful login."""
        with self._pool.connection() as connection:
            connection.execute(
                "UPDATE users SET password_hash = %s WHERE username = %s",
                (self._hasher.hash(password), username),
            )
