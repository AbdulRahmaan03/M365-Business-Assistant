"""The flags `/healthz` shows (02 §9): whether Ollama, the background jobs and the token cache are working, beside
the database. Each is only up or down: no names, counts or times.

A check that fails or takes longer than 2 seconds counts as down, and nothing about why is shown or logged.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING

import httpx

if TYPE_CHECKING:
    from m365_assistant.db.store import Store
    from m365_assistant.identity.tokens import TokenStore

type Check = Callable[[], Awaitable[bool]]

TIMEOUT_S = 2.0


async def flags(checks: Mapping[str, Check]) -> dict[str, bool]:
    """Each check's flag, run one after another."""
    found: dict[str, bool] = {}
    for name, check in checks.items():
        try:
            async with asyncio.timeout(TIMEOUT_S):
                found[name] = bool(await check())
        except Exception:  # down, whatever the reason
            found[name] = False
    return found


def ollama(base_url: str, *, transport: httpx.AsyncBaseTransport | None = None) -> Check:
    """Ollama answers on this PC (its version endpoint: no model is loaded)."""

    async def check() -> bool:
        async with httpx.AsyncClient(transport=transport, timeout=TIMEOUT_S) as http:
            response = await http.get(f"{base_url.rstrip('/')}/api/version")
        return response.status_code == 200

    return check


def token_cache(tokens: TokenStore, store: Store) -> Check:
    """A signed-in user has tokens in the encrypted cache on this PC, so the background jobs can run for them."""

    async def check() -> bool:
        return any(tokens.has_tokens(user.user_id) for user in await store.users())

    return check
