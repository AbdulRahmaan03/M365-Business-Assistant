"""The sign-in pages on 127.0.0.1:8000 (02 §9, 05 S2, S3 and E3): what they accept, the headers they send, and a
whole sign-in through them with Microsoft faked."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from m365_assistant.identity import SignIn, TokenStore
from m365_assistant.web import BROWSER_COOKIE, build_web_app
from tests.fakes import FakeAuth, FakeIdentityStore
from tests.unit.test_identity import PLAYGROUND_USER, TENANT, Clock, real_settings

BASE = "http://localhost:8000"


@pytest.fixture
async def web(tmp_path: Path) -> AsyncIterator[SimpleNamespace]:
    clock = Clock()
    settings = real_settings()
    store, auth, tokens = FakeIdentityStore(clock), FakeAuth(TENANT), TokenStore(tmp_path)
    sign_in = SignIn(settings, store, auth, tokens, now=clock)
    app = build_web_app(settings, sign_in, store)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=BASE) as client:
        yield SimpleNamespace(client=client, sign_in=sign_in, store=store, auth=auth, tokens=tokens)


async def test_a_whole_sign_in(web: SimpleNamespace) -> None:
    link = await web.sign_in.link_url(PLAYGROUND_USER)
    login = await web.client.get(link)
    assert login.status_code == 302
    location = login.headers["location"]
    assert location.startswith("https://login.microsoftonline.com/")
    cookie = login.headers["set-cookie"]
    assert cookie.startswith(f"{BROWSER_COOKIE}=") and "HttpOnly" in cookie and "SameSite=lax" in cookie
    assert "Path=/auth" in cookie and "Max-Age=600" in cookie

    state = parse_qs(urlsplit(location).query)["state"][0]
    callback = await web.client.get("/auth/callback", params={"code": "c", "state": state})
    assert callback.status_code == 200
    assert "Signed in as Pilot User" in callback.text
    assert f'{BROWSER_COOKIE}=""' in callback.headers["set-cookie"]  # the browser key is cleared
    assert await web.sign_in.status(PLAYGROUND_USER) is not None


async def test_the_callback_without_the_browser_cookie_links_nothing(web: SimpleNamespace) -> None:
    link = await web.sign_in.link_url(PLAYGROUND_USER)
    login = await web.client.get(link)
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    web.client.cookies.clear()
    callback = await web.client.get("/auth/callback", params={"code": "c", "state": state})
    assert callback.status_code == 403 and "same browser" in callback.text
    assert await web.sign_in.status(PLAYGROUND_USER) is None


async def test_a_bad_link_shows_a_plain_page(web: SimpleNamespace) -> None:
    response = await web.client.get("/auth/login", params={"link": "nope"})
    assert response.status_code == 400 and "type sign in to get a new link" in response.text
    assert "set-cookie" not in response.headers


async def test_the_users_name_is_escaped(web: SimpleNamespace) -> None:
    web.auth.claims["name"] = "<script>alert(1)</script>"
    login = await web.client.get(await web.sign_in.link_url(PLAYGROUND_USER))
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    callback = await web.client.get("/auth/callback", params={"code": "c", "state": state})
    assert "<script>" not in callback.text and "&lt;script&gt;" in callback.text


@pytest.mark.parametrize("path", ["/auth/login", "/auth/callback", "/healthz", "/nowhere"])
async def test_every_response_has_the_security_headers(web: SimpleNamespace, path: str) -> None:
    response = await web.client.get(path)
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert response.headers["x-frame-options"] == "DENY"
    assert "server" not in response.headers


@pytest.mark.parametrize(
    "host", ["evil.example:8000", "localhost:9999", "127.0.0.1.evil.example:8000", "localhost.evil.example:8000"]
)
async def test_other_host_headers_are_refused(web: SimpleNamespace, host: str) -> None:
    """DNS rebinding: a web page that renames itself to 127.0.0.1 still sends its own Host header."""
    response = await web.client.get("/healthz", headers={"Host": host})
    assert response.status_code == 403


@pytest.mark.parametrize("host", ["localhost:8000", "127.0.0.1:8000", "[::1]:8000"])
async def test_this_pc_is_allowed(web: SimpleNamespace, host: str) -> None:
    response = await web.client.get("/healthz", headers={"Host": host})
    assert response.status_code == 200


@pytest.mark.parametrize(
    ("method", "path"),
    [("POST", "/auth/callback"), ("POST", "/auth/login"), ("GET", "/docs"), ("GET", "/openapi.json"), ("GET", "/")],
)
async def test_only_the_sign_in_pages_exist(web: SimpleNamespace, method: str, path: str) -> None:
    response = await web.client.request(method, path)
    assert response.status_code == 404


async def test_health_shows_flags_only(web: SimpleNamespace) -> None:
    assert (await web.client.get("/healthz")).json() == {"status": "ok", "database": True, "sign_in": True}
    web.store.up = False
    assert (await web.client.get("/healthz")).json()["status"] == "degraded"
