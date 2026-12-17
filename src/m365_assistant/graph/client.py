"""The real Microsoft Graph client (04 §8, 02 TB4): delegated calls with the signed-in user's token.

- **Only documented endpoints.** Every path must match a route in `routes.py` (one per 04 §6 row), with the right
  kind: `get` and `read_post` only read, `write` only writes, `download` only fetches file content. Next links
  must point back at Graph v1.0, and every request inside a `$batch` must be a documented GET.
- **Concurrency.** At most 4 calls at a time per user (Outlook's per-mailbox limit), and at most 1 call per
  second to any one chat.
- **Reads** retry on 429, 503 and 504 and on network errors: they wait for `Retry-After` (capped), or back off
  exponentially with jitter, for at most 3 attempts.
- **Writes are never retried,** need the approved action's UUID, and run once per action ID.
- **Downloads** follow Graph's redirect to the file without the `Authorization` header, only to an https
  SharePoint host, and stop at a size cap.
- **A 401** from Graph means the token no longer works: it raises `SignInRequired`, like a missing token.
- **Logs** name the 04 row, the status and the time taken, never the URL, its query or a body.
"""

from __future__ import annotations

import asyncio
import email.utils
import logging
import random
import re
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx

from .paging import MAX_ATTEMPTS, MAX_PAGES, MAX_WAIT_S, RETRY_STATUSES, get_all
from .routes import Route, match_route
from .types import GraphError, Json, UserContext

log = logging.getLogger(__name__)

GRAPH_ROOT = "https://graph.microsoft.com/v1.0"
GRAPH_HOST = "graph.microsoft.com"
MAX_CONCURRENT_PER_USER = 4  # Outlook: 4 concurrent requests per mailbox (04 §8)
CHAT_INTERVAL_S = 1.0  # Teams: 1 request per second per chat
MAX_DOWNLOAD_BYTES = 25 * 1024 * 1024
# Where Graph's file-content redirect may point. Checked on the real tenant on 15 December 2026 (04 §11): G33
# redirects to SharePoint. G34's PDF conversion redirects to *.svc.ms instead, which Phase 2 adds for G34 only.
DOWNLOAD_HOST_SUFFIXES = (".sharepoint.com",)
WRITE_METHODS = frozenset({"POST", "PATCH"})  # no DELETE in the pilot
_KEY_SEGMENT = re.compile(r"\('([A-Za-z0-9_-]{1,64})'\)")

type TokenSource = Callable[[UUID], Awaitable[str | None]]


class SignInRequired(GraphError):
    """The user has no valid token on this PC: show the sign-in card."""

    def __init__(self) -> None:
        super().__init__(401, "SignInRequired", "Sign in again to use Microsoft 365.")


