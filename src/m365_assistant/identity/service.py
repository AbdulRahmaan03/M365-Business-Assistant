"""The sign-in rules (04 §3, 05 S2 and S3).

1. The bot issues a one-time link code for a Teams user: 128 random bits, stored hashed, valid 10 minutes.
2. `/auth/login?link=…` checks the code without using it, starts MSAL's auth code flow (state, PKCE, nonce), and
   ties the flow to this browser with a random cookie.
3. `/auth/callback` takes the flow by its `state` (once), checks the cookie, lets MSAL redeem the code and check
   state and nonce, then checks the tenant and the account, uses up the link code, links the user and saves the
   tokens in the encrypted cache. Every refusal is audited, without tokens or content.

Account rule: with real Teams (`APP_ENV=pilot`) the Entra `oid` must equal the Teams user's `aadObjectId`. The
Agents Playground's user is a stand-in, so in local mode the Playground user is bound to the account that signs
in, but never to a second account while the first is linked: "a different account is refused".
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, NoReturn
from uuid import UUID

from m365_assistant.config import Settings
from m365_assistant.identity.msal_auth import AuthClient
from m365_assistant.identity.store import IdentityStore, LinkedUser
from m365_assistant.identity.tokens import TokenStore

log = logging.getLogger(__name__)

LINK_CODE_TTL = timedelta(minutes=10)
MAX_PENDING = 20  # sign-ins started but not finished; one person rarely has more than one
LOGIN_PATH = "/auth/login"


class SignInRefused(Exception):
    """A sign-in step was refused. `reason` is a fixed code for the audit log; `message` is for the user."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(reason)
        self.reason, self.message = reason, message


@dataclass(frozen=True, slots=True)
class _Pending:
    flow: dict[str, Any]
    code_hash: str
    teams_id: str
    browser_hash: str
    expires_at: datetime


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _expired() -> SignInRefused:
    return SignInRefused(
        "link_code",
        "This sign-in link has expired (links work for 10 minutes) or was already used. "
        "In the chat, type sign in to get a new link.",
    )


def _restart() -> SignInRefused:
    return SignInRefused(
        "state",
        "This sign-in took more than 10 minutes, or wasn't started from this page. "
        "In the chat, type sign in to get a new link.",
    )


class SignIn:
    def __init__(
        self,
        settings: Settings,
        store: IdentityStore,
        auth: AuthClient,
        tokens: TokenStore,
        *,
        now: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._settings, self._store, self._auth, self._tokens, self._now = settings, store, auth, tokens, now
        self._pending: dict[str, _Pending] = {}
        self.strict = settings.app_env != "local"

    # -- the bot side ----------------------------------------------------------------------------------------

    async def link_url(self, teams_id: str) -> str:
        """A one-time sign-in link for this Teams user."""
        code = secrets.token_urlsafe(16)  # 128 bits
        await self._store.add_link_code(_hash(code), teams_id, self._now() + LINK_CODE_TTL)
        return f"http://localhost:{self._settings.web_port}{LOGIN_PATH}?link={code}"

    async def status(self, teams_id: str) -> LinkedUser | None:
        """The linked user, if they have tokens on this PC."""
        user = await self._store.user_by_teams_id(teams_id)
        return user if user is not None and self._tokens.has_tokens(user.id) else None

    async def sign_out(self, teams_id: str) -> bool:
        """Remove the user's tokens. False when there was nothing to remove."""
        user = await self._store.user_by_teams_id(teams_id)
        if user is None or not self._tokens.has_tokens(user.id):
            return False
        self._tokens.remove(user.id)
        forget = getattr(self._auth, "forget", None)
        if forget is not None:
            forget(user.id)
        await self._store.audit("signout", user_id=user.id, outcome="ok")
        return True

    async def access_token(self, user_id: UUID) -> str | None:
        return await asyncio.to_thread(self._auth.access_token, user_id)

    # -- the browser side ------------------------------------------------------------------------------------

    async def begin(self, code: str) -> tuple[str, str]:
        """Check a link code and start the auth code flow. Returns the Entra URL and the browser key (cookie)."""
        if not code or len(code) > 64:
            raise _expired()
        code_hash = _hash(code)
        teams_id = await self._store.peek_link_code(code_hash)
        if teams_id is None:
            await self._store.audit("signin", outcome="refused", detail={"reason": "link_code"})
            raise _expired()
        flow = await asyncio.to_thread(self._auth.start)
        browser_key = secrets.token_urlsafe(32)
        self._prune()
        self._pending[flow["state"]] = _Pending(
            flow, code_hash, teams_id, _hash(browser_key), self._now() + LINK_CODE_TTL
        )
        return flow["auth_uri"], browser_key

    async def complete(self, response: dict[str, str], browser_key: str | None) -> LinkedUser:
        """Finish the sign-in from the callback's query parameters and the browser's cookie."""
        pending = self._pending.pop(response.get("state", ""), None)
        if pending is None or pending.expires_at <= self._now():
            await self._refuse(_restart())
        if browser_key is None or not hmac.compare_digest(_hash(browser_key), pending.browser_hash):
            await self._refuse(
                SignInRefused("browser", "Finish signing in in the same browser you started in."),
            )
        if "error" in response:  # the user cancelled, or Entra refused (for example, not assigned to the app)
            await self._refuse(
                SignInRefused("entra", "Microsoft didn't complete the sign-in, so nothing was linked."),
                detail={"error": str(response["error"])[:64]},
            )
        result, cache = await asyncio.to_thread(self._auth.finish, pending.flow, response)
        if "error" in result:
            await self._refuse(
                SignInRefused("entra", "Microsoft didn't complete the sign-in, so nothing was linked."),
                detail={"error": str(result["error"])[:64]},
            )
        claims = result.get("id_token_claims") or {}
        oid, tid = str(claims.get("oid", "")), str(claims.get("tid", ""))
        if not oid or tid.lower() != (self._settings.tenant_id or "").lower():
            await self._refuse(SignInRefused("tenant", "That account isn't from your organisation."))
        await self._check_account(pending.teams_id, oid)
        teams_id = await self._store.use_link_code(pending.code_hash)
        if teams_id is None:  # used or expired while the user was at Microsoft
            await self._refuse(_expired())
        name = str(claims.get("name") or claims.get("preferred_username") or "you")[:200]
        user = await self._store.link(oid, tid, teams_id, name)
        self._tokens.save(user.id, cache)
        await self._store.audit("signin", user_id=user.id, outcome="linked", detail={"strict": self.strict})
        return user

    async def _check_account(self, teams_id: str, oid: str) -> None:
        different = SignInRefused(
            "account", "You signed in with a different account from the one linked to this chat, so it was refused."
        )
        if self.strict and oid.lower() != teams_id.lower():
            await self._refuse(different)
        linked = await self._store.user_by_teams_id(teams_id)
        if linked is not None and linked.entra_oid != oid:
            await self._refuse(different, user_id=linked.id)

    async def _refuse(
        self, refusal: SignInRefused, *, user_id: UUID | None = None, detail: dict[str, Any] | None = None
    ) -> NoReturn:
        log.warning("Sign-in refused: %s", refusal.reason)
        await self._store.audit(
            "signin", user_id=user_id, outcome="refused", detail={"reason": refusal.reason, **(detail or {})}
        )
        raise refusal

    def _prune(self) -> None:
        now = self._now()
        for state in [s for s, p in self._pending.items() if p.expires_at <= now]:
            del self._pending[state]
        while len(self._pending) >= MAX_PENDING:  # drop the oldest
            del self._pending[next(iter(self._pending))]
