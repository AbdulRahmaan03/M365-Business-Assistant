"""Paging, batching and Graph's date-time shape, for any GraphApi (the real client or the mock)."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from .types import GraphApi, GraphError, Json, UserContext

log = logging.getLogger(__name__)

MAX_PAGES = 20
BATCH_SIZE = 20  # Graph's limit per $batch (04 G51)
# Retries for reads (04 §8), used by the client and for throttled requests inside a batch.
MAX_ATTEMPTS = 3
MAX_WAIT_S = 60.0  # the longest Retry-After we honour inside one call
RETRY_STATUSES = frozenset({429, 503, 504})
_FRACTION = re.compile(r"(\.\d{6})\d+")


async def get_all(
    graph: GraphApi,
    user: UserContext,
    path: str,
    *,
    params: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
    max_pages: int = MAX_PAGES,
) -> tuple[list[Json], str | None]:
    """Every item across `@odata.nextLink` pages, and the `@odata.deltaLink` if Graph gave one (delta queries keep
    only the latest). Stops after `max_pages` pages, with no delta link."""
    items: list[Json] = []
    page = await graph.get(user, path, params=params, headers=headers)
    pages = 1
    while True:
        items.extend(page.get("value", []))
        next_link = page.get("@odata.nextLink")
        if not next_link:
            return items, page.get("@odata.deltaLink")
        if pages >= max_pages:
            log.warning("Graph paging stopped after %s pages", max_pages)
            return items, None
        page = await graph.get(user, next_link, headers=headers)
        pages += 1


async def batch_get(
    graph: GraphApi,
    user: UserContext,
    paths: list[str],
    *,
    headers: dict[str, str] | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> list[Json | GraphError]:
    """GET several documented paths through `$batch` (G51), 20 per call. Results come back in the order of
    `paths`: the body, or a GraphError for that one request.

    Graph throttles each request in a batch on its own, and Outlook allows 4 at a time per mailbox, so some may
    come back 429. Those (and 503 or 504) are sent again in a smaller batch after their Retry-After, up to 3
    attempts in all, like any other read."""
    results: list[Json | GraphError | None] = [None] * len(paths)
    for first in range(0, len(paths), BATCH_SIZE):
        pending = list(range(first, min(first + BATCH_SIZE, len(paths))))
        for attempt in range(1, MAX_ATTEMPTS + 1):
            requests: list[dict[str, Any]] = [
                {"id": str(i), "method": "GET", "url": paths[i], **({"headers": headers} if headers else {})}
                for i in pending
            ]
            reply = await graph.read_post(user, "/$batch", {"requests": requests})
            by_id = {str(r.get("id")): r for r in reply.get("responses", []) if isinstance(r, dict)}
            again: list[int] = []
            waits: list[float] = []
            for i in pending:
                outcome = _outcome(by_id.get(str(i)))
                if isinstance(outcome, GraphError) and outcome.status in RETRY_STATUSES and attempt < MAX_ATTEMPTS:
                    again.append(i)
                    waits.append(outcome.retry_after if outcome.retry_after is not None else 2.0 ** (attempt - 1))
                else:
                    results[i] = outcome
            if not again:
                break
            log.info("Graph batch: %s of %s requests throttled, retrying", len(again), len(pending))
            await sleep(min(max(waits), MAX_WAIT_S))
            pending = again
    return [r if r is not None else GraphError(502, "BatchMissing", "No answer.") for r in results]


def _outcome(response: Json | None) -> Json | GraphError:
    if response is None:
        return GraphError(502, "BatchMissing", "Graph didn't answer this part of the batch.")
    try:
        status = int(response.get("status", 500))
    except (TypeError, ValueError):
        status = 500
    body = response.get("body") or {}
    if status < 300:
        return body if isinstance(body, dict) else {}
    detail = body.get("error", {}) if isinstance(body, dict) else {}
    detail = detail if isinstance(detail, dict) else {}
    headers = response.get("headers") or {}
    retry_after = None
    if isinstance(headers, dict):
        raw = next((v for k, v in headers.items() if str(k).lower() == "retry-after"), None)
        try:
            retry_after = max(float(raw), 0.0) if raw is not None else None
        except (TypeError, ValueError):
            retry_after = None
    code = str(detail.get("code") or f"Http{status}")[:100]
    return GraphError(status, code, str(detail.get("message") or "")[:300], retry_after=retry_after)


def segment(graph_id: str) -> str:
    """A Graph ID made safe as one path segment."""
    if not graph_id or graph_id in {".", ".."}:
        raise GraphError(400, "BadRequest", "An ID is missing.")
    return quote(graph_id, safe="=-_")


def graph_datetime(value: Any) -> datetime | None:
    """Graph's {"dateTime": "...", "timeZone": "UTC"} (we always ask for UTC) or an ISO string, as aware UTC."""
    if isinstance(value, dict):
        if str(value.get("timeZone", "UTC")).upper() not in {"UTC", "ETC/UTC"}:
            raise GraphError(502, "UnexpectedTimeZone", "Graph returned a time that isn't in UTC.")
        value = value.get("dateTime")
    if not isinstance(value, str) or not value:
        return None
    text = _FRACTION.sub(r"\1", value.strip())  # Graph sends 7 decimal places; Python reads up to 6
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise GraphError(502, "BadDateTime", "Graph returned a date and time that couldn't be read.") from None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def utc_param(moment: datetime) -> str:
    """An aware datetime as Graph's query-string form, in UTC."""
    if moment.tzinfo is None:
        raise ValueError("Times sent to Graph must be timezone-aware.")
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
