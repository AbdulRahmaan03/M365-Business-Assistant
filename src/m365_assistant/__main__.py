"""Start the assistant: `python -m m365_assistant`.

The bot for the Agents Playground listens on 127.0.0.1:3978. With synthetic data the agent answers as DemoCo's
pilot user. With DATA_MODE=real the sign-in server joins it on 127.0.0.1:8000, in the same asyncio loop (02 §8.1),
and signed-in users get the echo until the agent is wired to real data after the IT security review. The scheduler
arrives later in Phase 1.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from typing import Any

from m365_assistant import logging_setup
from m365_assistant.config import ConfigError, DataClass, Settings, load_settings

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
            await serve(settings, handlers.Handlers(agent=agent))
        return

    from m365_assistant.identity import MsalAuth, PostgresIdentityStore, SignIn, TokenStore
    from m365_assistant.web import build_web_app, web_server

    tokens = TokenStore()
    store = PostgresIdentityStore(settings.database_url.get_secret_value())
    if not await store.ping():
        raise ConfigError("The database isn't reachable. Start it with: docker compose up -d db")
    sign_in = SignIn(settings, store, MsalAuth(settings, tokens), tokens)
    if warning := settings.secret_expiry_warning():
        log.warning("%s", warning)
    web = web_server(settings, build_web_app(settings, sign_in, store))
    log.info("Bot listening on http://%s:%s%s (real data)", settings.bind_host, settings.bot_port, MESSAGING_PATH)
    log.info("Sign-in pages on http://localhost:%s", settings.web_port)
    await asyncio.gather(serve(settings, handlers.Handlers(sign_in)), web.serve())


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
