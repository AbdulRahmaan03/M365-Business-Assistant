"""What the assistant keeps between turns, apart from conversations: the prepared briefing, triage labels, inbox delta
links and feedback (02 §11). Every method takes the user's ID, and every query filters by it (AGENTS.md rule 7).

`PostgresStore` holds real data. `MemoryStore` holds the demo company's, so the synthetic demo runs without the
database and never mixes its rows with real ones. `Purge` is the nightly retention job (05 §11), run with the
maintenance role, which can only read and delete.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol
from uuid import UUID

from psycopg.types.json import Jsonb

from ..graph import UserContext

DAILY = "daily"


@dataclass(frozen=True, slots=True)
class Label:
    """An inbox triage label: no content, just the decision and why (03 §11)."""

    message_id: str
    needs_action: bool
    priority: int  # 0 to 3
    reason: str
    received: datetime


class Store(Protocol):
    async def users(self) -> list[UserContext]: ...

    async def briefing(self, user_id: UUID, for_date: date) -> dict[str, Any] | None: ...

    async def save_briefing(
        self, user_id: UUID, for_date: date, data: dict[str, Any], expires_at: datetime
    ) -> bool: ...

    async def save_labels(self, user_id: UUID, labels: list[Label], expires_at: datetime) -> None: ...

    async def forget_labels(self, user_id: UUID, message_ids: list[str]) -> None: ...

    async def delta_link(self, user_id: UUID, resource: str) -> str | None: ...

    async def save_delta_link(self, user_id: UUID, resource: str, link: str | None) -> None: ...

    async def add_feedback(self, user_id: UUID, kind: str, ref: str, rating: int) -> None: ...


class PostgresStore:
    """The app role (`app_rw`) on a shared connection pool."""

    def __init__(self, pool: Any) -> None:  # psycopg_pool.AsyncConnectionPool, with dict rows and autocommit
        self._pool = pool

    async def _all(self, query: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(query, params)
            return list(await cursor.fetchall())

    async def _run(self, query: str, params: tuple[Any, ...]) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(query, params)

    async def users(self) -> list[UserContext]:
        rows = await self._all("SELECT id, entra_oid, tenant_id FROM users ORDER BY created_at", ())
        return [UserContext(row["id"], row["entra_oid"], row["tenant_id"]) for row in rows]

    async def briefing(self, user_id: UUID, for_date: date) -> dict[str, Any] | None:
        rows = await self._all(
            "SELECT card FROM briefings WHERE user_id = %s AND kind = 'daily' AND for_date = %s AND expires_at > now()",
            (user_id, for_date),
        )
        return dict(rows[0]["card"]) if rows else None

    async def save_briefing(self, user_id: UUID, for_date: date, data: dict[str, Any], expires_at: datetime) -> bool:
        """Keep a day's briefing, unless one is kept for that day already: another replaces it only once it has
        expired. Returns whether this one was kept. (On 22 December 2026 a briefing asked for in chat replaced the
        morning's, and with it the record of when that one was ready.)"""
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "INSERT INTO briefings (user_id, kind, for_date, card, expires_at) VALUES (%s, 'daily', %s, %s, %s) "
                "ON CONFLICT (user_id, for_date) WHERE kind = 'daily' "
                "DO UPDATE SET card = EXCLUDED.card, generated_at = now(), expires_at = EXCLUDED.expires_at "
                "WHERE briefings.expires_at <= now()",
                (user_id, for_date, Jsonb(data), expires_at),
            )
            return cursor.rowcount == 1

    async def save_labels(self, user_id: UUID, labels: list[Label], expires_at: datetime) -> None:
        if not labels:
            return
        async with self._pool.connection() as conn, conn.transaction():
            for label in labels:
                await conn.execute(
                    "INSERT INTO mail_triage (user_id, message_id, needs_action, priority, reason_code, received_at, "
                    "expires_at) VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (user_id, message_id) DO UPDATE SET "
                    "needs_action = EXCLUDED.needs_action, priority = EXCLUDED.priority, "
                    "reason_code = EXCLUDED.reason_code, expires_at = EXCLUDED.expires_at",
                    (user_id, label.message_id, label.needs_action, label.priority, label.reason, label.received,
                     expires_at),
                )  # fmt: skip

    async def forget_labels(self, user_id: UUID, message_ids: list[str]) -> None:
        if message_ids:
            await self._run(
                "DELETE FROM mail_triage WHERE user_id = %s AND message_id = ANY(%s)", (user_id, list(message_ids))
            )

    async def labels(self, user_id: UUID) -> dict[str, Label]:
        rows = await self._all(
            "SELECT message_id, needs_action, priority, reason_code, received_at FROM mail_triage "
            "WHERE user_id = %s AND expires_at > now()",
            (user_id,),
        )
        found = [
            Label(r["message_id"], r["needs_action"], r["priority"], r["reason_code"], r["received_at"]) for r in rows
        ]
        return {label.message_id: label for label in found}

    async def delta_link(self, user_id: UUID, resource: str) -> str | None:
        rows = await self._all(
            "SELECT delta_link FROM sync_state WHERE user_id = %s AND resource = %s", (user_id, resource)
        )
        return rows[0]["delta_link"] if rows else None

    async def save_delta_link(self, user_id: UUID, resource: str, link: str | None) -> None:
        await self._run(
            "INSERT INTO sync_state (user_id, resource, delta_link) VALUES (%s, %s, %s) "
            "ON CONFLICT (user_id, resource) DO UPDATE SET delta_link = EXCLUDED.delta_link, updated_at = now()",
            (user_id, resource, link),
        )

    async def add_feedback(self, user_id: UUID, kind: str, ref: str, rating: int) -> None:
        await self._run(
            "INSERT INTO feedback (user_id, target_kind, target_ref, rating) VALUES (%s, %s, %s, %s)",
            (user_id, kind, ref, rating),
        )


