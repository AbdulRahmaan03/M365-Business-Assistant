"""Linked users, one-time link codes and the audit trail for sign-in, in PostgreSQL (02 §11).

Only the SHA-256 hash of a link code is stored. The audit log records events and outcomes, never tokens or
content. `IdentityStore` is the seam: tests use an in-memory version (tests/fakes.py).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


@dataclass(frozen=True, slots=True)
class LinkedUser:
    id: UUID
    entra_oid: str
    tenant_id: str
    display_name: str
    teams_id: str | None


class IdentityStore(Protocol):
    async def add_link_code(self, code_hash: str, teams_id: str, expires_at: datetime) -> None: ...

    async def peek_link_code(self, code_hash: str) -> str | None:
        """The Teams user a code was issued for, if it's unused and unexpired. Doesn't use it up."""
        ...

    async def use_link_code(self, code_hash: str) -> str | None:
        """Mark a valid code used, once only (an atomic update). Returns its Teams user, or None."""
        ...

    async def user_by_teams_id(self, teams_id: str) -> LinkedUser | None: ...

    async def user_by_oid(self, entra_oid: str) -> LinkedUser | None: ...

    async def link(self, entra_oid: str, tenant_id: str, teams_id: str, display_name: str) -> LinkedUser:
        """Create or update the user for this Entra account and tie it to the Teams user, taking the Teams user
        from any other account that held it (local mode, where the Playground's user is a stand-in)."""
        ...

    async def audit(
        self, event: str, *, user_id: UUID | None = None, outcome: str, detail: dict[str, Any] | None = None
    ) -> None: ...

    async def ping(self) -> bool: ...


class PostgresIdentityStore:
    """One short connection per call. The pool arrives with the Graph client (`psycopg[pool]`, 02 §13)."""

    def __init__(self, conninfo: str) -> None:
        self._conninfo = conninfo

    async def _connect(self) -> psycopg.AsyncConnection[dict[str, Any]]:
        return await psycopg.AsyncConnection.connect(
            self._conninfo, autocommit=True, row_factory=dict_row, connect_timeout=5
        )

    async def add_link_code(self, code_hash: str, teams_id: str, expires_at: datetime) -> None:
        async with await self._connect() as conn:
            await conn.execute(
                "INSERT INTO link_codes (code_hash, teams_aad_object_id, expires_at) VALUES (%s, %s, %s)",
                (code_hash, teams_id, expires_at),
            )

    async def peek_link_code(self, code_hash: str) -> str | None:
        async with await self._connect() as conn:
            cur = await conn.execute(
                "SELECT teams_aad_object_id FROM link_codes WHERE code_hash = %s AND used_at IS NULL "
                "AND expires_at > now()",
                (code_hash,),
            )
            row = await cur.fetchone()
        return None if row is None else row["teams_aad_object_id"]

    async def use_link_code(self, code_hash: str) -> str | None:
        async with await self._connect() as conn:
            cur = await conn.execute(
                "UPDATE link_codes SET used_at = now() WHERE code_hash = %s AND used_at IS NULL "
                "AND expires_at > now() RETURNING teams_aad_object_id",
                (code_hash,),
            )
            row = await cur.fetchone()
        return None if row is None else row["teams_aad_object_id"]

    async def user_by_teams_id(self, teams_id: str) -> LinkedUser | None:
        return await self._one(
            "SELECT id, entra_oid, tenant_id, display_name, teams_aad_object_id AS teams_id FROM users "
            "WHERE teams_aad_object_id = %s",
            (teams_id,),
        )

    async def user_by_oid(self, entra_oid: str) -> LinkedUser | None:
        return await self._one(
            "SELECT id, entra_oid, tenant_id, display_name, teams_aad_object_id AS teams_id FROM users "
            "WHERE entra_oid = %s",
            (entra_oid,),
        )

    async def link(self, entra_oid: str, tenant_id: str, teams_id: str, display_name: str) -> LinkedUser:
        async with await self._connect() as conn, conn.transaction():
            await conn.execute(
                "UPDATE users SET teams_aad_object_id = NULL WHERE teams_aad_object_id = %s AND entra_oid <> %s",
                (teams_id, entra_oid),
            )
            cur = await conn.execute(
                "INSERT INTO users (entra_oid, tenant_id, display_name, teams_aad_object_id, last_seen_at) "
                "VALUES (%s, %s, %s, %s, now()) "
                "ON CONFLICT (entra_oid) DO UPDATE SET tenant_id = EXCLUDED.tenant_id, "
                "display_name = EXCLUDED.display_name, teams_aad_object_id = EXCLUDED.teams_aad_object_id, "
                "last_seen_at = now() "
                "RETURNING id, entra_oid, tenant_id, display_name, teams_aad_object_id AS teams_id",
                (entra_oid, tenant_id, display_name, teams_id),
            )
            row = await cur.fetchone()
        if row is None:  # INSERT … ON CONFLICT DO UPDATE … RETURNING always returns the row
            raise RuntimeError("Linking the user returned no row.")
        return LinkedUser(**row)

    async def audit(
        self, event: str, *, user_id: UUID | None = None, outcome: str, detail: dict[str, Any] | None = None
    ) -> None:
        async with await self._connect() as conn:
            await conn.execute(
                "INSERT INTO audit_log (user_id, event, outcome, detail) VALUES (%s, %s, %s, %s)",
                (user_id, event, outcome, Jsonb(detail or {})),
            )

    async def ping(self) -> bool:
        try:
            async with await self._connect() as conn:
                await conn.execute("SELECT 1")
        except psycopg.Error:
            return False
        return True

    async def _one(self, query: str, params: tuple[Any, ...]) -> LinkedUser | None:
        async with await self._connect() as conn:
            cur = await conn.execute(query, params)  # type: ignore[arg-type]
            row = await cur.fetchone()
        return None if row is None else LinkedUser(**row)
