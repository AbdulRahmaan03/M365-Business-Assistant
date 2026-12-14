"""Paging, batching and Graph's date-time shape, for any GraphApi (the real client or the mock)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from .types import GraphApi, GraphError, Json, UserContext

log = logging.getLogger(__name__)

MAX_PAGES = 20
BATCH_SIZE = 20  # Graph's limit per $batch (04 G51)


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
    for _ in range(max_pages):
        items.extend(page.get("value", []))
        next_link = page.get("@odata.nextLink")
        if not next_link:
            return items, page.get("@odata.deltaLink")
        page = await graph.get(user, next_link, headers=headers)
    log.warning("Graph paging stopped after %s pages", max_pages)
    return items, None


async def batch_get(
    graph: GraphApi, user: UserContext, paths: list[str], *, headers: dict[str, str] | None = None
) -> list[Json | GraphError]:
    """GET several documented paths through `$batch` (G51), 20 per call. Results come back in the order of
    `paths`: the body, or a GraphError for that one request."""
    results: list[Json | GraphError] = []
    for first in range(0, len(paths), BATCH_SIZE):
        chunk = paths[first : first + BATCH_SIZE]
        requests: list[dict[str, Any]] = [
            {"id": str(i), "method": "GET", "url": path, **({"headers": headers} if headers else {})}
            for i, path in enumerate(chunk)
        ]
        reply = await graph.read_post(user, "/$batch", {"requests": requests})
        by_id = {str(r.get("id")): r for r in reply.get("responses", []) if isinstance(r, dict)}
        for i in range(len(chunk)):
            response = by_id.get(str(i))
            if response is None:
                results.append(GraphError(502, "BatchMissing", "Graph didn't answer this part of the batch."))
                continue
            status, body = int(response.get("status", 500)), response.get("body") or {}
            if status >= 300:
                detail = body.get("error", {}) if isinstance(body, dict) else {}
                results.append(
                    GraphError(status, str(detail.get("code", f"Http{status}")), str(detail.get("message", ""))[:300])
                )
            else:
                results.append(body if isinstance(body, dict) else {})
    return results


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
    text = value.rstrip("Z")
    if "." in text:  # Graph sends 7 decimal places; Python reads up to 6
        whole, fraction = text.split(".", 1)
        text = f"{whole}.{fraction[:6]}"
    parsed = datetime.fromisoformat(text)
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def utc_param(moment: datetime) -> str:
    """An aware datetime as Graph's query-string form, in UTC."""
    if moment.tzinfo is None:
        raise ValueError("Times sent to Graph must be timezone-aware.")
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
