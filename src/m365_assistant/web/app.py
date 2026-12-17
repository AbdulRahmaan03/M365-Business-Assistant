"""The sign-in web app (02 §9, 04 §3). It listens on 127.0.0.1 only and is never tunnelled (05 E3).

Every page is a short fixed message. Nothing from Microsoft 365 is shown except the signed-in user's name, which
is escaped. Responses are never cached and send no referrer, so the link code and auth code in the URLs don't
leak to another site.
"""

from __future__ import annotations

import html
from collections.abc import Mapping
from typing import Any

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from m365_assistant.config import Settings
from m365_assistant.identity import IdentityStore, SignIn, SignInRefused
from m365_assistant.identity.service import LINK_CODE_TTL, LOGIN_PATH
from m365_assistant.web import health

BROWSER_COOKIE = "m365a_signin"
CALLBACK_PATH = "/auth/callback"
PATHS = frozenset({LOGIN_PATH, CALLBACK_PATH, "/healthz"})
SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}

type Scope = dict[str, Any]


class LocalPages:
    """ASGI middleware: only GETs to the known paths, with a Host header that names this PC (stops DNS
    rebinding), and the security headers on every response."""

    def __init__(self, app: Any, *, port: int) -> None:
        self.app = app
        self.hosts = {f"{host}:{port}" for host in ("localhost", "127.0.0.1", "[::1]")}

    async def __call__(self, scope: Scope, receive: Any, send: Any) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":
            await send({"type": "websocket.close", "code": 1008})
            return
        headers = {name.decode("latin-1").lower(): value.decode("latin-1") for name, value in scope["headers"]}
        if headers.get("host", "").lower() not in self.hosts:
            response: Response = _page(403, "Not allowed", "Open this page on this PC, at localhost.")
        elif scope["method"] != "GET" or scope["path"] not in PATHS:
            response = _page(404, "Not found", "There's nothing here.")
        else:

            async def secure(message: dict[str, Any]) -> None:
                if message["type"] == "http.response.start":
                    message["headers"] = [
                        *message.get("headers", []),
                        *[(k.lower().encode(), v.encode()) for k, v in SECURITY_HEADERS.items()],
                    ]
                await send(message)

            await self.app(scope, receive, secure)
            return
        response.headers.update(SECURITY_HEADERS)
        await response(scope, receive, send)


def build_web_app(
    settings: Settings, sign_in: SignIn, store: IdentityStore, *, checks: Mapping[str, health.Check] | None = None
) -> FastAPI:
    """The sign-in pages and `/healthz`. `checks` adds flags to the health page: Ollama, the jobs, the token cache."""
    api = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    api.add_middleware(LocalPages, port=settings.web_port)

    @api.get(LOGIN_PATH)
    async def login(link: str = "") -> Response:
        try:
            auth_uri, browser_key = await sign_in.begin(link)
        except SignInRefused as refusal:
            return _page(400, "Sign-in link not valid", refusal.message)
        response = RedirectResponse(auth_uri, status_code=302)
        response.set_cookie(
            BROWSER_COOKIE,
            browser_key,
            max_age=int(LINK_CODE_TTL.total_seconds()),
            path="/auth",
            httponly=True,
            samesite="lax",  # sent on the top-level redirect back from Microsoft, not on cross-site requests
        )
        return response

    @api.get(CALLBACK_PATH)
    async def callback(request: Request) -> Response:
        try:
            user = await sign_in.complete(dict(request.query_params), request.cookies.get(BROWSER_COOKIE))
        except SignInRefused as refusal:
            response = _page(403, "Not signed in", refusal.message)
        else:
            response = _page(
                200,
                "You're signed in",
                f"Signed in as {user.display_name}. Go back to the chat and select I've signed in. "
                "You can close this tab.",
            )
        response.delete_cookie(BROWSER_COOKIE, path="/auth")
        return response

    @api.get("/healthz")
    async def healthz() -> JSONResponse:
        found = {"database": await store.ping(), "sign_in": True, **await health.flags(checks or {})}
        return JSONResponse({"status": "ok" if all(found.values()) else "degraded", **found})

    return api


def web_server(settings: Settings, app: FastAPI) -> uvicorn.Server:
    config = uvicorn.Config(
        app, host=settings.bind_host, port=settings.web_port, access_log=False, log_config=None, server_header=False
    )
    return uvicorn.Server(config)


def _page(status: int, title: str, message: str) -> HTMLResponse:
    body = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>M365 Business Assistant</title>'
        '<style>body{font-family:"Segoe UI",sans-serif;max-width:36rem;margin:4rem auto;padding:0 1rem;'
        "line-height:1.5}</style></head><body>"
        f"<h1>{html.escape(title)}</h1><p>{html.escape(message)}</p></body></html>"
    )
    return HTMLResponse(body, status_code=status)
