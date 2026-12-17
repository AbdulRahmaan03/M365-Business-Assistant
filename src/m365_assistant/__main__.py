"""Start the assistant: `python -m m365_assistant`.

The bot for the Agents Playground listens on 127.0.0.1:3978. With synthetic data the agent answers as DemoCo's
pilot user. With DATA_MODE=real the sign-in server joins it on 127.0.0.1:8000, in the same asyncio loop (02 §8.1),
with the agent on each signed-in user's own Microsoft 365. The background jobs (inbox triage, the daily briefing and
the nightly purge) run in the same loop, every 5 minutes.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from typing import TYPE_CHECKING, Any

from m365_assistant import logging_setup
from m365_assistant.config import ConfigError, DataClass, Settings, load_settings

if TYPE_CHECKING:
    from m365_assistant.identity import IdentityStore

log = logging.getLogger("m365_assistant")


async def run(settings: Settings) -> None:
    from m365_assistant.teams import handlers  # imports the Teams SDK, which is slow to load
    from m365_assistant.teams.app import MESSAGING_PATH, serve

    if settings.data_mode is not DataClass.REAL:
        from m365_assistant.agent.assistant import demo_agent

        async with demo_agent(settings) as agent:
            log.info(
                "Bot listening on http://%s:%s%s (synthetic data, agent on DemoCo)",
                settings.bind_host,
                settings.bot_port,
                MESSAGING_PATH,
            )
            jobs = asyncio.create_task(agent.jobs.run_forever()) if agent.jobs is not None else None
            try:
                await serve(settings, handlers.Handlers(agent=agent))
            finally:
                if jobs is not None:
                    jobs.cancel()
        return

    from m365_assistant.agent.assistant import real_agent
    from m365_assistant.identity import MsalAuth, PostgresIdentityStore, SignIn, TokenStore
    from m365_assistant.web import build_web_app, health, web_server

    # The LangSmith SDK reads only the process environment: give it the checked settings (05 I2).
    os.environ.update(settings.tracing_environment())

    tokens = TokenStore()
    store = PostgresIdentityStore(settings.database_url.get_secret_value())
    if not await store.ping():
        raise ConfigError("The database isn't reachable. Start it with: docker compose up -d db")
    await audit_start(store, settings)
    sign_in = SignIn(settings, store, MsalAuth(settings, tokens), tokens)
    if warning := settings.secret_expiry_warning():
        log.warning("%s", warning)
    async with real_agent(settings, sign_in.access_token) as agent:
        assert agent.jobs is not None and agent.store is not None  # noqa: S101 (the real agent always has both)
        checks = {
            "ollama": health.ollama(settings.ollama_base_url),
            "scheduler": agent.jobs.healthy,
            "token_cache": health.token_cache(tokens, agent.store),
        }
        web = web_server(settings, build_web_app(settings, sign_in, store, checks=checks))
        log.info("Bot listening on http://%s:%s%s (real data)", settings.bind_host, settings.bot_port, MESSAGING_PATH)
        log.info("Sign-in pages on http://localhost:%s", settings.web_port)
        await asyncio.gather(serve(settings, handlers.Handlers(sign_in, agent)), web.serve(), agent.jobs.run_forever())


async def audit_start(store: IdentityStore, settings: Settings) -> None:
    """The start, in the audit log with its modes and nothing else (05 §13)."""
    detail = {"data_mode": settings.data_mode.value, "app_env": settings.app_env}
    await store.audit("startup", outcome="ok", detail=detail)


def main() -> int:
    try:
        settings = load_settings()
    except ConfigError as error:
        print(error, file=sys.stderr)
        return 2
    logging_setup.configure()
    # psycopg's async driver can't use Windows' default Proactor loop (02 §8.1).
    loop: dict[str, Any] = {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    try:
        asyncio.run(run(settings), **loop)
    except ConfigError as error:
        log.error("%s", error)
        print(error, file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
