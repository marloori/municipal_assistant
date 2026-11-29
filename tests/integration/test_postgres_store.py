"""Users, audit log and notice acknowledgements against the compose PostgreSQL, in a throw-away schema.

Needs `docker compose up -d postgres` and the POSTGRES_* values in .env; the
tests are skipped when the server cannot be reached. Each run creates its own
schema, applies infra/postgres/init.sql there and drops it at the end, so the
development data is never touched.
"""

import uuid
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from argon2 import PasswordHasher
from municipal_assistant.config import Settings
from municipal_assistant.db.audit import MAX_FIELD_LENGTH, AuditLog
from municipal_assistant.db.connection import apply_schema, check, create_pool, load_schema_sql
from municipal_assistant.db.notices import InvalidNotice, NoticeRepository, UnknownUser
from municipal_assistant.db.users import InvalidUser, UserExists, UserRepository
from psycopg import sql
from psycopg_pool import ConnectionPool

SCHEMA_SQL = Path(__file__).resolve().parents[2] / "infra/postgres/init.sql"
# Cheap argon2 parameters: the tests check the logic, not the hashing cost.
FAST_HASHER = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)


@pytest.fixture(scope="module")
def pool() -> Iterator[ConnectionPool]:
    settings = Settings()
    try:
        admin = create_pool(settings)
    except Exception as error:  # PoolTimeout or OperationalError: no server to test against
        pytest.skip(
            f"PostgreSQL not reachable ({type(error).__name__}): docker compose up -d postgres"
        )
    schema = f"test_{uuid.uuid4().hex[:12]}"
    with admin.connection() as connection:
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    scoped = create_pool(settings, search_path=schema)
    try:
        apply_schema(scoped, load_schema_sql(SCHEMA_SQL))
        apply_schema(
            scoped, load_schema_sql(SCHEMA_SQL)
        )  # idempotent: a second run changes nothing
        yield scoped
    finally:
        scoped.close()
        with admin.connection() as connection:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
        admin.close()


@pytest.fixture
def users(pool: ConnectionPool) -> UserRepository:
    return UserRepository(pool, FAST_HASHER)


def unique(prefix: str) -> str:
    return f"{prefix}.{uuid.uuid4().hex[:8]}"


def test_health_check_answers(pool):
    check(pool)


def test_create_then_look_up_the_role(users):
    name = unique("helpdesk")
    created = users.create(name.upper(), "correct horse", "helpdesk")
    assert (created.username, created.role, created.active) == (name, "helpdesk", True)
    assert created.created_at.tzinfo is not None  # timestamptz comes back timezone-aware
    assert users.get(name) == created and users.get(name.upper()) == created
    assert users.get("nobody.here") is None
    assert name in [user.username for user in users.list_users()]


def test_duplicate_usernames_are_refused_whatever_the_case(users):
    name = unique("dup")
    users.create(name, "correct horse", "citizen")
    with pytest.raises(UserExists):
        users.create(name.upper(), "another password", "admin")


def test_the_database_enforces_the_rules_too(pool):
    # Even a write that bypasses the repository cannot store an invalid user.
    for username, password_hash, role in (
        ("Upper.Case", "$argon2id$x", "admin"),
        ("valid.name", "plain-text", "admin"),
        ("valid.name", "$argon2id$x", "root"),
    ):
        with pytest.raises(psycopg.errors.CheckViolation), pool.connection() as connection:
            connection.execute(
                "INSERT INTO users (username, password_hash, role) VALUES (%s, %s, %s)",
                (username, password_hash, role),
            )


def test_authentication_outcomes(users, pool):
    name = unique("resident")
    users.create(name, "correct horse", "citizen")
    ok = users.authenticate(f"  {name.upper()} ", "correct horse")
    assert ok.reason == "ok" and ok.user is not None and ok.user.role == "citizen"
    assert users.authenticate(name, "wrong horse") == type(ok)(None, "wrong_password")
    assert users.authenticate("ghost.user", "correct horse").reason == "unknown_user"
    assert users.authenticate(name, "x" * 5000).reason == "wrong_password"
    with pool.connection() as connection:
        connection.execute("UPDATE users SET active = false WHERE username = %s", (name,))
    assert users.authenticate(name, "correct horse") == type(ok)(None, "inactive")


def test_password_is_stored_only_as_an_argon2id_hash(users, pool):
    name = unique("hash")
    users.create(name, "correct horse", "admin")
    with pool.connection() as connection:
        (stored,) = connection.execute(
            "SELECT password_hash FROM users WHERE username = %s", (name,)
        ).fetchone() or ("",)
    assert stored.startswith("$argon2id$") and "correct horse" not in stored


