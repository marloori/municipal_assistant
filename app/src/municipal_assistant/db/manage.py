"""Database commands for developers and the release runbook.

Usage (from the repo root, with `docker compose up -d postgres`):

    uv run python -m municipal_assistant.db.manage apply-schema
    uv run python -m municipal_assistant.db.manage seed-dev
    NEW_ADMIN_PASSWORD=... uv run python -m municipal_assistant.db.manage create-admin <username>

- apply-schema: run infra/postgres/init.sql (idempotent). A fresh volume
  gets it automatically from the postgres image; an existing one needs this.
- seed-dev: apply the schema, then create the development users if missing:
  `admin`, `helpdesk` and the fictitious residents 100001-100003, with the
  passwords SEED_ADMIN_PASSWORD, SEED_HELPDESK_PASSWORD and
  SEED_RESIDENT_PASSWORD from .env. Passwords are never printed.
- create-admin: the first administrator on release day. The password comes
  from NEW_ADMIN_PASSWORD or an interactive prompt, never from the command
  line (it would stay in the shell history).
"""

import argparse
import getpass
import logging
import os
import sys

from pydantic import SecretStr

from municipal_assistant.config import Settings, get_settings
from municipal_assistant.db.connection import apply_schema, create_pool, load_schema_sql
from municipal_assistant.db.users import InvalidUser, UserExists, UserRepository

logger = logging.getLogger(__name__)

RESIDENT_IDS = ("100001", "100002", "100003")  # fictitious numeric resident IDs
PLACEHOLDER = "change-me"


def dev_users(settings: Settings) -> list[tuple[str, str, SecretStr | None]]:
    """(username, role, password) of every development user."""
    return [
        ("admin", "admin", settings.seed_admin_password),
        ("helpdesk", "helpdesk", settings.seed_helpdesk_password),
        *((resident, "citizen", settings.seed_resident_password) for resident in RESIDENT_IDS),
    ]


def seed_dev(users: UserRepository, settings: Settings) -> int:
    """Create the missing development users; returns the number of problems."""
    problems = 0
    for username, role, password in dev_users(settings):
        secret = password.get_secret_value() if password else ""
        if not secret or secret == PLACEHOLDER:
            logger.warning("Skipping %s: set its SEED_*_PASSWORD in .env", username)
            problems += 1
            continue
        if users.get(username) is not None:
            logger.info("%s already exists", username)
            continue
        try:
            users.create(username, secret, role)
        except InvalidUser as error:
            logger.error("Cannot create %s: %s", username, error)
            problems += 1
            continue
        logger.info("Created %s (%s)", username, role)
    return problems


def create_admin(users: UserRepository, username: str, password: str) -> int:
    try:
        user = users.create(username, password, "admin")
    except (InvalidUser, UserExists) as error:
        logger.error("Cannot create the administrator: %s", error)
        return 1
    logger.info("Created administrator %s", user.username)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Database commands.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("apply-schema")
    commands.add_parser("seed-dev")
    admin = commands.add_parser("create-admin")
    admin.add_argument("username")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    settings = get_settings()
    pool = create_pool(settings)
    try:
        if args.command == "apply-schema":
            apply_schema(pool, load_schema_sql())
            logger.info("Schema applied")
            return 0
        users = UserRepository(pool)
        if args.command == "seed-dev":
            apply_schema(pool, load_schema_sql())
            return 1 if seed_dev(users, settings) else 0
        password = os.environ.get("NEW_ADMIN_PASSWORD") or getpass.getpass("Password: ")
        return create_admin(users, args.username, password)
    finally:
        pool.close()


if __name__ == "__main__":
    sys.exit(main())
