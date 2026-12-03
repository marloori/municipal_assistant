"""Signed session cookies and login throttling for the web UI.

The session cookie holds only the username and an expiry time, signed with
SESSION_SECRET (itsdangerous, HMAC). The role is not in the cookie: it is
re-read from the user store on every request, so a role change or a
deactivation takes effect at once. A stolen cookie stays valid until it
expires (8 hours by default); logging out deletes it in the browser.
Rotating SESSION_SECRET invalidates every session.
"""

import threading
import time
from collections import deque
from collections.abc import Callable

from fastapi import Response
from itsdangerous import BadSignature, URLSafeSerializer

SESSION_COOKIE = "session"
CHAT_COOKIE = "chat_id"
MIN_SECRET_LENGTH = 32
_SALT = "latentia-session-v1"  # a new value invalidates every issued cookie
MAX_TRACKED_USERNAMES = 10_000  # bounds memory when someone tries many made-up usernames


class SessionSigner:
    """Issues and reads session tokens: {"u": username, "exp": unix time}, signed."""

    def __init__(self, secret: str, max_age_s: int, clock: Callable[[], float] = time.time) -> None:
        if len(secret) < MIN_SECRET_LENGTH:
            raise ValueError(
                f"SESSION_SECRET must be at least {MIN_SECRET_LENGTH} characters "
                '(python -c "import secrets; print(secrets.token_urlsafe(48))")'
            )
        self._serializer = URLSafeSerializer(secret, salt=_SALT)
        self.max_age_s = max_age_s
        self._clock = clock

    def issue(self, username: str) -> str:
        return self._serializer.dumps({"u": username, "exp": int(self._clock()) + self.max_age_s})

    def read(self, token: str) -> str | None:
        """The username of a valid, unexpired token; None for anything else."""
        try:
            data = self._serializer.loads(token)
        except BadSignature:
            return None
        if not isinstance(data, dict):
            return None
        username, expires = data.get("u"), data.get("exp")
        if not isinstance(username, str) or not isinstance(expires, int):
            return None
        return username if expires > self._clock() else None


def set_session_cookie(response: Response, token: str, max_age_s: int, secure: bool) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=max_age_s,
        path="/",
        httponly=True,
        samesite="strict",
        secure=secure,
    )


def clear_cookies(response: Response, secure: bool) -> None:
    """Delete the session and chat cookies (same attributes as when they were set)."""
    response.delete_cookie(
        SESSION_COOKIE, path="/", httponly=True, samesite="strict", secure=secure
    )
    response.delete_cookie(CHAT_COOKIE, path="/", httponly=True, samesite="lax", secure=secure)


class LoginThrottle:
    """At most `max_failures` failed logins per username in a sliding window.

    Kept in memory, like the chat state: a documented limit of a
    single-instance pilot. The cost of the protection is that someone who
    knows a username can lock it out for the window; for an internal pilot
    that is preferred to unlimited password guessing.
    """

    def __init__(
        self,
        max_failures: int = 5,
        window_s: float = 15 * 60,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_failures = max_failures
        self.window_s = window_s
        self._clock = clock
        self._failures: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str) -> deque[float]:
        failures = self._failures.setdefault(key, deque())
        cutoff = self._clock() - self.window_s
        while failures and failures[0] <= cutoff:
            failures.popleft()
        return failures

    def retry_after(self, key: str) -> float | None:
        """Seconds until the next attempt is allowed, or None when allowed now."""
        with self._lock:
            failures = self._recent(key)
            if len(failures) < self.max_failures:
                return None
            return max(0.0, failures[0] + self.window_s - self._clock())

    def failure(self, key: str) -> None:
        with self._lock:
            self._recent(key).append(self._clock())
            if len(self._failures) > MAX_TRACKED_USERNAMES:
                self._purge()

    def _purge(self) -> None:
        """Forget usernames without recent failures; if still too many, the oldest ones."""
        for key in [k for k in self._failures if not self._recent(k)]:
            del self._failures[key]
        if len(self._failures) > MAX_TRACKED_USERNAMES:
            oldest = sorted(self._failures, key=lambda k: self._failures[k][-1])
            for key in oldest[: len(self._failures) - MAX_TRACKED_USERNAMES]:
                del self._failures[key]

    def success(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)
