"""The M365 MCP server (02 D6): the read tools over MCP, built with the official MCP Python SDK (`MCPServer`).

- **One server per ToolSession.** Each tool is a closure over the session, so the signed-in user is fixed by code
  when the server is built. No tool argument can name a user, a mailbox or a Graph ID.
- **Read tools only,** each marked read-only. Write tools (Phase 3) will only propose; the executor acts after
  the user confirms on a card.
- **Failures are fixed messages.** A ToolError's own message, a short "sign in again" (the session is flagged so
  the bot shows the sign-in card), or a generic message for anything unexpected. Nothing else reaches the model or
  the SDK's log, so no content can leak through an exception or a traceback.
- **Arguments:** the tools check dates, references and lengths themselves, with short messages. Only a missing
  argument or one of the wrong type gets the SDK's own validation message.
- **Tool descriptions, the server instructions and the error messages live here,** with the tools they describe:
  they are part of the tool schema, not job prompts, so they aren't in `skills/` (02 §10).

In-process today: the agent connects with `mcp.Client(build_server(session))`. The server isn't exposed on any port.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError as McpToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from ..graph import SignInRequired
from ..security.spotlight import STANDING_INSTRUCTION
from . import read
from .session import ToolError, ToolSession

log = logging.getLogger(__name__)

SERVER_NAME = "m365-assistant"
INSTRUCTIONS = (
    "Read-only tools over the signed-in user's own Microsoft 365: people, mailbox settings, email and calendar. "
    "Results name items by reference (E1 email, M1 meeting, P1 person); use those references, never IDs or links. "
    + STANDING_INSTRUCTION
)
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
SIGN_IN_AGAIN = "The user's Microsoft 365 sign-in has expired. Stop, and tell them they'll be asked to sign in again."
UNEXPECTED = "The tool failed unexpectedly. Answer with what you have, or say it couldn't be checked."

# Descriptions only: the tools check formats and lengths themselves, with short messages. (The SDK's own
# validation errors quote the input and link to pydantic's docs, and neither belongs in a prompt.)
Name = Annotated[str, Field(description="A person's name as the user wrote it, such as 'Ahmed'.")]
Words = Annotated[str, Field(description="Words to look for in the subject, body or attachment names. May be empty.")]
Person = Annotated[str | None, Field(description="Only emails from this person: a name as the user wrote it.")]
Day = Annotated[str | None, Field(description="A date as YYYY-MM-DD.")]
StartDay = Annotated[str, Field(description="The first date, as YYYY-MM-DD.")]
Reference = Annotated[str, Field(description="An email's reference from an earlier result, such as E1.")]


def build_server(session: ToolSession) -> MCPServer:
    """An MCP server whose tools read only `session`'s user's Microsoft 365."""
    # log_level only matters if nothing configured logging yet: MCPServer calls logging.basicConfig, which does
    # nothing once logging_setup.configure() has run (it always runs first in __main__).
    server = MCPServer(SERVER_NAME, instructions=INSTRUCTIONS, log_level="WARNING")

    def tool(name: str, description: str):
        return server.tool(name=name, description=description, annotations=READ_ONLY, structured_output=False)

    @tool("people_resolve", "Find colleagues or contacts by name, people the user works with first. Use it when the "
          "user names a person. Returns references such as P1.")  # fmt: skip
    async def people_resolve(name: Name) -> str:
        return await _run(session, "people_resolve", read.people_resolve(session, name))

    @tool("mailbox_settings", "The user's time zone, working days and hours, language, and today's date and time.")
    async def mailbox_settings() -> str:
        return await _run(session, "mailbox_settings", read.mailbox_settings(session))

    @tool("mail_search", "Search the user's email. Returns up to 10 emails with references such as E1. Filter by "
          "sender name and by dates if the user gave them.")  # fmt: skip
    async def mail_search(query: Words, from_person: Person = None, since: Day = None, until: Day = None) -> str:
        return await _run(session, "mail_search", read.mail_search(session, query, from_person, since, until))

    @tool("mail_read", "Read one email from an earlier result, by its reference such as E1.")
    async def mail_read(ref: Reference) -> str:
        return await _run(session, "mail_read", read.mail_read(session, ref))

    @tool("calendar_view", "The user's meetings from start to end (dates as YYYY-MM-DD, both included, at most 31 "
          "days; end defaults to start). Returns references such as M1.")  # fmt: skip
    async def calendar_view(start: StartDay, end: Day = None) -> str:
        return await _run(session, "calendar_view", read.calendar_view(session, start, end))

    return server


async def _run(session: ToolSession, name: str, call: Awaitable[str]) -> str:
    try:
        return await call
    except ToolError as error:
        raise McpToolError(str(error)) from None
    except SignInRequired:
        session.needs_sign_in = True
        raise McpToolError(SIGN_IN_AGAIN) from None
    except Exception as error:  # the type only: its message or traceback could hold content
        log.warning("Tool %s failed unexpectedly: %s", name, type(error).__name__)
        raise McpToolError(UNEXPECTED) from None
