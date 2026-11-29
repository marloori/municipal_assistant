"""PostgreSQL connections: one pool per process, built from Settings.

Every query in this package goes through `pool.connection()`, which commits
on success and rolls back on error, and every value is passed as a query
parameter (never formatted into SQL text).
"""

import re
from pathlib import Path

from psycopg import Connection
from psycopg.conninfo import make_conninfo
from psycopg_pool import ConnectionPool

from municipal_assistant.config import Settings

SCHEMA_FILE = Path("infra/postgres/init.sql")
_SCHEMA_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def conninfo(settings: Settings, search_path: str | None = None) -> str:
    """The libpq connection string. It contains the password: never log it.

    Args:
        search_path: A schema to use instead of the default one (the
            integration tests run in a throw-away schema). Only plain lower-case
            identifiers are accepted, because the value ends up in a server option.
    """
    params: dict[str, str] = {
        "host": settings.postgres_host,
        "port": str(settings.postgres_port),
        "dbname": settings.postgres_db,
        "user": settings.postgres_user,
        "password": settings.postgres_password.get_secret_value(),
        "connect_timeout": str(settings.postgres_connect_timeout_s),
        "application_name": "municipal-assistant",
    }
    if search_path is not None:
        if not _SCHEMA_NAME.match(search_path):
            raise ValueError(f"Invalid schema name {search_path!r}")
        params["options"] = f"-c search_path={search_path}"
    return make_conninfo(**params)


def create_pool(
    settings: Settings, search_path: str | None = None, wait: bool = True
) -> ConnectionPool:
    """An open pool. Connections are checked before being handed out, so a
    database restart costs one reconnection instead of a failed request.

    Args:
        wait: True (commands, tests) waits for a first connection and raises
            `psycopg_pool.PoolTimeout` when the server cannot be reached in
            time. False (the API) returns at once and keeps connecting in the
            background, so the app starts and reports the database in /health.
    """
    pool: ConnectionPool[Connection] = ConnectionPool(
        conninfo(settings, search_path),
        min_size=1,
        max_size=settings.postgres_pool_max,
        open=False,
        timeout=settings.postgres_pool_timeout_s,
        check=ConnectionPool.check_connection,
        name="municipal-assistant",
    )
    try:
        pool.open(wait=wait, timeout=settings.postgres_connect_timeout_s)
    except Exception:
        pool.close()
        raise
    return pool


def load_schema_sql(path: Path = SCHEMA_FILE) -> str:
    return path.read_text(encoding="utf-8")


def apply_schema(pool: ConnectionPool, sql_text: str) -> None:
    """Run the (idempotent) schema script in the pool's search path, in one transaction."""
    with pool.connection() as connection:
        # A script without parameters may hold several statements (psycopg 3). It is
        # passed as bytes because psycopg types SQL text as a literal string, which
        # guards against SQL built at run time; this file is trusted, versioned code.
        connection.execute(sql_text.encode("utf-8"))


class PoolCheck:
    """Adapts a pool to the readiness probe of /health."""

    def __init__(self, pool: ConnectionPool, timeout_s: float = 2.0) -> None:
        self._pool = pool
        self._timeout_s = timeout_s

    def check(self) -> None:
        check(self._pool, self._timeout_s)


def check(pool: ConnectionPool, timeout_s: float = 2.0) -> None:
    """Raise if the database cannot answer within `timeout_s` (used by /health)."""
    with pool.connection(timeout=timeout_s) as connection:
        connection.execute("SELECT 1")
