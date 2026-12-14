"""MSAL as a confidential client: the auth code flow with PKCE, and silent token refresh (04 §3).

MSAL is synchronous and makes network calls (tenant discovery, token redemption), so `SignIn` runs these methods
in a worker thread. `AuthClient` is the seam tests replace.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any, Protocol
from uuid import UUID

import msal

from m365_assistant.config import Settings
from m365_assistant.identity.tokens import TokenStore

# The delegated Graph permissions of IT request Part A (04 §5), requested together so the user consents once for
# Phases 1–3. MSAL adds openid, profile and offline_access itself. tests/unit/test_identity.py checks this list
# against 04 §5, so the code can't ask for a permission the design doesn't list.
GRAPH_SCOPES: tuple[str, ...] = (
    "User.Read",
    "User.ReadBasic.All",
    "People.Read",
    "MailboxSettings.Read",
    "Mail.Read",
    "Calendars.Read",
    "Mail.ReadWrite",
    "Mail.Send",
    "Calendars.ReadWrite",
    "Calendars.Read.Shared",
    "Files.Read.All",
    "Sites.Read.All",
    "Chat.Read",
    "ChatMessage.Send",
    "Tasks.ReadWrite",
)

type AppFactory = Callable[..., Any]  # msal.ConfidentialClientApplication or a test double


class AuthClient(Protocol):
    def start(self) -> dict[str, Any]:
        """A new auth code flow: MSAL's dict with `auth_uri`, `state`, the PKCE verifier and the nonce."""
        ...

    def finish(
        self, flow: dict[str, Any], response: dict[str, str]
    ) -> tuple[dict[str, Any], msal.SerializableTokenCache]:
        """Redeem the code. MSAL checks `state`, the nonce and PKCE. Returns its result and the new tokens."""
        ...

    def access_token(self, user_id: UUID) -> str | None:
        """A valid Graph access token for the user, refreshed if needed, or None when they must sign in again."""
        ...


class MsalAuth:
    def __init__(self, settings: Settings, tokens: TokenStore, factory: AppFactory | None = None) -> None:
        if settings.tenant_id is None or settings.client_id is None or settings.client_secret is None:
            raise ValueError("Sign-in needs TENANT_ID, CLIENT_ID and CLIENT_SECRET.")
        self._settings, self._tokens = settings, tokens
        self._secret = settings.client_secret.get_secret_value()
        self._factory = factory or msal.ConfidentialClientApplication
        self._apps: dict[UUID, Any] = {}  # one MSAL app per user, so its cache stays loaded
        self._lock = threading.Lock()

    def _app(self, cache: msal.TokenCache) -> Any:
        settings = self._settings
        return self._factory(
            settings.client_id,
            client_credential=self._secret,
            authority=f"https://login.microsoftonline.com/{settings.tenant_id}",
            token_cache=cache,
        )

    def start(self) -> dict[str, Any]:
        app = self._app(msal.SerializableTokenCache())
        return app.initiate_auth_code_flow(
            list(GRAPH_SCOPES), redirect_uri=self._settings.redirect_uri, prompt="select_account"
        )

    def finish(
        self, flow: dict[str, Any], response: dict[str, str]
    ) -> tuple[dict[str, Any], msal.SerializableTokenCache]:
        cache = msal.SerializableTokenCache()
        result = self._app(cache).acquire_token_by_auth_code_flow(flow, response)
        return result, cache

    def access_token(self, user_id: UUID) -> str | None:
        if not self._tokens.has_tokens(user_id):
            return None
        with self._lock:
            app = self._apps.get(user_id)
            if app is None:
                app = self._apps[user_id] = self._app(self._tokens.cache(user_id))
        accounts = app.get_accounts()
        if len(accounts) != 1:  # none, or a cache that isn't one person's: sign in again
            return None
        result = app.acquire_token_silent(list(GRAPH_SCOPES), account=accounts[0])
        return result.get("access_token") if result else None

    def forget(self, user_id: UUID) -> None:
        """Drop the loaded MSAL app after sign-out, so no tokens stay in memory."""
        with self._lock:
            self._apps.pop(user_id, None)
