"""The real Graph client (04 §8) against a fake Graph in memory: nothing goes to Microsoft."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest

from m365_assistant.graph import GraphClient, GraphError, SignInRequired, UserContext
from m365_assistant.graph.client import GRAPH_ROOT, MAX_DOWNLOAD_BYTES, MAX_WAIT_S

USER = UserContext(UUID("00000000-0000-4000-8000-000000000001"), "oid-1", "tenant-1")
TOKEN = "eyJ0eXAi.TOKEN-MARKER.sig"  # never logged

type Handler = Callable[[httpx.Request], httpx.Response]


class FakeGraph:
    """Answers requests from a script: a list of responses (or exceptions), or one handler for every request."""

    def __init__(self, *responses: httpx.Response | Exception, handler: Handler | None = None) -> None:
        self.script = list(responses)
        self.handler = handler
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.handler is not None:
            return self.handler(request)
        reply = self.script.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


class Sleeps:
    def __init__(self) -> None:
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


def ok(body: Any = None, **kwargs: Any) -> httpx.Response:
    return httpx.Response(200, json={"value": []} if body is None else body, **kwargs)


def graph_error(status: int, code: str = "TooManyRequests", headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": "Try later."}}, headers=headers)


def make(fake: FakeGraph, token: str | None = TOKEN, **kwargs: Any) -> tuple[GraphClient, Sleeps]:
    async def tokens(user_id: UUID) -> str | None:
        assert user_id == USER.user_id
        return token

    sleeps = Sleeps()
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake), follow_redirects=False)
    return GraphClient(tokens, http=http, sleep=sleeps, jitter=lambda: 0.5, **kwargs), sleeps


# -- requests and documented endpoints ------------------------------------------------------------------------


async def test_a_read_goes_to_graph_v1_with_the_users_token() -> None:
    fake = FakeGraph(ok({"displayName": "Pilot"}))
    client, _ = make(fake)
    result = await client.get(USER, "/me", params={"$select": "displayName"}, headers={"Prefer": "x"})
    assert result == {"displayName": "Pilot"}
    (request,) = fake.requests
    assert str(request.url) == f"{GRAPH_ROOT}/me?%24select=displayName"
    assert request.headers["authorization"] == f"Bearer {TOKEN}"
    assert request.headers["prefer"] == "x"
    assert UUID(request.headers["client-request-id"])


@pytest.mark.parametrize(
    "path",
    [
        "/me/messages/1/move",  # not in 04
        "/users/someone/messages",  # another user's mailbox
        "/me/drive/root/children",
        "/sites/root",
        "me",  # not a Graph path
        "/me/messages/../../users",  # dot segments
        "/me/messages/a\\b",
        "https://evil.example/v1.0/me",
        "https://graph.microsoft.com/beta/me",
    ],
)
async def test_undocumented_endpoints_are_refused_before_any_call(path: str) -> None:
    fake = FakeGraph()
    client, _ = make(fake)
    with pytest.raises(GraphError) as caught:
        await client.get(USER, path)
    assert caught.value.code in {"Undocumented", "BadPath"}
    assert fake.requests == []


async def test_each_endpoint_is_used_only_its_way() -> None:
    fake = FakeGraph()
    client, _ = make(fake)
    with pytest.raises(GraphError, match="write endpoint"):
        await client.read_post(USER, "/me/messages/m1/send", {})
    with pytest.raises(GraphError, match="read endpoint"):
        await client.download(USER, "/me/messages/m1")
    with pytest.raises(GraphError, match="read_post endpoint"):
        await client.write(USER, "POST", "/search/query", {}, action_id=uuid4())
    assert fake.requests == []


async def test_no_token_means_sign_in_again() -> None:
    fake = FakeGraph()
    client, _ = make(fake, token=None)
    with pytest.raises(SignInRequired) as caught:
        await client.get(USER, "/me")
    assert caught.value.status == 401 and fake.requests == []


async def test_graph_errors_carry_status_and_code() -> None:
    fake = FakeGraph(graph_error(404, "ErrorItemNotFound"))
    client, _ = make(fake)
    with pytest.raises(GraphError) as caught:
        await client.get(USER, "/me/messages/m1")
    assert (caught.value.status, caught.value.code) == (404, "ErrorItemNotFound")
    assert len(fake.requests) == 1


async def test_a_rejected_token_means_sign_in_again() -> None:
    fake = FakeGraph(graph_error(401, "InvalidAuthenticationToken"))
    client, sleeps = make(fake)
    with pytest.raises(SignInRequired):
        await client.get(USER, "/me")
    assert len(fake.requests) == 1 and sleeps.calls == []


@pytest.mark.parametrize("reply", [httpx.Response(200, text="<html>proxy</html>"), httpx.Response(200, json=[1])])
async def test_a_reply_that_isnt_graph_json_is_an_error(reply: httpx.Response) -> None:
    client, _ = make(FakeGraph(reply))
    with pytest.raises(GraphError) as caught:
        await client.get(USER, "/me")
    assert caught.value.code == "BadResponse"


# -- retries ------------------------------------------------------------------------------------------------


async def test_reads_wait_for_retry_after_then_succeed() -> None:
    fake = FakeGraph(graph_error(429, headers={"Retry-After": "7"}), ok({"id": "me"}))
    client, sleeps = make(fake)
    assert await client.get(USER, "/me") == {"id": "me"}
    assert sleeps.calls == [7.0] and len(fake.requests) == 2


async def test_reads_back_off_without_retry_after_and_give_up_after_three() -> None:
    fake = FakeGraph(graph_error(503, "ServiceUnavailable"), graph_error(504, "GatewayTimeout"), graph_error(503))
    client, sleeps = make(fake)
    with pytest.raises(GraphError) as caught:
        await client.get(USER, "/me")
    assert caught.value.status == 503
    assert sleeps.calls == [1.5, 2.5]  # 1 s then 2 s, plus jitter
    assert len(fake.requests) == 3


async def test_long_retry_after_is_capped() -> None:
    fake = FakeGraph(graph_error(429, headers={"Retry-After": "3600"}), ok())
    client, sleeps = make(fake)
    await client.get(USER, "/me")
    assert sleeps.calls == [MAX_WAIT_S]


async def test_network_errors_are_retried_for_reads() -> None:
    fake = FakeGraph(httpx.ConnectError("down"), httpx.ReadTimeout("slow"), httpx.ConnectError("down"))
    client, _ = make(fake)
    with pytest.raises(GraphError) as caught:
        await client.get(USER, "/me")
    assert caught.value.code == "NetworkError" and len(fake.requests) == 3


@pytest.mark.parametrize("status", [400, 401, 403, 404])
async def test_other_errors_are_not_retried(status: int) -> None:
    fake = FakeGraph(graph_error(status, "Nope"))
    client, sleeps = make(fake)
    with pytest.raises(GraphError):
        await client.get(USER, "/me")
    assert len(fake.requests) == 1 and sleeps.calls == []


async def test_search_counts_as_a_read() -> None:
    fake = FakeGraph(graph_error(429, headers={"Retry-After": "1"}), ok({"value": [1]}))
    client, _ = make(fake)
    assert await client.read_post(USER, "/search/query", {"requests": []}) == {"value": [1]}
    assert json.loads(fake.requests[0].content) == {"requests": []}


# -- writes -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("failure", [graph_error(429, headers={"Retry-After": "1"}), graph_error(503)])
async def test_writes_are_never_retried(failure: httpx.Response) -> None:
    fake = FakeGraph(failure, ok())
    client, sleeps = make(fake)
    with pytest.raises(GraphError):
        await client.write(USER, "POST", "/me/messages/m1/send", None, action_id=uuid4())
    assert len(fake.requests) == 1 and sleeps.calls == []


async def test_a_write_network_error_is_not_retried() -> None:
    fake = FakeGraph(httpx.ConnectError("down"), ok())
    client, _ = make(fake)
    with pytest.raises(GraphError, match="couldn't be reached"):
        await client.write(USER, "POST", "/me/events", {"subject": "x"}, action_id=uuid4())
    assert len(fake.requests) == 1


async def test_each_action_runs_once() -> None:
    fake = FakeGraph(httpx.Response(202), ok())
    client, _ = make(fake)
    action = uuid4()
    assert await client.write(USER, "post", "/me/messages/m1/send", None, action_id=action) == {}
    with pytest.raises(GraphError) as caught:
        await client.write(USER, "POST", "/me/messages/m1/send", None, action_id=action)
    assert caught.value.code == "ActionReused" and len(fake.requests) == 1


@pytest.mark.parametrize(
    ("method", "action_id"), [("DELETE", uuid4()), ("PUT", uuid4()), ("POST", "not-a-uuid"), ("POST", None)]
)
async def test_writes_need_post_or_patch_and_an_action_id(method: str, action_id: Any) -> None:
    fake = FakeGraph()
    client, _ = make(fake)
    with pytest.raises(GraphError):
        await client.write(USER, method, "/me/messages/m1", {}, action_id=action_id)
    assert fake.requests == []


# -- paging and batching ------------------------------------------------------------------------------------


async def test_get_all_follows_next_links_and_returns_the_delta_link() -> None:
    next_link = f"{GRAPH_ROOT}/me/mailFolders/inbox/messages/delta?$skiptoken=abc"
    delta_link = f"{GRAPH_ROOT}/me/mailFolders/inbox/messages/delta?$deltatoken=xyz"
    fake = FakeGraph(
        ok({"value": [{"id": 1}], "@odata.nextLink": next_link}),
        ok({"value": [{"id": 2}], "@odata.deltaLink": delta_link}),
    )
    client, _ = make(fake)
    items, delta = await client.get_all(USER, "/me/mailFolders/inbox/messages/delta")
    assert items == [{"id": 1}, {"id": 2}] and delta == delta_link
    assert str(fake.requests[1].url) == next_link  # sent exactly as Graph gave it


async def test_a_next_link_elsewhere_is_refused() -> None:
    fake = FakeGraph(ok({"value": [], "@odata.nextLink": "https://evil.example/v1.0/me/messages"}))
    client, _ = make(fake)
    with pytest.raises(GraphError, match=r"Graph v1\.0"):
        await client.get_all(USER, "/me/messages")
    assert len(fake.requests) == 1


async def test_paging_stops_at_the_page_limit() -> None:
    page = ok({"value": [{"id": 1}], "@odata.nextLink": f"{GRAPH_ROOT}/me/messages?$skip=1"})
    fake = FakeGraph(handler=lambda _: page)
    client, _ = make(fake)
    items, delta = await client.get_all(USER, "/me/messages", max_pages=3)
    assert len(items) == 3 and delta is None and len(fake.requests) == 3  # no page fetched and thrown away


async def test_a_batch_of_documented_reads_is_sent() -> None:
    fake = FakeGraph(ok({"responses": []}))
    client, _ = make(fake)
    body = {
        "requests": [{"id": "1", "method": "GET", "url": "/me"}, {"id": "2", "method": "GET", "url": "/me/events/e1"}]
    }
    assert await client.read_post(USER, "/$batch", body) == {"responses": []}
    assert str(fake.requests[0].url) == f"{GRAPH_ROOT}/$batch"


@pytest.mark.parametrize(
    "requests",
    [
        [],
        [{"id": str(i), "method": "GET", "url": "/me"} for i in range(21)],
        [{"id": "1", "method": "POST", "url": "/me/messages/m1/send"}],
        [{"id": "1", "method": "GET", "url": "/users/someone/messages"}],
        [{"id": "1", "method": "GET", "url": "/drives/d/items/i/content"}],  # a download, not a read
        ["not a request"],
    ],
)
async def test_unsafe_batches_are_refused(requests: list[Any]) -> None:
    fake = FakeGraph()
    client, _ = make(fake)
    with pytest.raises(GraphError):
        await client.read_post(USER, "/$batch", {"requests": requests})
    assert fake.requests == []


# -- downloads ----------------------------------------------------------------------------------------------

CONTENT = "/drives/d1/items/i1/content"
FILE_URL = "https://contoso.sharepoint.com/_layouts/download.aspx?tempauth=abc"


async def test_downloads_follow_the_redirect_without_the_token() -> None:
    fake = FakeGraph(httpx.Response(302, headers={"Location": FILE_URL}), httpx.Response(200, content=b"file"))
    client, _ = make(fake)
    assert await client.download(USER, CONTENT) == b"file"
    graph_call, file_call = fake.requests
    assert graph_call.headers["authorization"] == f"Bearer {TOKEN}"
    assert str(file_call.url) == FILE_URL and "authorization" not in file_call.headers


@pytest.mark.parametrize(
    "location",
    ["http://contoso.sharepoint.com/x", "https://evil.example/x", "https://sharepoint.com.evil.example/x", ""],
)
async def test_downloads_only_go_to_sharepoint(location: str) -> None:
    fake = FakeGraph(httpx.Response(302, headers={"Location": location}))
    client, _ = make(fake)
    with pytest.raises(GraphError, match="SharePoint"):
        await client.download(USER, CONTENT)
    assert len(fake.requests) == 1


async def test_downloads_stop_at_the_size_cap() -> None:
    fake = FakeGraph(
        httpx.Response(302, headers={"Location": FILE_URL}),
        httpx.Response(200, content=b"x" * (MAX_DOWNLOAD_BYTES + 1)),
    )
    client, _ = make(fake)
    with pytest.raises(GraphError) as caught:
        await client.download(USER, CONTENT)
    assert caught.value.status == 413


# -- limits -------------------------------------------------------------------------------------------------


async def test_at_most_four_calls_at_once_per_user() -> None:
    in_flight = peak = 0

    async def slow(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, peak
        in_flight += 1
        peak = max(peak, in_flight)
        await asyncio.sleep(0.01)
        in_flight -= 1
        return ok()

    async def tokens(_: UUID) -> str:
        return TOKEN

    client = GraphClient(tokens, http=httpx.AsyncClient(transport=httpx.MockTransport(slow)))
    await asyncio.gather(*(client.get(USER, "/me") for _ in range(12)))
    assert peak == 4


async def test_one_call_per_second_per_chat() -> None:
    now = [100.0]
    fake = FakeGraph(handler=lambda _: ok())
    client, sleeps = make(fake, clock=lambda: now[0])
    await client.get(USER, "/chats/c1/messages")
    now[0] += 0.25
    await client.get(USER, "/chats/c1/messages")
    await client.get(USER, "/chats/c2/messages")  # another chat isn't held up
    assert sleeps.calls == [0.75]


# -- logs ---------------------------------------------------------------------------------------------------


async def test_logs_name_the_row_never_the_url_or_token(caplog: pytest.LogCaptureFixture) -> None:
    fake = FakeGraph(graph_error(429, headers={"Retry-After": "1"}), ok({"subject": "SECRET-SUBJECT"}))
    client, _ = make(fake)
    with caplog.at_level(logging.INFO, logger="m365_assistant.graph.client"):
        await client.get(USER, "/me/messages/MESSAGE-ID-MARKER", params={"$search": "QUERY-MARKER"})
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "Graph GET G7 -> 429" in logged and "Graph GET G7 -> 200" in logged
    for marker in ("TOKEN-MARKER", "MESSAGE-ID-MARKER", "QUERY-MARKER", "SECRET-SUBJECT"):
        assert marker not in logged


@pytest.mark.parametrize(
    ("link", "allowed"),
    [
        ("https://graph.microsoft.com/v1.0/me/mailFolders('inbox')/messages/delta?$deltatoken=x", True),
        ("https://graph.microsoft.com/v1.0/me/mailFolders('Inbox')/messages/delta?$deltatoken=x", True),
        ("https://graph.microsoft.com/v1.0/me/mailFolders('sentitems')/messages/delta?$deltatoken=x", True),
        ("https://graph.microsoft.com/v1.0/me/mailFolders('drafts')/messages/delta?$deltatoken=x", False),
        ("https://graph.microsoft.com/v1.0/me/mailFolders('in/../box')/messages/delta", False),
        ("https://graph.microsoft.com/v1.0/users('someone')/messages", False),
    ],
)
async def test_delta_links_with_key_segments(link: str, allowed: bool) -> None:
    """The real inbox delta link is written `mailFolders('inbox')` (04 §11): it matches G10, and is sent unchanged."""
    fake = FakeGraph(httpx.Response(200, json={"value": []}))
    client, _ = make(fake)
    if allowed:
        await client.get(USER, link)
        assert str(fake.requests[0].url).replace("%24", "$").replace("%27", "'").startswith(link.split("?")[0])
    else:
        with pytest.raises(GraphError):
            await client.get(USER, link)
        assert fake.requests == []
