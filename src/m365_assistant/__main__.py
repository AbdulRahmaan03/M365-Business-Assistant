"""Start the assistant: `python -m m365_assistant`.

Phase 0 starts the bot for the Agents Playground on 127.0.0.1:3978. The sign-in server and the scheduler join it
in Phase 1 (02 §8.1).
"""

from __future__ import annotations

import asyncio
import logging
import sys

from m365_assistant import logging_setup
from m365_assistant.config import ConfigError, load_settings

log = logging.getLogger("m365_assistant")


def main() -> int:
    try:
        settings = load_settings()
    except ConfigError as error:
        print(error, file=sys.stderr)
        return 2
    logging_setup.configure()
    from m365_assistant.teams.app import MESSAGING_PATH, serve  # imports the Teams SDK, which is slow to load

    log.info("Bot listening on http://%s:%s%s", settings.bind_host, settings.bot_port, MESSAGING_PATH)
    try:
        asyncio.run(serve(settings))
    except ConfigError as error:
        log.error("%s", error)
        print(error, file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
