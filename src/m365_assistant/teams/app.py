"""Builds and serves the Teams SDK app (02 §8.1, §10).

The bot runs in local mode only, for the Agents Playground: no Bot Framework credentials, requests accepted without
a token, and the local-mode guards in guard.py on both directions. Real Teams (APP_ENV=pilot) arrives in Phase 4
with JWT validation on. With DATA_MODE=real the handlers ask unknown users to sign in (identity/).
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from typing import Any

import uvicorn
from fastapi import FastAPI
from microsoft_teams.apps import App, FastAPIAdapter
from microsoft_teams.common import Client

from m365_assistant.config import ConfigError, Settings
from m365_assistant.teams import handlers
from m365_assistant.teams.guard import LocalOnly, LoopbackOnly

MESSAGING_PATH = "/api/messages"
# The SDK falls back to these environment variables for Bot Framework credentials. config.py reads the
# assistant's own values from .env, so in local mode they must not be in the environment at all.
SDK_CREDENTIAL_VARS = ("CLIENT_ID", "CLIENT_SECRET", "TENANT_ID", "MANAGED_IDENTITY_CLIENT_ID")


def build_app(
    settings: Settings, *, middlewares: Sequence[Any] = (), bot_handlers: handlers.Handlers | None = None
) -> App:
    """The bot for the Agents Playground. `middlewares` run after the outbound guard (tests use one to record
    replies instead of sending them). `bot_handlers` defaults to the synthetic-data handlers (no sign-in)."""
    if settings.app_env != "local":
        raise ConfigError(
            "APP_ENV=pilot runs the bot in real Teams, which arrives in Phase 4 (IT request Part B). "
            "Use APP_ENV=local with the Agents Playground."
        )
    if found := [name for name in SDK_CREDENTIAL_VARS if os.environ.get(name)]:
        raise ConfigError(
            f"{', '.join(found)} is set in this shell's environment. In local mode the bot runs without Bot "
            "Framework credentials, and the assistant reads its own from .env. Remove them from the environment."
        )

    api = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    api.add_middleware(LocalOnly, port=settings.bot_port, path=MESSAGING_PATH)

    def server(app: FastAPI) -> uvicorn.Server:
        config = uvicorn.Config(
            app, host=settings.bind_host, port=settings.bot_port, access_log=False, log_config=None, server_header=False
        )
        return uvicorn.Server(config)

    http = Client()
    http.use(LoopbackOnly())
    for middleware in middlewares:
        http.use(middleware)

    app = App(
        http_server_adapter=FastAPIAdapter(app=api, server_factory=server),
        client=http,
        messaging_endpoint=MESSAGING_PATH,
        dangerously_allow_unauthenticated_requests=True,  # local mode only; checked above
    )
    if app.credentials is not None:  # the SDK found credentials somewhere: refuse rather than send tokens anywhere
        raise ConfigError("The Teams SDK found Bot Framework credentials, which local mode doesn't allow.")
    chosen = bot_handlers or handlers.Handlers()
    app.on_message(chosen.on_message)
    app.on_card_action(chosen.on_card_action)
    return app


async def serve(settings: Settings, bot_handlers: handlers.Handlers | None = None) -> None:
    """Run the bot until stopped (Ctrl+C)."""
    await build_app(settings, bot_handlers=bot_handlers).start(settings.bot_port)
