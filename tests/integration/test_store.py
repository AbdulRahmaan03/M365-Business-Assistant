"""The store and the nightly purge in PostgreSQL (02 §11, 05 §11): rows stay with their user, expired rows go, and
the purge runs as the maintenance role.

Run with `pytest -m integration` while `docker compose up -d db` is running."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import psycopg
import pytest

from m365_assistant.agent.assistant import postgres_pool
from m365_assistant.db.store import Label, PostgresStore, Purge, Retention
from tests.integration.conftest import Databases

pytestmark = pytest.mark.integration

NOW = datetime.now(UTC)
DAY = date(2027, 1, 21)


def add_user(dbs: Databases, oid: str) -> UUID:
    with psycopg.connect(dbs.rw, autocommit=True) as conn:
        row = conn.execute(
            "INSERT INTO users (entra_oid, tenant_id, display_name) VALUES (%s, 'tenant', 'Test') RETURNING id", (oid,)
        ).fetchone()
    assert row is not None
    return row[0]


async def test_the_store_keeps_users_apart(dbs: Databases) -> None:
    alice, bob = add_user(dbs, "oid-alice"), add_user(dbs, "oid-bob")
    async with postgres_pool(dbs.rw) as pool:
        store = PostgresStore(pool)
        users = {user.oid: user for user in await store.users()}
        assert {"oid-alice", "oid-bob"} <= set(users) and users["oid-alice"].user_id == alice

        first = {"language": "en", "emails": [{"id": "E1"}]}
        assert await store.save_briefing(alice, DAY, first, NOW + timedelta(days=14))
        assert not await store.save_briefing(alice, DAY, {"language": "ar", "emails": []}, NOW + timedelta(days=14))
        assert await store.briefing(alice, DAY) == first  # the day's first stays (22 December 2026)
        assert await store.briefing(bob, DAY) is None
        assert await store.save_briefing(bob, DAY, {"language": "en", "emails": []}, NOW - timedelta(days=1))
        assert await store.save_briefing(bob, DAY, {"language": "ar", "emails": []}, NOW + timedelta(days=14))
        assert await store.briefing(bob, DAY) == {"language": "ar", "emails": []}  # an expired one is replaced
        assert await store.briefing(alice, DAY) == first

        label = Label("m1", True, 2, "to_you", NOW)
        await store.save_labels(alice, [label, Label("m2", False, 0, "read", NOW)], NOW + timedelta(days=14))
        await store.save_labels(alice, [Label("m1", True, 3, "important", NOW)], NOW + timedelta(days=14))
        await store.forget_labels(bob, ["m2"])  # another user's forget changes nothing of Alice's
        found = await store.labels(alice)
        assert set(found) == {"m1", "m2"} and found["m1"].reason == "important"
        await store.forget_labels(alice, ["m2"])
        assert set(await store.labels(alice)) == {"m1"} and await store.labels(bob) == {}

        assert await store.delta_link(alice, "inbox") is None
        await store.save_delta_link(alice, "inbox", "https://graph.microsoft.com/v1.0/delta?token=1")
        await store.save_delta_link(alice, "inbox", None)  # start again next time
        assert await store.delta_link(alice, "inbox") is None and await store.delta_link(bob, "inbox") is None

        await store.add_feedback(alice, "results", "abc123", -1)
    with psycopg.connect(dbs.rw) as conn:
        rows = conn.execute("SELECT target_kind, target_ref, rating FROM feedback WHERE user_id = %s", (alice,))
        assert rows.fetchall() == [("results", "abc123", -1)]


async def test_the_purge_deletes_only_expired_rows(dbs: Databases) -> None:
    user = add_user(dbs, "oid-purge")
    with psycopg.connect(dbs.rw, autocommit=True) as conn:
        for for_date, expires in ((date(2027, 1, 1), NOW - timedelta(days=1)), (DAY, NOW + timedelta(days=1))):
            conn.execute(
                "INSERT INTO briefings (user_id, kind, for_date, card, expires_at) VALUES (%s, 'daily', %s, '{}', %s)",
                (user, for_date, expires),
            )
        conn.execute(
            "INSERT INTO mail_triage VALUES (%s, 'old', false, 0, 'read', now(), %s), "
            "(%s, 'new', true, 2, 'to_you', now(), %s)",
            (user, NOW - timedelta(minutes=1), user, NOW + timedelta(days=1)),
        )
        conn.execute(
            "INSERT INTO feedback (user_id, target_kind, target_ref, rating, created_at) VALUES "
            "(%s, 'results', 'old', 1, %s), (%s, 'results', 'new', 1, now())",
            (user, NOW - timedelta(days=400), user),
        )
    with psycopg.connect(dbs.owner, autocommit=True) as conn:  # conversation state, as LangGraph writes it
        for thread, age in (("old-thread", 40), ("new-thread", 1)):
            ts = (NOW - timedelta(days=age)).isoformat()
            conn.execute(
                "INSERT INTO checkpoints (thread_id, checkpoint_ns, checkpoint_id, checkpoint, metadata) "
                "VALUES (%s, '', %s, %s, '{}')",
                (thread, f"{thread}-1", json.dumps({"ts": ts, "id": f"{thread}-1"})),
            )

    counts = await Purge(dbs.maint, Retention(conversation_days=30, audit_days=365, feedback_days=365)).run()
    assert counts["briefings"] == 1 and counts["mail_triage"] == 1 and counts["feedback"] == 1
    assert counts["conversations"] == 1
    with psycopg.connect(dbs.rw) as conn:
        assert conn.execute("SELECT for_date FROM briefings WHERE user_id = %s", (user,)).fetchall() == [(DAY,)]
        assert conn.execute("SELECT message_id FROM mail_triage WHERE user_id = %s", (user,)).fetchall() == [("new",)]
        refs = conn.execute("SELECT target_ref FROM feedback WHERE user_id = %s", (user,)).fetchall()
        assert refs == [("new",)]
        threads = {row[0] for row in conn.execute("SELECT thread_id FROM checkpoints")}
    assert "old-thread" not in threads and "new-thread" in threads
