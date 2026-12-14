"""The M365 MCP server (02 D6, official MCP SDK): exactly the five read tools, read-only, bound to one user's session,
with fixed error messages and nothing from content in the logs. Called through the SDK's own in-memory client."""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

import pytest
from mcp import Client

from m365_assistant.graph import GraphError, Json, SignInRequired, UserContext
from m365_assistant.graph.mock import MockGraph
from m365_assistant.security.spotlight import STANDING_INSTRUCTION
from m365_assistant.tools import ToolSession, mail_search
from m365_assistant.tools.server import SIGN_IN_AGAIN, UNEXPECTED, build_server

CATALOGUE = {"people_resolve", "mailbox_settings", "mail_search", "mail_read", "calendar_view"}  # 02 §10, Phase 1
USER = UserContext(UUID(int=9), "oid", "tid")


class Failing:
    """A GraphApi whose every call fails with `error`."""

    def __init__(self, error: Exception) -> None:
        self.error = error

    async def get(self, user: UserContext, path: str, **_: Any) -> Json:
        raise self.error

    async def read_post(self, user: UserContext, path: str, body: Json) -> Json:
        raise self.error


def text(result: Any) -> str:
    (block,) = result.content
    return block.text


async def test_the_server_offers_exactly_the_read_tools(graph: MockGraph, omar: UserContext) -> None:
    async with Client(build_server(ToolSession(omar, graph))) as client:
        tools = (await client.list_tools()).tools
    assert {t.name for t in tools} == CATALOGUE
    for tool in tools:
        assert tool.annotations is not None and tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        properties = set(tool.input_schema.get("properties", {}))
        assert not properties & {"user", "user_id", "oid", "tenant_id", "upn", "mailbox", "message_id", "event_id"}
        assert all(p.get("description") for p in tool.input_schema.get("properties", {}).values())


def test_the_server_tells_clients_content_is_data(graph: MockGraph, omar: UserContext) -> None:
    server = build_server(ToolSession(omar, graph))
    assert STANDING_INSTRUCTION in (server.instructions or "")


async def test_a_tool_call_returns_what_the_tool_wrote(graph: MockGraph, omar: UserContext) -> None:
    session = ToolSession(omar, graph, now=lambda: graph.now)
    async with Client(build_server(session)) as client:
        result = await client.call_tool("mail_search", {"query": "delivery", "from_person": "Sarah Collins"})
        read = await client.call_tool("mail_read", {"ref": "E1"})
    assert result.is_error is False and result.structured_content is None
    assert text(result) == await mail_search(session, "delivery", "Sarah Collins")  # same session, same references
    assert read.is_error is False and f"<<end {session.boundary}>>" in text(read)


@pytest.mark.parametrize(
    ("tool", "arguments", "words"),
    [
        ("calendar_view", {"start": "21-01-2027"}, "YYYY-MM-DD"),
        ("mail_read", {"ref": "E9x"}, "reference"),
        ("mail_read", {"ref": "E1"}, "reference"),  # nothing found yet in this session
        ("people_resolve", {"name": " "}, "name"),
    ],
)
async def test_bad_arguments_get_short_messages(
    graph: MockGraph, omar: UserContext, tool: str, arguments: Json, words: str
) -> None:
    async with Client(build_server(ToolSession(omar, graph))) as client:
        result = await client.call_tool(tool, arguments)
    assert result.is_error is True and words in text(result)
    assert "http" not in text(result) and "pydantic" not in text(result) and "21-01-2027" not in text(result)


async def test_a_lost_sign_in_flags_the_session() -> None:
    session = ToolSession(USER, Failing(SignInRequired()))
    async with Client(build_server(session)) as client:
        result = await client.call_tool("people_resolve", {"name": "Ahmed"})
    assert result.is_error is True and text(result).endswith(SIGN_IN_AGAIN)  # after the SDK's 'Error executing tool'
    assert session.needs_sign_in is True


async def test_graph_errors_stay_short() -> None:
    session = ToolSession(USER, Failing(GraphError(403, "ErrorAccessDenied", "DETAIL-MARKER")))
    async with Client(build_server(session)) as client:
        result = await client.call_tool("mailbox_settings", {})
    assert result.is_error is True and "access" in text(result) and "DETAIL-MARKER" not in text(result)


async def test_a_crash_shows_nothing_of_its_message_or_traceback(caplog: pytest.LogCaptureFixture) -> None:
    session = ToolSession(USER, Failing(KeyError("CONTENT-MARKER from an email")))
    with caplog.at_level(logging.INFO):
        async with Client(build_server(session)) as client:
            result = await client.call_tool("people_resolve", {"name": "Ahmed"})
    assert result.is_error is True and text(result).endswith(UNEXPECTED)
    assert any("people_resolve failed unexpectedly: KeyError" in r.getMessage() for r in caplog.records)
    assert not any(r.exc_info for r in caplog.records)
    assert "CONTENT-MARKER" not in caplog.text


async def test_each_server_reads_only_its_own_user(graph: MockGraph, omar: UserContext, ahmed: UserContext) -> None:
    async with Client(build_server(ToolSession(omar, graph))) as omars:
        await omars.call_tool("mail_search", {"query": "delivery"})
        assert (await omars.call_tool("mail_read", {"ref": "E1"})).is_error is False
    async with Client(build_server(ToolSession(ahmed, graph))) as ahmeds:
        assert (await ahmeds.call_tool("mail_read", {"ref": "E1"})).is_error is True


async def test_the_logs_hold_no_content(graph: MockGraph, omar: UserContext, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO):
        async with Client(build_server(ToolSession(omar, graph, now=lambda: graph.now))) as client:
            await client.call_tool("people_resolve", {"name": "Ahmed"})
            await client.call_tool("mail_search", {"query": "delivery", "from_person": "Sarah Collins"})
            await client.call_tool("mail_read", {"ref": "E1"})
            await client.call_tool("mail_read", {"ref": "E77"})
    for content in ("Ahmed", "delivery", "Sarah", "Revised", "Dear Omar", "democo.example"):
        assert content not in caplog.text


def test_building_a_server_leaves_the_apps_logging_alone(graph: MockGraph, omar: UserContext) -> None:
    root = logging.getLogger()
    before = (list(root.handlers), root.level)
    build_server(ToolSession(omar, graph))
    assert (list(root.handlers), root.level) == before
