"""Store and settings rules of the dummy case service that the HTTP tests do not reach."""

from datetime import UTC, datetime

import pytest
from dummy_cases.config import Settings
from dummy_cases.models import NewCase, NewFollowUp
from dummy_cases.seed import SEED_CASES
from dummy_cases.store import CaseStore, UnknownCase
from pydantic import SecretStr, ValidationError


class FixedStarts:
    """Stand-in for random.Random: returns the given starts in order."""

    def __init__(self, *starts: int) -> None:
        self._starts = list(starts)

    def randrange(self, start: int, stop: int, /) -> int:
        return self._starts.pop(0)


def test_unpinned_references_change_at_every_reset() -> None:
    store = CaseStore(rng=FixedStarts(2000, 7000))
    first = [c.case_reference for c in store.list_summaries()]

    store.reset()

    second = [c.case_reference for c in store.list_summaries()]
    assert first[0] == "LAT-2000"
    assert second[0] == "LAT-7000"
    assert not set(first) & set(second)


def test_pinned_start_gives_the_same_references_after_reset() -> None:
    store = CaseStore(4000)
    first = [c.case_reference for c in store.list_summaries()]

    store.reset()

    assert [c.case_reference for c in store.list_summaries()] == first
    assert len(first) == len(SEED_CASES)


def test_new_cases_continue_the_numbering() -> None:
    store = CaseStore(4000)

    case = store.create(NewCase(title="t", report="r"))

    assert case.case_reference == f"LAT-{4000 + len(SEED_CASES)}"


def test_follow_up_uses_the_injected_clock() -> None:
    moment = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    store = CaseStore(4000, clock=lambda: moment)

    note = store.add_follow_up("LAT-4000", NewFollowUp(note="n"))

    assert note.created_at == moment


def test_results_are_copies_that_cannot_change_the_store() -> None:
    store = CaseStore(4000)
    case = store.get("LAT-4000")

    case.observations.append("tampered")
    case.follow_ups.clear()
    case.status = "completed"

    assert store.get("LAT-4000") != case


def test_unknown_reference_raises() -> None:
    store = CaseStore(4000)

    with pytest.raises(UnknownCase):
        store.get("LAT-0001")
    with pytest.raises(UnknownCase):
        store.add_follow_up("LAT-0001", NewFollowUp(note="n"))


@pytest.mark.parametrize("token", ["", "   ", "change-me", "short-token-15ch"[:15]])
def test_settings_refuse_a_missing_placeholder_or_short_token(token: str) -> None:
    with pytest.raises(ValidationError) as error:
        Settings(case_service_token=SecretStr(token))

    assert "CASE_SERVICE_TOKEN" in str(error.value)
    if token.strip():
        assert token not in str(error.value)  # the rejected value is never echoed


def test_settings_accept_a_real_token() -> None:
    settings = Settings(case_service_token=SecretStr("x" * 16))

    assert settings.case_service_token.get_secret_value() == "x" * 16


def test_empty_environment_values_mean_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    # `KEY=` is how .env.example and compose leave a setting unset.
    monkeypatch.setenv("CASE_SERVICE_TOKEN", "y" * 20)
    monkeypatch.setenv("DUMMY_CASES_REFERENCE_START", "")
    monkeypatch.setenv("DUMMY_CASES_TEST_CONTROLS", "")

    settings = Settings()

    assert settings.dummy_cases_reference_start is None
    assert settings.dummy_cases_test_controls is True


def test_an_empty_token_in_the_environment_still_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CASE_SERVICE_TOKEN", "")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # ignore the developer's .env: only the environment counts
