"""Local-mode guards for the bot endpoint (05 S1, 02 TB1).

In local mode the Teams SDK accepts requests without a Bot Framework token, because the Agents Playground can't
send one. Binding to 127.0.0.1 keeps other machines out, but not web pages open in this PC's browser: they can
post to localhost too, and from Phase 1 the bot's replies carry the user's Microsoft 365 data. So in local mode:

- **inbound**, `LocalOnly`: only JSON POSTs to the messaging endpoint, with a loopback Host header (stops DNS
  rebinding), no Origin header (browsers always send one with a POST; the Playground's server doesn't), a size
  limit, and a loopback serviceUrl, which is where the SDK sends the reply;
- **outbound**, `LoopbackOnly`: the SDK's HTTP client may only call this PC, so a reply can't leave it even if a
  request got past the inbound checks.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any
from urllib.parse import urlsplit

from m365_assistant.config import LOOPBACK_HOSTS

log = logging.getLogger(__name__)

MAX_BODY_BYTES = 256 * 1024  # an activity is a few KB; Teams caps messages at about 28 KB

type Scope = MutableMapping[str, Any]
type Message = MutableMapping[str, Any]
type Receive = Callable[[], Awaitable[Message]]
type Send = Callable[[Message], Awaitable[None]]
type ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


class OutboundRefused(RuntimeError):
    """The bot tried to call an address other than this PC in local mode."""


def is_loopback_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
        return parts.scheme in {"http", "https"} and parts.hostname in LOOPBACK_HOSTS
    except ValueError:
        return False


class LocalOnly:
    """ASGI middleware in front of the bot app. Everything except a well-formed local activity is refused."""

    def __init__(self, app: ASGIApp, *, port: int, path: str, max_bytes: int = MAX_BODY_BYTES) -> None:
        self.app, self.path, self.max_bytes = app, path, max_bytes
        self.hosts = {f"{host}:{port}" for host in ("127.0.0.1", "localhost", "[::1]")}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http" or scope["method"] != "POST" or scope["path"] != self.path:
            await _refuse(scope, send, 404, "Not found.")
            return
        headers = {name.decode("latin-1").lower(): value.decode("latin-1") for name, value in scope["headers"]}
        if headers.get("host", "").lower() not in self.hosts:
            await _refuse(scope, send, 403, "The Host header must name this PC.")
            return
        if "origin" in headers:
            await _refuse(scope, send, 403, "Requests from web pages are refused.")
            return
        if headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            await _refuse(scope, send, 415, "Send JSON.")
            return
        body = await _read_body(receive, self.max_bytes)
        if body is None:
            await _refuse(scope, send, 413, "The request is too large.")
            return
        try:
            activity = json.loads(body)
        except ValueError:
            await _refuse(scope, send, 400, "The body isn't valid JSON.")
            return
        if not isinstance(activity, dict) or not isinstance(activity.get("serviceUrl"), str):
            await _refuse(scope, send, 400, "An activity needs a serviceUrl.")
            return
        if not is_loopback_url(activity["serviceUrl"]):
            await _refuse(scope, send, 403, "In local mode replies may only go to this PC.")
            return

        replayed = False

        async def replay() -> Message:
            nonlocal replayed
            if replayed:
                return await receive()
            replayed = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, replay, send)


class LoopbackOnly:
    """Teams SDK HTTP middleware: in local mode the bot may only call this PC."""

    def send(self, context: Any, next: Callable[[], Any]) -> Any:
        if not is_loopback_url(context.url):
            host = urlsplit(context.url).hostname if "://" in context.url else "a relative URL"
            log.warning("Refused an outbound call to %s in local mode.", host)
            raise OutboundRefused(f"In local mode the bot may only call this PC, not {host}.")
        return next()


async def _read_body(receive: Receive, limit: int) -> bytes | None:
    """The whole request body, or None when it's over `limit` bytes or the client went away."""
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        if message["type"] != "http.request":
            return None
        chunk = message.get("body", b"")
        size += len(chunk)
        if size > limit:
            return None
        chunks.append(chunk)
        if not message.get("more_body", False):
            return b"".join(chunks)


async def _refuse(scope: Scope, send: Send, status: int, reason: str) -> None:
    if scope["type"] != "http":  # a WebSocket: close it before it opens
        await send({"type": "websocket.close", "code": 1008})
        return
    # A 404 is usually a health check or a stray browser request; the other refusals are worth a warning.
    level = logging.INFO if status == 404 else logging.WARNING
    log.log(level, "Bot endpoint refused %s %s: %s", scope.get("method"), scope.get("path"), reason)
    body = json.dumps({"error": reason}).encode()
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})
