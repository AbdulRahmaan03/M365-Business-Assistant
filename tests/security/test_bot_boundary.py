"""The bot endpoint in local mode (05 S1, 02 TB1): what reaches it, where replies may go, and when it won't start.

Requests go through the real Teams SDK app in memory. Replies are recorded by an SDK HTTP middleware that runs
after the outbound guard, so nothing leaves the test.
"""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import httpx2
import pytest
from dotenv import find_dotenv, load_dotenv

from m365_assistant.config import ConfigError
from m365_assistant.teams.app import build_app
from m365_assistant.teams.guard import MAX_BODY_BYTES, LoopbackOnly, OutboundRefused
from tests.conftest import make_settings

PLAYGROUND = "http://127.0.0.1:56150/_connector"


class Recorder:
    """Stands in for the Playground's connector: records each outbound call and answers 200."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []

    def send(self, context: Any, next: Any) -> httpx2.Response:
        self.calls.append((context.method, context.url, context.json))
        return httpx2.Response(200, json={"id": "reply"}, request=httpx2.Request(context.method, context.url))


def activity(**changes: Any) -> dict[str, Any]:
    message = {
        "type": "message",
        "id": "m1",
        "channelId": "msteams",
        "serviceUrl": PLAYGROUND,
        "from": {"id": "user-1", "name": "Omar Haddad"},
        "conversation": {"id": "conv-1", "conversationType": "personal"},
        "recipient": {"id": "bot-1", "name": "Assistant"},
        "text": "hello",
    }
    return {key: value for key, value in {**message, **changes}.items() if value is not None}


@pytest.fixture
async def bot() -> AsyncIterator[SimpleNamespace]:
    recorder = Recorder()
    app = build_app(make_settings(), middlewares=[recorder])
    await app.initialize()
    transport = httpx.ASGITransport(app=app.server.adapter.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:3978") as client:
        yield SimpleNamespace(client=client, sent=recorder.calls, app=app)


async def test_a_local_message_gets_an_echo(bot: SimpleNamespace) -> None:
    response = await bot.client.post("/api/messages", json=activity())
    assert response.status_code == 200
    ((method, url, body),) = bot.sent
    assert (method, url) == ("POST", f"{PLAYGROUND}/v3/conversations/conv-1/activities")
    assert body["text"].startswith("You said: hello") and body["textFormat"] == "plain"


async def test_a_card_click_returns_the_updated_card(bot: SimpleNamespace) -> None:
    click = {"action": {"type": "Action.Execute", "verb": "help", "data": {"language": "ar"}}}
    response = await bot.client.post(
        "/api/messages", json=activity(type="invoke", name="adaptiveCard/action", text=None, value=click)
    )
    reply = response.json()
    assert (reply["statusCode"], reply["type"]) == (200, "application/vnd.microsoft.card.adaptive")
    assert reply["value"]["rtl"] is True
    assert bot.sent == []  # the card comes back in the response, not as a new message


@pytest.mark.parametrize(
    ("request_changes", "status"),
    [
        ({"headers": {"Origin": "https://evil.example"}}, 403),  # a web page posting to localhost
        ({"headers": {"Origin": "null"}}, 403),
        ({"headers": {"Host": "evil.example:3978"}}, 403),  # DNS rebinding
        ({"headers": {"Host": "127.0.0.1:9999"}}, 403),
        ({"content": json.dumps(activity()), "headers": {"Content-Type": "text/plain"}}, 415),  # no CORS preflight
        ({"json": activity(serviceUrl="https://evil.example/connector")}, 403),
        ({"json": activity(serviceUrl="http://127.0.0.1.evil.example/")}, 403),
        ({"json": activity(serviceUrl=None)}, 400),
        ({"json": ["not", "an", "activity"]}, 400),
        ({"content": "{not json", "headers": {"Content-Type": "application/json"}}, 400),
        ({"json": activity(text="x" * MAX_BODY_BYTES)}, 413),
    ],
)
async def test_unsafe_requests_are_refused(bot: SimpleNamespace, request_changes: dict[str, Any], status: int) -> None:
    arguments = {"json": activity(), **request_changes}
    response = await bot.client.post("/api/messages", **arguments)
    assert response.status_code == status
    assert bot.sent == []


@pytest.mark.parametrize(
    ("method", "path"),
    [("GET", "/api/messages"), ("POST", "/api/other"), ("GET", "/docs"), ("GET", "/openapi.json"), ("GET", "/redoc")],
)
async def test_only_the_messaging_endpoint_exists(bot: SimpleNamespace, method: str, path: str) -> None:
    response = await bot.client.request(method, path, json=activity() if method == "POST" else None)
    assert response.status_code == 404


@pytest.mark.parametrize(
    "url", ["https://smba.trafficmanager.net/teams/v3/conversations", "/v3/conversations", "http://10.0.0.5/x"]
)
def test_outbound_calls_may_only_go_to_this_pc(url: str) -> None:
    with pytest.raises(OutboundRefused):
        LoopbackOnly().send(SimpleNamespace(url=url), lambda: pytest.fail("the call was sent"))


def test_outbound_calls_to_this_pc_go_through() -> None:
    assert LoopbackOnly().send(SimpleNamespace(url=f"{PLAYGROUND}/v3/x"), lambda: "sent") == "sent"


def test_the_bot_listens_on_this_pc_only() -> None:
    settings = make_settings()
    server = build_app(settings).server.adapter._server  # the uvicorn server built for the adapter
    assert (server.config.host, server.config.port) == ("127.0.0.1", settings.bot_port)


def test_pilot_mode_doesnt_start_yet() -> None:
    settings = make_settings().model_copy(update={"app_env": "pilot"})
    with pytest.raises(ConfigError, match="Phase 4"):
        build_app(settings)


@pytest.mark.parametrize("name", ["CLIENT_ID", "CLIENT_SECRET", "TENANT_ID", "MANAGED_IDENTITY_CLIENT_ID"])
def test_credentials_in_the_environment_stop_the_bot(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """The SDK would pick these up and send Bot Framework tokens with its replies."""
    monkeypatch.setenv(name, "00000000-0000-0000-0000-000000000000")
    with pytest.raises(ConfigError, match=name):
        build_app(make_settings())


def test_libraries_cant_load_dotenv_into_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """What the Teams SDK does on import, which m365_assistant switches off."""
    (tmp_path / ".env").write_text("M365_TEST_SECRET=from-dotenv\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert os.environ["PYTHON_DOTENV_DISABLED"] == "1"
    assert load_dotenv(find_dotenv(usecwd=True)) is False
    assert "M365_TEST_SECRET" not in os.environ
