"""Small fakes shared by tests."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

import msal
from pydantic import BaseModel

from m365_assistant.config import DataClass
from m365_assistant.identity import LinkedUser
from m365_assistant.llm.types import LLMError, LLMResult, Message


class FakeProvider:
    """A provider that returns scripted replies and records what it was sent."""

    def __init__(self, name: str, allowed: Iterable[DataClass], replies: Iterable[str | Exception] = ()) -> None:
        self.name = name
        self.model = name
        self.allowed_data = frozenset(allowed)
        self.calls: list[list[Message]] = []
        self._replies = list(replies)

    async def generate(
        self, messages: list[Message], *, schema: type[BaseModel] | None, max_tokens: int, temperature: float
    ) -> LLMResult:
        self.calls.append(list(messages))
        reply = self._replies.pop(0) if self._replies else "ok"
        if isinstance(reply, Exception):
            raise reply
        return LLMResult(
            text=reply, provider=self.name, model=self.model, total_ms=1.0, prompt_tokens=10, output_tokens=5, ttft_ms=2
        )

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            raise LLMError("nothing to embed")
        return [[float(len(t)), 0.0, 1.0] for t in texts]


LOCAL = (DataClass.REAL, DataClass.SYNTHETIC)
SYNTHETIC_ONLY = (DataClass.SYNTHETIC,)


class FakeIdentityStore:
    """IdentityStore in memory, with the same rules as the PostgreSQL one."""

    def __init__(self, now: Callable[[], datetime]) -> None:
        self.now = now
        self.codes: dict[str, dict[str, Any]] = {}
        self.users: dict[str, LinkedUser] = {}  # by Entra oid
        self.audits: list[dict[str, Any]] = []
        self.up = True

    async def add_link_code(self, code_hash: str, teams_id: str, expires_at: datetime) -> None:
        self.codes[code_hash] = {"teams_id": teams_id, "expires_at": expires_at, "used": False}

    def _valid(self, code_hash: str) -> dict[str, Any] | None:
        code = self.codes.get(code_hash)
        return code if code and not code["used"] and code["expires_at"] > self.now() else None

    async def peek_link_code(self, code_hash: str) -> str | None:
        code = self._valid(code_hash)
        return code["teams_id"] if code else None

    async def use_link_code(self, code_hash: str) -> str | None:
        code = self._valid(code_hash)
        if code is None:
            return None
        code["used"] = True
        return code["teams_id"]

    async def user_by_teams_id(self, teams_id: str) -> LinkedUser | None:
        return next((u for u in self.users.values() if u.teams_id == teams_id), None)

    async def user_by_oid(self, entra_oid: str) -> LinkedUser | None:
        return self.users.get(entra_oid)

    async def link(self, entra_oid: str, tenant_id: str, teams_id: str, display_name: str) -> LinkedUser:
        for oid, user in list(self.users.items()):
            if user.teams_id == teams_id and oid != entra_oid:
                self.users[oid] = replace(user, teams_id=None)
        existing = self.users.get(entra_oid)
        user_id = existing.id if existing else uuid4()
        self.users[entra_oid] = LinkedUser(user_id, entra_oid, tenant_id, display_name, teams_id)
        return self.users[entra_oid]

    async def audit(
        self, event: str, *, user_id: UUID | None = None, outcome: str, detail: dict[str, Any] | None = None
    ) -> None:
        self.audits.append({"event": event, "user_id": user_id, "outcome": outcome, "detail": detail or {}})

    async def ping(self) -> bool:
        return self.up


class FakeAuth:
    """AuthClient without Microsoft: `claims` is what the next redeemed ID token says."""

    def __init__(self, tenant_id: str, oid: str = "11111111-aaaa-4bbb-8ccc-000000000001") -> None:
        self.claims: dict[str, Any] = {"oid": oid, "tid": tenant_id, "name": "Pilot User"}
        self.error: str | None = None
        self.started = 0
        self.finished: list[tuple[dict[str, Any], dict[str, str]]] = []
        self.tokens: dict[UUID, str] = {}

    def start(self) -> dict[str, Any]:
        self.started += 1
        state = f"state-{self.started}"
        return {"state": state, "auth_uri": f"https://login.microsoftonline.com/x/authorize?state={state}"}

    def finish(self, flow: dict[str, Any], response: dict[str, str]) -> tuple[dict[str, Any], Any]:
        self.finished.append((flow, response))
        cache = msal.SerializableTokenCache()
        if self.error:
            return {"error": self.error}, cache
        cache.add({"client_id": "c", "scope": ["User.Read"], "token_endpoint": "https://login.microsoftonline.com/t",
                   "response": {"access_token": "ACCESS-MARKER-123", "refresh_token": "REFRESH-MARKER-456",
                                "token_type": "Bearer", "expires_in": 3600}})  # fmt: skip
        return {"access_token": "ACCESS-MARKER-123", "id_token_claims": dict(self.claims)}, cache

    def access_token(self, user_id: UUID) -> str | None:
        return self.tokens.get(user_id)
