"""The /healthz flags (02 §9) and the startup audit row (05 §13): up or down only, and no content."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from m365_assistant.__main__ import audit_start
from m365_assistant.config import DataClass
from m365_assistant.identity import SignIn, TokenStore
from m365_assistant.jobs import Jobs
from m365_assistant.web import build_web_app, health
from tests.fakes import FakeAuth, FakeIdentityStore
from tests.unit.test_identity import TENANT, Clock, real_settings


async def up() -> bool:
    return True


async def down() -> bool:
    return False


async def broken() -> bool:
    raise RuntimeError("connection refused to SECRET-HOST")


async def stuck() -> bool:
    await asyncio.sleep(60)
    return True


async def test_a_failing_or_slow_check_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(health, "TIMEOUT_S", 0.05)
    found = await health.flags({"a": up, "b": down, "c": broken, "d": stuck})
    assert found == {"a": True, "b": False, "c": False, "d": False}


@pytest.mark.parametrize(("status", "expected"), [(200, True), (500, False)])
async def test_ollama_is_up_when_it_answers(status: int, expected: bool) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "http://127.0.0.1:11434/api/version"
        return httpx.Response(status, json={"version": "0.40.21"})

    check = health.ollama("http://127.0.0.1:11434/", transport=httpx.MockTransport(answer))
    assert await check() is expected


async def test_ollama_that_isnt_running_is_down() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    check = health.ollama("http://127.0.0.1:11434", transport=httpx.MockTransport(refuse))
    assert await health.flags({"ollama": check}) == {"ollama": False}


async def test_the_token_cache_needs_a_signed_in_user(tmp_path: Path) -> None:
    tokens = TokenStore(tmp_path)
    user = SimpleNamespace(user_id=uuid4())

    async def users() -> list[SimpleNamespace]:
        return [user]

    check = health.token_cache(tokens, SimpleNamespace(users=users))  # type: ignore[arg-type]
    assert await check() is False
    tokens.path(user.user_id).write_bytes(b"encrypted")  # what a sign-in leaves on this PC
    assert await check() is True


async def test_the_jobs_are_up_while_they_tick(monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_users() -> list[object]:
        return []

    jobs = Jobs(
        store=SimpleNamespace(users=no_users),  # type: ignore[arg-type]
        session_for=lambda user: None,  # type: ignore[arg-type,return-value]
        router=None,  # type: ignore[arg-type]
        data=DataClass.SYNTHETIC,
    )
    assert await jobs.healthy() is False  # not started
    await jobs.tick()
    assert await jobs.healthy() is True
    started = time.monotonic()
    monkeypatch.setattr("m365_assistant.jobs.runner.clock_time.monotonic", lambda: started + 3600)
    assert await jobs.healthy() is False  # stopped ticking an hour ago


async def test_health_page_with_every_flag(tmp_path: Path) -> None:
    clock = Clock()
    store = FakeIdentityStore(clock)
    settings = real_settings()
    sign_in = SignIn(settings, store, FakeAuth(TENANT), TokenStore(tmp_path), now=clock)
    app = build_web_app(settings, sign_in, store, checks={"ollama": up, "scheduler": up, "token_cache": broken})
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as client:
        reply = (await client.get("/healthz")).json()
    assert reply == {
        "status": "degraded",
        "database": True,
        "sign_in": True,
        "ollama": True,
        "scheduler": True,
        "token_cache": False,
    }
    assert "SECRET-HOST" not in str(reply)


async def test_the_start_is_audited_without_content() -> None:
    store = FakeIdentityStore(Clock())
    await audit_start(store, real_settings())
    assert store.audits == [
        {"event": "startup", "user_id": None, "outcome": "ok", "detail": {"data_mode": "real", "app_env": "local"}}
    ]
