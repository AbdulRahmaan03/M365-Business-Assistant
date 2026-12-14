"""The PostgreSQL identity store against the Docker database, as the app role (app_rw)."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
import pytest

from m365_assistant.identity import PostgresIdentityStore
from tests.integration.conftest import Databases

pytestmark = pytest.mark.integration


def code_hash() -> str:
    return hashlib.sha256(uuid4().bytes).hexdigest()


@pytest.fixture
def store(dbs: Databases) -> PostgresIdentityStore:
    return PostgresIdentityStore(dbs.rw)


async def test_a_link_code_is_used_once(store: PostgresIdentityStore) -> None:
    code = code_hash()
    await store.add_link_code(code, "teams-1", datetime.now(UTC) + timedelta(minutes=10))
    assert await store.peek_link_code(code) == "teams-1"
    assert await store.peek_link_code(code) == "teams-1"  # peeking doesn't use it up
    assert await store.use_link_code(code) == "teams-1"
    assert await store.use_link_code(code) is None
    assert await store.peek_link_code(code) is None


async def test_an_expired_link_code_is_refused(store: PostgresIdentityStore) -> None:
    code = code_hash()
    await store.add_link_code(code, "teams-2", datetime.now(UTC) - timedelta(seconds=1))
    assert await store.peek_link_code(code) is None
    assert await store.use_link_code(code) is None


async def test_link_creates_updates_and_moves_the_teams_user(store: PostgresIdentityStore) -> None:
    oid_a, oid_b = str(uuid4()), str(uuid4())
    first = await store.link(oid_a, "tenant", "teams-3", "First Name")
    again = await store.link(oid_a, "tenant", "teams-3", "Renamed")
    assert again.id == first.id and again.display_name == "Renamed"
    assert await store.user_by_teams_id("teams-3") == again
    assert await store.user_by_oid(oid_a) == again

    other = await store.link(oid_b, "tenant", "teams-3", "Other")  # local mode: the stand-in user moves
    assert await store.user_by_teams_id("teams-3") == other
    moved = await store.user_by_oid(oid_a)
    assert moved is not None and moved.teams_id is None


async def test_audit_rows_are_written_and_cant_be_changed(store: PostgresIdentityStore, dbs: Databases) -> None:
    user = await store.link(str(uuid4()), "tenant", "teams-4", "Audited")
    await store.audit("signin", user_id=user.id, outcome="linked", detail={"strict": False})
    await store.audit("signin", outcome="refused", detail={"reason": "state"})
    with psycopg.connect(dbs.rw) as conn:
        rows = conn.execute(
            "SELECT event, outcome, detail FROM audit_log WHERE user_id = %s OR detail->>'reason' = 'state' "
            "ORDER BY id",
            (user.id,),
        ).fetchall()
        assert rows[-2:] == [("signin", "linked", {"strict": False}), ("signin", "refused", {"reason": "state"})]
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("DELETE FROM audit_log")


async def test_ping(store: PostgresIdentityStore) -> None:
    assert await store.ping() is True
    assert await PostgresIdentityStore("postgresql://app_rw:wrong@127.0.0.1:1/none").ping() is False
