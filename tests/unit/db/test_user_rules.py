"""User rules, connection string and dev seeding, without a database."""

import pytest
from municipal_assistant.config import Settings
from municipal_assistant.db.connection import conninfo
from municipal_assistant.db.manage import RESIDENT_IDS, create_admin, seed_dev
from municipal_assistant.db.users import (
    InvalidUser,
    User,
    UserExists,
    normalise_username,
    validate_new_user,
)
from pydantic import SecretStr


def test_usernames_are_trimmed_and_lower_cased():
    assert normalise_username("  Help.Desk_1 ") == "help.desk_1"
    assert validate_new_user("Admin", "long enough", "admin") == "admin"


@pytest.mark.parametrize(
    ("username", "password", "role", "message"),
    [
        ("ab", "long enough", "admin", "Username"),
        ("x" * 65, "long enough", "admin", "Username"),
        ("bad name", "long enough", "admin", "Username"),
        ("drop';--", "long enough", "admin", "Username"),
        ("helpdesk", "short", "helpdesk", "Password"),
        ("helpdesk", "x" * 1025, "helpdesk", "Password"),
        ("helpdesk", "long enough", "root", "Role"),
    ],
)
def test_invalid_users_are_rejected_with_a_safe_message(username, password, role, message):
    with pytest.raises(InvalidUser, match=message):
        validate_new_user(username, password, role)


def test_conninfo_carries_the_settings_and_a_validated_search_path():
    settings = Settings(_env_file=None, postgres_password=SecretStr("pw"), postgres_port=5433)
    info = conninfo(settings, search_path="test_abc")
    assert "host=127.0.0.1" in info and "port=5433" in info and "search_path=test_abc" in info
    for bad in ("public; DROP TABLE users", "Upper", "a-b", ""):
        with pytest.raises(ValueError, match="Invalid schema name"):
            conninfo(settings, search_path=bad)


class FakeUsers:
    def __init__(self, existing: set[str] | None = None) -> None:
        self.existing = set(existing or ())
        self.created: list[tuple[str, str]] = []

    def get(self, username):
        return User(username, "admin", True, None) if username in self.existing else None  # ty: ignore[invalid-argument-type]

    def create(self, username, password, role):
        if username in self.existing:
            raise UserExists(username)
        validate_new_user(username, password, role)
        self.created.append((username, role))
        self.existing.add(username)
        return User(username, role, True, None)  # ty: ignore[invalid-argument-type]


def seed_settings(
    admin: str | None = None, helpdesk: str | None = None, resident: str | None = None
) -> Settings:
    def secret(value: str | None) -> SecretStr | None:
        return SecretStr(value) if value is not None else None

    return Settings(
        _env_file=None,
        seed_admin_password=secret(admin),
        seed_helpdesk_password=secret(helpdesk),
        seed_resident_password=secret(resident),
    )


def test_seed_creates_every_missing_dev_user_once():
    users = FakeUsers(existing={"admin"})
    settings = seed_settings(admin="admin-pass", helpdesk="helpdesk-pass", resident="resident-pass")
    assert seed_dev(users, settings) == 0  # ty: ignore[invalid-argument-type]
    assert users.created == [("helpdesk", "helpdesk"), *((r, "citizen") for r in RESIDENT_IDS)]
    assert seed_dev(users, settings) == 0  # ty: ignore[invalid-argument-type]
    assert len(users.created) == 1 + len(RESIDENT_IDS)  # nothing created twice


def test_seed_skips_missing_or_placeholder_passwords_and_reports_them():
    users = FakeUsers()
    problems = seed_dev(users, seed_settings(admin="change-me", helpdesk="short"))  # ty: ignore[invalid-argument-type]
    # admin: placeholder; helpdesk: too short; the three residents: no password set.
    assert problems == 2 + len(RESIDENT_IDS) and users.created == []


def test_create_admin_reports_an_existing_user_or_a_bad_password():
    users = FakeUsers(existing={"root.admin"})
    assert create_admin(users, "root.admin", "long enough") == 1  # ty: ignore[invalid-argument-type]
    assert create_admin(users, "new.admin", "short") == 1  # ty: ignore[invalid-argument-type]
    assert create_admin(users, "new.admin", "long enough") == 0  # ty: ignore[invalid-argument-type]