class GraphClient:
    def __init__(
        self,
        tokens: TokenSource,
        *,
        http: httpx.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        jitter: Callable[[], float] = random.random,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._tokens = tokens
        self._http = http or httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0), follow_redirects=False)
        self._sleep, self._jitter, self._clock = sleep, jitter, clock
        self._slots: defaultdict[UUID, asyncio.Semaphore] = defaultdict(
            lambda: asyncio.Semaphore(MAX_CONCURRENT_PER_USER)
        )
        self._chat_locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._chat_last: dict[str, float] = {}
        self._actions: set[UUID] = set()

    async def aclose(self) -> None:
        await self._http.aclose()

    # -- the GraphApi seam ----------------------------------------------------------------------------------------

    async def get(
        self,
        user: UserContext,
        path: str,
        *,
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Json:
        route, chat = self._check("GET", path, "read")
        return await self._send(user, route, chat, "GET", path, params=params, headers=headers, retry=True)

    async def read_post(self, user: UserContext, path: str, body: Json) -> Json:
        route, chat = self._check("POST", path, "read_post")
        if route.template == "/$batch":
            _check_batch(body)
        return await self._send(user, route, chat, "POST", path, body=body, retry=True)

    async def download(self, user: UserContext, path: str, *, params: dict[str, str] | None = None) -> bytes:
        route, _ = self._check("GET", path, "download")
        location = await self._send(user, route, None, "GET", path, params=params, retry=True, redirect=True)
        return await self._fetch_file(route, location)

    async def write(self, user: UserContext, method: str, path: str, body: Json | None, *, action_id: UUID) -> Json:
        if not isinstance(action_id, UUID):
            raise GraphError(400, "ActionIdRequired", "Every write needs the approved action's ID.")
        verb = method.upper()
        if verb not in WRITE_METHODS:
            raise GraphError(405, "MethodNotAllowed", "Writes are POST or PATCH. Deleting isn't in the pilot.")
        route, chat = self._check(verb, path, "write")
        if action_id in self._actions:
            raise GraphError(409, "ActionReused", "This action already ran. Each approved action runs once.")
        self._actions.add(action_id)  # spent even if the write fails: the user decides whether to try again
        return await self._send(user, route, chat, verb, path, body=body, retry=False)

    async def get_all(
        self,
        user: UserContext,
        path: str,
        *,
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        max_pages: int = MAX_PAGES,
    ) -> tuple[list[Json], str | None]:
        """Every item across next links, and the delta link if any (see paging.get_all)."""
        return await get_all(self, user, path, params=params, headers=headers, max_pages=max_pages)

    # -- checks ---------------------------------------------------------------------------------------------------

    def _check(self, method: str, path: str, kind: str) -> tuple[Route, str | None]:
        found = match_route(method, _route_path(path))
        if found is None:
            raise GraphError(400, "Undocumented", "This Graph endpoint has no row in 04, so it isn't called.")
        route, ids = found
        if route.kind != kind:
            raise GraphError(400, "WrongKind", f"This endpoint is a {route.kind} endpoint, not {kind}.")
        return route, ids.get("chat")

    # -- sending --------------------------------------------------------------------------------------------------

    async def _send(
        self,
        user: UserContext,
        route: Route,
        chat: str | None,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        body: Json | None = None,
        retry: bool,
        redirect: bool = False,
    ) -> Any:
        url = path if path.startswith("https://") else GRAPH_ROOT + path
        attempts = MAX_ATTEMPTS if retry else 1
        rows = "/".join(route.rows)
        for attempt in range(1, attempts + 1):
            token = await self._tokens(user.user_id)
            if not token:
                raise SignInRequired()
            request_headers = {
                **(headers or {}),
                "Authorization": f"Bearer {token}",
                "client-request-id": str(uuid4()),
            }
            started = self._clock()
            try:
                async with self._slots[user.user_id]:
                    if chat is not None:
                        await self._pace(chat)
                    response = await self._http.request(method, url, params=params, json=body, headers=request_headers)
            except httpx.TransportError as error:
                log.warning("Graph %s %s failed: %s (attempt %s)", method, rows, type(error).__name__, attempt)
                if attempt == attempts:
                    raise GraphError(503, "NetworkError", "Microsoft 365 couldn't be reached.") from None
                await self._sleep(self._backoff(attempt, None))
                continue
            elapsed = round((self._clock() - started) * 1000)
            log.info("Graph %s %s -> %s in %s ms", method, rows, response.status_code, elapsed)
            if redirect and response.status_code in {302, 303, 307}:
                return response.headers.get("location", "")
            if response.status_code < 300:
                return _json(response)
            if response.status_code == 401:
                raise SignInRequired()
            error = _error(response)
            if response.status_code in RETRY_STATUSES and attempt < attempts:
                await self._sleep(self._backoff(attempt, error.retry_after))
                continue
            raise error
        raise AssertionError("unreachable")  # pragma: no cover

    async def _pace(self, chat: str) -> None:
        async with self._chat_locks[chat]:
            last = self._chat_last.get(chat)
            if last is not None and (wait := CHAT_INTERVAL_S - (self._clock() - last)) > 0:
                await self._sleep(wait)
            self._chat_last[chat] = self._clock()

    def _backoff(self, attempt: int, retry_after: float | None) -> float:
        if retry_after is not None:
            return min(retry_after, MAX_WAIT_S)
        return min(2 ** (attempt - 1) + self._jitter(), MAX_WAIT_S)

    async def _fetch_file(self, route: Route, location: str) -> bytes:
        try:
            parts = urlsplit(location)
            host = parts.hostname or ""
        except ValueError:
            host, parts = "", None
        if parts is None or parts.scheme != "https" or not host.endswith(DOWNLOAD_HOST_SUFFIXES):
            raise GraphError(
                502,
                "UnexpectedRedirect",
                f"The file's download link didn't point at SharePoint (host {host or 'none'}).",
            )
        # A pre-authenticated link: no Authorization header goes with it.
        async with self._http.stream("GET", location) as response:
            log.info("Graph download %s -> %s", "/".join(route.rows), response.status_code)
            if response.status_code >= 300:
                raise GraphError(response.status_code, "DownloadFailed", "The file couldn't be downloaded.")
            chunks: list[bytes] = []
            size = 0
            async for chunk in response.aiter_bytes():
                size += len(chunk)
                if size > MAX_DOWNLOAD_BYTES:
                    raise GraphError(413, "FileTooLarge", "The file is larger than the assistant reads.")
                chunks.append(chunk)
        return b"".join(chunks)


def _route_path(path: str) -> str:
    """The Graph path to match: relative paths as they are, next links only back to Graph v1.0. Graph writes some
    links with OData key segments, such as the inbox delta link's `mailFolders('inbox')` (a real-tenant check,
    04 §11), so those match as `mailFolders/inbox`. The link itself is sent as Graph gave it."""
    if path.startswith("https://"):
        parts = urlsplit(path)
        if parts.hostname != GRAPH_HOST or not parts.path.startswith("/v1.0/"):
            raise GraphError(400, "Undocumented", "A next link must point back at Microsoft Graph v1.0.")
        return _KEY_SEGMENT.sub(r"/\1", parts.path.removeprefix("/v1.0"))
    if not path.startswith("/"):
        raise GraphError(400, "Undocumented", "Graph paths start with /.")
    route_path = path.split("?", 1)[0]
    if "\\" in route_path or "#" in route_path or {".", ".."} & set(route_path.split("/")):
        raise GraphError(400, "BadPath", "Graph paths can't contain dot segments, backslashes or fragments.")
    return route_path


def _check_batch(body: Json) -> None:
    requests = body.get("requests")
    if not isinstance(requests, list) or not 1 <= len(requests) <= 20:
        raise GraphError(400, "BadRequest", "A batch holds 1 to 20 requests.")
    for request in requests:
        if not isinstance(request, dict) or str(request.get("method", "")).upper() != "GET":
            raise GraphError(400, "BadRequest", "$batch carries GET requests only (04 G51).")
        found = match_route("GET", _route_path(str(request.get("url", ""))))
        if found is None or found[0].kind != "read":
            raise GraphError(400, "Undocumented", "Every request in a batch must be a documented read.")


def _json(response: httpx.Response) -> Json:
    if not response.content:
        return {}
    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise GraphError(502, "BadResponse", "Microsoft 365 sent a reply that isn't Graph JSON.")
    return body


def _error(response: httpx.Response) -> GraphError:
    try:
        detail = response.json().get("error", {})
    except ValueError:
        detail = {}
    code = str(detail.get("code") or f"Http{response.status_code}")[:100]
    message = str(detail.get("message") or response.reason_phrase)[:300]
    return GraphError(response.status_code, code, message, retry_after=_retry_after(response))


def _retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("retry-after")
    if value is None:
        return None
    try:
        return max(float(value), 0.0)
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return max(when.timestamp() - time.time(), 0.0)
