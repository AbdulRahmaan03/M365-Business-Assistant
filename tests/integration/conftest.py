"""Shared setup for the integration tests: a throwaway `assistant_test` database, migrated, in the Docker
PostgreSQL. Run with `pytest -m integration` while `docker compose up -d db` is running."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import psycopg
import pytest

from m365_assistant.config import ConfigError, load_settings
from m365_assistant.db.migrate import apply, load_migrations, owner_conninfo, password_from, role_conninfo

TEST_DB = "assistant_test"
TABLES = {
    "users", "link_codes", "documents", "chunks", "pending_actions", "audit_log",
    "commitments", "memories", "briefings", "mail_triage", "sync_state", "feedback",
    "checkpoint_migrations", "checkpoints", "checkpoint_blobs", "checkpoint_writes",
}  # fmt: skip


def pytest_asyncio_loop_factories(config: pytest.Config, item: pytest.Item) -> dict[str, Callable[[], Any]]:
    """psycopg's async driver can't use Windows' default Proactor loop, so these tests use a selector loop,
    as the app does (__main__.py)."""
    return {"selector": asyncio.SelectorEventLoop}


@dataclass(frozen=True)
class Databases:
    owner: str
    rw: str
    maint: str


@pytest.fixture(scope="module")
def dbs() -> Iterator[Databases]:
    try:
        settings = load_settings()
    except ConfigError as exc:
        pytest.skip(f"needs a valid .env: {exc}")
    assert settings.postgres_password is not None and settings.database_maint_url is not None
    url = settings.database_url.get_secret_value()
    maint_url = settings.database_maint_url.get_secret_value()
    admin = owner_conninfo(url, settings.postgres_password.get_secret_value())
    try:
        with psycopg.connect(admin, autocommit=True, connect_timeout=5) as conn:
            conn.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
            conn.execute(f"CREATE DATABASE {TEST_DB}")
    except psycopg.OperationalError:
        pytest.skip("PostgreSQL isn't running (docker compose up -d db)")
    owner = owner_conninfo(url, settings.postgres_password.get_secret_value(), dbname=TEST_DB)
    with psycopg.connect(owner, autocommit=True) as conn:
        applied = apply(conn, {"app_rw": password_from(url), "app_maint": password_from(maint_url)})
    assert applied == [m.version for m in load_migrations()]
    yield Databases(owner, role_conninfo(url, dbname=TEST_DB), role_conninfo(maint_url, dbname=TEST_DB))
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