def test_an_old_hash_is_upgraded_after_a_successful_login(pool):
    name = unique("rehash")
    UserRepository(pool, FAST_HASHER).create(name, "correct horse", "helpdesk")
    stronger = UserRepository(pool, PasswordHasher(time_cost=2, memory_cost=16, parallelism=1))
    assert stronger.authenticate(name, "correct horse").reason == "ok"
    with pool.connection() as connection:
        (stored,) = connection.execute(
            "SELECT password_hash FROM users WHERE username = %s", (name,)
        ).fetchone() or ("",)
    assert "m=16,t=2" in stored


def test_injection_shaped_input_stays_data(users):
    assert users.get("x' OR '1'='1") is None
    assert users.authenticate("x' OR '1'='1", "' OR ''='").reason == "unknown_user"
    with pytest.raises(InvalidUser):
        users.create("robert'); DROP TABLE users;--", "correct horse", "admin")


def test_audit_entries_come_back_newest_first_and_capped(pool):
    audit = AuditLog(pool)
    marker = uuid.uuid4().hex
    audit.record(
        request_id=marker,
        actor="api",
        action="upload_document",
        outcome="ok",
        target="doc-0123",
        latency_ms=1200,
        model_config={"embedding": "bge-m3"},
    )
    audit.record(
        request_id=marker,
        actor="helpdesk",
        role="helpdesk",
        action="login",
        outcome="denied",
        target="x" * 500,
        latency_ms=-5,
    )
    newest, older = [e for e in audit.recent(limit=50) if e.request_id == marker][:2]
    assert (newest.action, older.action) == ("login", "upload_document")
    assert len(newest.target or "") == MAX_FIELD_LENGTH and newest.latency_ms == 0
    assert older.model_config == {"embedding": "bge-m3"} and older.role is None
    assert newest.ts.tzinfo is not None
    assert len(audit.recent(limit=0)) == 1  # clamped to at least one row


def test_the_audit_log_is_append_only(pool):
    AuditLog(pool).record(request_id="r", actor="api", action="probe", outcome="ok")
    for statement in (
        "UPDATE audit_log SET outcome = 'tampered'",
        "DELETE FROM audit_log",
        "TRUNCATE audit_log",
    ):
        with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
            with pool.connection() as connection:
                connection.execute(statement)


def test_notice_acknowledgements_are_unique_idempotent_and_append_only(pool, users):
    notices = NoticeRepository(pool)
    name = unique("ack")
    users.create(name, "correct horse", "helpdesk")
    assert notices.has_acknowledged(name, "v1") is False
    assert notices.acknowledge(name.upper(), "v1", "a" * 64) is True
    assert notices.acknowledge(name, "v1", "b" * 64) is False  # the first row is kept
    assert notices.has_acknowledged(name, "v1") and not notices.has_acknowledged(name, "v2")
    with pool.connection() as connection:
        rows = connection.execute(
            "SELECT a.notice_version, a.notice_sha256, a.acknowledged_at "
            "FROM notice_acknowledgements a JOIN users u ON u.id = a.user_id WHERE u.username = %s",
            (name,),
        ).fetchall()
    assert [(version, sha) for version, sha, _ in rows] == [("v1", "a" * 64)]
    assert rows[0][2].tzinfo is not None
    for statement in (
        "UPDATE notice_acknowledgements SET notice_sha256 = repeat('c', 64)",
        "DELETE FROM notice_acknowledgements",
        "TRUNCATE notice_acknowledgements",
    ):
        with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
            with pool.connection() as connection:
                connection.execute(statement)


def test_notice_acknowledgements_refuse_bad_values_and_unknown_users(pool, users):
    notices = NoticeRepository(pool)
    name = unique("ack")
    users.create(name, "correct horse", "citizen")
    with pytest.raises(UnknownUser):
        notices.acknowledge(unique("nobody"), "v1", "a" * 64)
    with pytest.raises(InvalidNotice):
        notices.acknowledge(name, "version-1", "a" * 64)
    # The database enforces the same rules when the module's checks are bypassed.
    for version, sha in (("v0", "a" * 64), ("v1", "A" * 64), ("v1", "a" * 63)):
        with pytest.raises(psycopg.errors.CheckViolation):
            with pool.connection() as connection:
                connection.execute(
                    "INSERT INTO notice_acknowledgements (user_id, notice_version, notice_sha256) "
                    "SELECT id, %s, %s FROM users WHERE username = %s",
                    (version, sha, name),
                )
