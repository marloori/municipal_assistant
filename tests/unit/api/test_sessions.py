"""Session tokens and login throttling, with fake clocks."""

import pytest
from municipal_assistant.api import sessions
from municipal_assistant.api.sessions import LoginThrottle, SessionSigner

SECRET = "s" * 40


class Clock:
    def __init__(self, now: float = 1_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def test_a_token_names_its_user_until_it_expires():
    clock = Clock()
    signer = SessionSigner(SECRET, max_age_s=60, clock=clock)
    token = signer.issue("helpdesk")
    assert signer.read(token) == "helpdesk"
    clock.now += 59
    assert signer.read(token) == "helpdesk"
    clock.now += 2
    assert signer.read(token) is None


def test_forged_tampered_or_foreign_tokens_are_rejected():
    signer = SessionSigner(SECRET, max_age_s=60)
    token = signer.issue("helpdesk")
    other = SessionSigner("t" * 40, max_age_s=60)
    assert other.read(token) is None  # signed with another secret
    assert signer.read(token[:-2] + ("A" if token[-2] != "A" else "B") + token[-1]) is None
    assert signer.read("not-a-token") is None
    # A correctly signed payload of the wrong shape is refused too.
    assert signer.read(signer._serializer.dumps(["helpdesk"])) is None
    assert signer.read(signer._serializer.dumps({"u": "admin", "exp": "never"})) is None


def test_a_short_secret_is_refused():
    with pytest.raises(ValueError, match="at least 32 characters"):
        SessionSigner("short", max_age_s=60)


def test_throttle_blocks_after_the_limit_and_slides_its_window():
    clock = Clock()
    throttle = LoginThrottle(max_failures=3, window_s=100, clock=clock)
    for _ in range(3):
        assert throttle.retry_after("alice") is None
        throttle.failure("alice")
        clock.now += 10
    assert throttle.retry_after("alice") == pytest.approx(70)  # first failure at t=0, now t=30
    assert throttle.retry_after("bob") is None  # per username
    clock.now += 71
    assert throttle.retry_after("alice") is None  # the oldest failure left the window


def test_a_success_clears_the_failures():
    throttle = LoginThrottle(max_failures=2, window_s=100, clock=Clock())
    throttle.failure("alice")
    throttle.success("alice")
    throttle.failure("alice")
    assert throttle.retry_after("alice") is None


def test_many_made_up_usernames_cannot_grow_memory_without_bound(monkeypatch):
    monkeypatch.setattr(sessions, "MAX_TRACKED_USERNAMES", 50)
    clock = Clock()
    throttle = LoginThrottle(max_failures=5, window_s=100, clock=clock)
    for n in range(200):
        throttle.failure(f"user{n}")
        clock.now += 0.01
    assert len(throttle._failures) <= 51
