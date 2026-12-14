"""Database commands: `python -m m365_assistant.db migrate`."""

from __future__ import annotations

import argparse
import sys

import psycopg

from ..config import ConfigError, load_settings
from ..logging_setup import redact
from .migrate import apply, owner_conninfo, password_from


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m m365_assistant.db")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="apply pending database migrations")
    parser.parse_args(argv)

    try:
        settings = load_settings()
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 2
    if settings.postgres_password is None or settings.database_maint_url is None:
        print("POSTGRES_PASSWORD and DATABASE_MAINT_URL must be set in .env to migrate.", file=sys.stderr)
        return 2

    database_url = settings.database_url.get_secret_value()
    conninfo = owner_conninfo(database_url, settings.postgres_password.get_secret_value())
    passwords = {
        "app_rw": password_from(database_url),
        "app_maint": password_from(settings.database_maint_url.get_secret_value()),
    }
    try:
        with psycopg.connect(conninfo, autocommit=True, connect_timeout=10) as conn:
            applied = apply(conn, passwords)
    except psycopg.OperationalError as exc:
        print(f"Could not connect to the database: {redact(str(exc)).strip()}", file=sys.stderr)
        print("Is it running? Try: docker compose up -d db", file=sys.stderr)
        return 1
    print(f"Applied migration(s): {', '.join(applied)}" if applied else "The database is up to date.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
