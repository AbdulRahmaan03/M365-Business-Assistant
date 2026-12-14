"""Database migrations: plain SQL files in `migrations/`, applied in order, once each.

Run with `python -m m365_assistant.db migrate`. The runner connects as the database owner, creates the
`app_rw` and `app_maint` roles if they don't exist, and sets their passwords from DATABASE_URL and
DATABASE_MAINT_URL. Passwords are hashed (SCRAM) on this PC before they're sent, so no plain-text
password ever appears in SQL.

The agent's conversation state lives in LangGraph's checkpoint tables (02 D5). LangGraph creates and upgrades
them with its own numbered migrations, so the runner calls those too, as the owner, then grants the app what it
needs: the app's role can't create tables.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib import resources
from urllib.parse import unquote, urlsplit

import psycopg
from psycopg import sql

OWNER_ROLE = "assistant_owner"
APP_ROLES = ("app_rw", "app_maint")
# LangGraph's tables. checkpoint_migrations is LangGraph's own version list, which only the migration reads.
CHECKPOINT_TABLES = ("checkpoints", "checkpoint_blobs", "checkpoint_writes")


@dataclass(frozen=True, slots=True)
class Migration:
    version: str
    name: str
    sql: str


def load_migrations() -> list[Migration]:
    folder = resources.files("m365_assistant.db") / "migrations"
    migrations = []
    for entry in sorted(folder.iterdir(), key=lambda e: e.name):
        if entry.name.endswith(".sql"):
            version, _, rest = entry.name.partition("_")
            migrations.append(Migration(version, rest.removesuffix(".sql"), entry.read_text(encoding="utf-8")))
    versions = [m.version for m in migrations]
    if len(set(versions)) != len(versions):
        raise RuntimeError("Two migration files share a version number.")
    return migrations


def owner_conninfo(database_url: str, owner_password: str, dbname: str | None = None) -> str:
    """Connection details for the owner role, on the same server and database as DATABASE_URL."""
    parts = urlsplit(database_url)
    return psycopg.conninfo.make_conninfo(
        host=parts.hostname,
        port=parts.port or 5432,
        dbname=dbname or parts.path.lstrip("/"),
        user=OWNER_ROLE,
        password=owner_password,
    )


def role_conninfo(url: str, dbname: str | None = None) -> str:
    """Connection details from a role's URL, optionally for another database (tests)."""
    parts = urlsplit(url)
    return psycopg.conninfo.make_conninfo(
        host=parts.hostname,
        port=parts.port or 5432,
        dbname=dbname or parts.path.lstrip("/"),
        user=unquote(parts.username or ""),
        password=unquote(parts.password or ""),
    )


def password_from(url: str) -> str:
    return unquote(urlsplit(url).password or "")


def apply(conn: psycopg.Connection, role_passwords: dict[str, str]) -> list[str]:
    """Apply pending migrations on an autocommit connection. Returns the versions applied."""
    if not conn.autocommit:
        raise ValueError("Migrations need an autocommit connection; each file runs in its own transaction.")
    with conn.transaction():
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " version text PRIMARY KEY, name text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        _ensure_roles(conn, role_passwords)
    done = {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}
    applied = []
    for migration in load_migrations():
        if migration.version in done:
            continue
        with conn.transaction():
            conn.execute(migration.sql)  # type: ignore[call-overload]  # trusted SQL file from the package
            conn.execute(
                "INSERT INTO schema_migrations (version, name) VALUES (%s, %s)", (migration.version, migration.name)
            )
        applied.append(migration.version)
    apply_checkpoint_tables(conn)
    return applied


def apply_checkpoint_tables(conn: psycopg.Connection) -> None:
    """Create or upgrade LangGraph's checkpoint tables, then grant: the app reads and writes conversation state,
    maintenance reads and deletes it (the 30-day purge, 05 §11). Runs every time; both steps are idempotent."""
    from langgraph.checkpoint.postgres import PostgresSaver  # LangGraph loads only for migrations and the agent

    PostgresSaver(conn).setup()  # type: ignore[arg-type]  # autocommit: some steps build indexes concurrently
    for table in CHECKPOINT_TABLES:
        name = sql.Identifier(table)
        conn.execute(sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON {} TO app_rw").format(name))
        conn.execute(sql.SQL("GRANT SELECT, DELETE ON {} TO app_maint").format(name))


def _ensure_roles(conn: psycopg.Connection, role_passwords: dict[str, str]) -> None:
    """Create missing roles (unable to sign in) and set the passwords given. Never disables a role:
    roles are shared by every database on the server."""
    for role in APP_ROLES:
        if conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone() is None:
            conn.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(role)))
        password = role_passwords.get(role)
        if password:
            verifier = conn.pgconn.encrypt_password(password.encode(), role.encode(), b"scram-sha-256").decode()
            conn.execute(
                sql.SQL(
                    "ALTER ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD {}"
                ).format(sql.Identifier(role), sql.Literal(verifier))
            )