@dataclass
class MemoryStore:
    """The demo's store: plain dicts, gone on restart. The same rules as Postgres, including expiry."""

    known_users: list[UserContext] = field(default_factory=list)
    clock: Any = field(default=lambda: datetime.now(UTC))
    briefings: dict[tuple[UUID, date], tuple[dict[str, Any], datetime]] = field(default_factory=dict)
    triage: dict[tuple[UUID, str], tuple[Label, datetime]] = field(default_factory=dict)
    links: dict[tuple[UUID, str], str | None] = field(default_factory=dict)
    feedback: list[tuple[UUID, str, str, int]] = field(default_factory=list)

    async def users(self) -> list[UserContext]:
        return list(self.known_users)

    async def briefing(self, user_id: UUID, for_date: date) -> dict[str, Any] | None:
        found = self.briefings.get((user_id, for_date))
        if found is None or found[1] <= self.clock():
            return None
        return json.loads(json.dumps(found[0]))  # a copy, as the database would give

    async def save_briefing(self, user_id: UUID, for_date: date, data: dict[str, Any], expires_at: datetime) -> bool:
        found = self.briefings.get((user_id, for_date))
        if found is not None and found[1] > self.clock():
            return False
        self.briefings[(user_id, for_date)] = (json.loads(json.dumps(data)), expires_at)
        return True

    async def save_labels(self, user_id: UUID, labels: list[Label], expires_at: datetime) -> None:
        for label in labels:
            self.triage[(user_id, label.message_id)] = (label, expires_at)

    async def forget_labels(self, user_id: UUID, message_ids: list[str]) -> None:
        for message_id in message_ids:
            self.triage.pop((user_id, message_id), None)

    async def labels(self, user_id: UUID) -> dict[str, Label]:
        now = self.clock()
        return {mid: label for (uid, mid), (label, until) in self.triage.items() if uid == user_id and until > now}

    async def delta_link(self, user_id: UUID, resource: str) -> str | None:
        return self.links.get((user_id, resource))

    async def save_delta_link(self, user_id: UUID, resource: str, link: str | None) -> None:
        self.links[(user_id, resource)] = link

    async def add_feedback(self, user_id: UUID, kind: str, ref: str, rating: int) -> None:
        self.feedback.append((user_id, kind, ref, rating))

    async def purge(self) -> dict[str, int]:
        now = self.clock()
        old_briefings = [key for key, (_, until) in self.briefings.items() if until <= now]
        old_labels = [key for key, (_, until) in self.triage.items() if until <= now]
        for key in old_briefings:
            del self.briefings[key]
        for key in old_labels:
            del self.triage[key]
        return {"briefings": len(old_briefings), "mail_triage": len(old_labels)}


# -- the nightly purge (05 §11) ---------------------------------------------------------------------------------

# Rows with their own expiry time. Pending actions keep their 30 days of history from Phase 3, so they wait for it.
EXPIRING = ("link_codes", "documents", "chunks", "briefings", "mail_triage")


@dataclass(frozen=True)
class Retention:
    conversation_days: int = 30
    audit_days: int = 365
    feedback_days: int = 365


class Purge:
    """Deletes expired rows as the maintenance role (`app_maint`: read and delete only)."""

    def __init__(self, conninfo: str, retention: Retention) -> None:
        self._conninfo = conninfo
        self._retention = retention

    async def run(self) -> dict[str, int]:
        import psycopg

        counts: dict[str, int] = {}
        async with await psycopg.AsyncConnection.connect(self._conninfo, autocommit=True, connect_timeout=5) as conn:
            for table in EXPIRING:
                cursor = await conn.execute(f"DELETE FROM {table} WHERE expires_at <= now()")  # noqa: S608 (fixed names)
                counts[table] = cursor.rowcount
            cursor = await conn.execute(
                "DELETE FROM audit_log WHERE at < now() - %s", (timedelta(days=self._retention.audit_days),)
            )
            counts["audit_log"] = cursor.rowcount
            cursor = await conn.execute(
                "DELETE FROM feedback WHERE created_at < now() - %s", (timedelta(days=self._retention.feedback_days),)
            )
            counts["feedback"] = cursor.rowcount
            counts["conversations"] = await _purge_conversations(conn, self._retention.conversation_days)
        return counts


async def _purge_conversations(conn: Any, days: int) -> int:
    """Conversations whose last step is older than `days`. A LangGraph checkpoint has no time column, but every
    checkpoint records its time (`ts`), so a thread is old when its newest checkpoint is."""
    cursor = await conn.execute(
        "SELECT thread_id FROM checkpoints GROUP BY thread_id "
        "HAVING max((checkpoint->>'ts')::timestamptz) < now() - %s",
        (timedelta(days=days),),
    )
    threads = [row[0] for row in await cursor.fetchall()]
    if threads:
        for table in ("checkpoint_writes", "checkpoint_blobs", "checkpoints"):
            await conn.execute(f"DELETE FROM {table} WHERE thread_id = ANY(%s)", (threads,))  # noqa: S608 (fixed names)
    return len(threads)
