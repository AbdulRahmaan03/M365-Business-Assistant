"""The real agent's wiring (agent/assistant.py, DATA_MODE=real) on the test database: conversations and the store in
PostgreSQL, the settings passed through, the purge as the maintenance role, and a user without tokens asked to sign
in. No call leaves this PC: the token source has no token, so Graph and the model are never reached.

Run with `pytest -m integration` while `docker compose up -d db` is running."""

from __future__ import annotations

import logging
from datetime import time
from urllib.parse import quote
from uuid import UUID

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

from m365_assistant.agent.assistant import real_agent
from m365_assistant.db.store import PostgresStore
from m365_assistant.graph import SignInRequired
from tests.integration.conftest import Databases
from tests.unit.test_identity import real_settings

pytestmark = pytest.mark.integration


def url(conninfo: str) -> str:
    parts = conninfo_to_dict(conninfo)
    user, password = quote(str(parts["user"]), safe=""), quote(str(parts["password"]), safe="")
    return f"postgresql://{user}:{password}@{parts['host']}:{parts['port']}/{parts['dbname']}"


async def no_token(_user_id: UUID) -> str | None:
    return None


async def test_the_real_agent_is_wired_to_the_database(dbs: Databases, caplog: pytest.LogCaptureFixture) -> None:
    with psycopg.connect(dbs.rw, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO users (entra_oid, tenant_id, display_name) VALUES ('oid-wiring', 'tenant', 'Wiring Test')"
        )
    settings = real_settings(
        database_url=url(dbs.rw), database_maint_url=url(dbs.maint), briefing_prepare_at="06:30", cache_ttl_days=7
    )
    async with real_agent(settings, no_token) as agent:
        assert isinstance(agent.store, PostgresStore) and agent.assistant.store is agent.store
        (user,) = [u for u in await agent.store.users() if u.oid == "oid-wiring"]
        jobs = agent.jobs
        assert jobs is not None and jobs.prepare_at == time(6, 30) and jobs.keep_days == 7
        assert jobs.purge is not None  # DATABASE_MAINT_URL is set
        with pytest.raises(SignInRequired):
            agent.session_for(None)

        reply = await agent.assistant.handle(agent.session_for(user), "chat-1", "brief me")
        assert reply.kind == "sign_in"  # no token on this PC: the sign-in card, and nothing sent anywhere

        with caplog.at_level(logging.INFO):
            await jobs.tick()
        assert "Job triage skipped: the user must sign in again" in caplog.text
        assert "Purge: audit_log 0, briefings 0" in caplog.text

    async with real_agent(real_settings(database_url=url(dbs.rw)), no_token) as agent:
        assert agent.jobs is not None and agent.jobs.purge is None  # no maintenance role, no purge
