"""Security boundaries the mock must hold, so tests built on it can prove the app holds them too.

Users see only their own mailbox, calendar, OneDrive and chats, and only the sites they belong to (05 §16 isolation
tests). Writes need an approved action's UUID, run once, and can't be smuggled through reads or $batch.
"""

from __future__ import annotations

import uuid

import pytest

from m365_assistant.graph import GraphError, Json, UserContext
from m365_assistant.graph.mock import MockGraph


async def status_of(call: object) -> int:
    try:
        await call  # type: ignore[misc]
    except GraphError as error:
        return error.status
    return 200


async def search(graph: MockGraph, user: UserContext, types: list[str], query: str) -> list[Json]:
    body = {"requests": [{"entityTypes": types, "query": {"queryString": query}, "size": 25}]}
    container = (await graph.read_post(user, "/search/query", body))["value"][0]["hitsContainers"][0]
    return container.get("hits", [])


# -- isolation --------------------------------------------------------------------------------------------------


async def test_another_users_mail_is_invisible(graph: MockGraph, omar: UserContext, ahmed: UserContext) -> None:
    theirs = graph.id_for("mail.second.commission", "ahmed.almansoori")
    assert await status_of(graph.get(ahmed, f"/me/messages/{theirs}")) == 200
    assert await status_of(graph.get(omar, f"/me/messages/{theirs}")) == 404
    assert (
        await status_of(graph.write(omar, "POST", f"/me/messages/{theirs}/createReply", {}, action_id=uuid.uuid4()))
        == 404
    )
    assert await search(graph, omar, ["message"], "commission statement") == []
    assert await search(graph, ahmed, ["message"], "commission statement")


async def test_another_users_meetings_are_invisible(graph: MockGraph, omar: UserContext) -> None:
    theirs = graph.id_for("event.second.visits", "ahmed.almansoori")
    assert await status_of(graph.get(omar, f"/me/events/{theirs}")) == 404
    assert await status_of(graph.write(omar, "POST", f"/me/events/{theirs}/cancel", {}, action_id=uuid.uuid4())) == 404
    assert await search(graph, omar, ["event"], "Customer visits Abu Dhabi") == []


async def test_another_users_onedrive_is_invisible(graph: MockGraph, omar: UserContext, ahmed: UserContext) -> None:
    item = graph.files[graph.id_for("file.second.tracker")]
    path = f"/drives/{item.drive_id}/items/{item.id}"
    assert await status_of(graph.get(ahmed, path)) == 200
    assert await status_of(graph.get(omar, path)) == 404
    assert await status_of(graph.download(omar, f"{path}/content")) == 404
    assert await search(graph, omar, ["driveItem"], "commission tracker") == []


async def test_a_restricted_site_is_invisible_to_non_members(graph: MockGraph, omar: UserContext) -> None:
    yousef = graph.user_context("yousef.darwish")  # on the management site
    item = graph.files[graph.id_for("file.mgmt.boardpack")]
    path = f"/drives/{item.drive_id}/items/{item.id}"
    assert await status_of(graph.get(yousef, path)) == 200
    assert await status_of(graph.get(omar, path)) == 404
    seen_by_omar = [h["resource"]["name"] for h in await search(graph, omar, ["driveItem", "listItem"], "Sharjah")]
    assert "Board pack - January 2027.pdf" not in seen_by_omar  # keeps a no-answer question unanswerable
    seen_by_yousef = await search(graph, yousef, ["driveItem"], "Sharjah warehouse lease")
    assert [h["resource"]["name"] for h in seen_by_yousef] == ["Board pack - January 2027.pdf"]


async def test_another_users_chats_are_invisible(graph: MockGraph, omar: UserContext, ahmed: UserContext) -> None:
    chat = graph.id_for("dm:ahmed.almansoori+sami.aziz")
    assert await status_of(graph.get(ahmed, f"/chats/{chat}/messages")) == 200
    assert await status_of(graph.get(omar, f"/chats/{chat}/messages")) == 403
    body = {"body": {"contentType": "text", "content": "hi"}}
    assert await status_of(graph.write(omar, "POST", f"/chats/{chat}/messages", body, action_id=uuid.uuid4())) == 403
    chats = (await graph.get(omar, "/me/chats", params={"$top": "50"}))["value"]
    assert chat not in {c["id"] for c in chats}
    assert await search(graph, omar, ["chatMessage"], "fallback discount") == []


async def test_people_ranking_uses_only_the_users_own_activity(graph: MockGraph, omar: UserContext) -> None:
    before = (await graph.get(omar, "/me/people", params={"$top": "40"}))["value"]
    graph.deliver("fatima.alzaabi", ["ahmed.almansoori"], "Another statement", "For Ahmed only")
    after = (await graph.get(omar, "/me/people", params={"$top": "40"}))["value"]
    assert before == after


# -- the write gate ---------------------------------------------------------------------------------------------


async def test_writes_need_an_action_uuid_and_run_once(graph: MockGraph, omar: UserContext) -> None:
    body = {"subject": "x"}
    with pytest.raises(GraphError) as caught:
        await graph.write(omar, "POST", "/me/messages", body, action_id="not-a-uuid")  # type: ignore[arg-type]
    assert caught.value.status == 400
    action = uuid.uuid4()
    await graph.write(omar, "POST", "/me/messages", body, action_id=action)
    assert await status_of(graph.write(omar, "POST", "/me/messages", body, action_id=action)) == 409
    assert [w.action_id for w in graph.writes] == [str(action)]


@pytest.mark.parametrize("method", ["DELETE", "PUT"])
async def test_no_delete_or_put(graph: MockGraph, omar: UserContext, method: str) -> None:
    message = graph.id_for("mail.proposal.v3", "omar.haddad")
    assert await status_of(graph.write(omar, method, f"/me/messages/{message}", None, action_id=uuid.uuid4())) == 405
    assert message in graph.mailboxes["omar.haddad"]


async def test_writes_cant_go_through_the_read_paths(graph: MockGraph, omar: UserContext) -> None:
    message = graph.id_for("mail.proposal.v3", "omar.haddad")
    assert await status_of(graph.read_post(omar, f"/me/messages/{message}/createReply", {})) == 400
    assert await status_of(graph.read_post(omar, "/me/messages", {"subject": "x"})) == 400
    smuggled = {"requests": [{"id": "1", "method": "POST", "url": "/me/messages", "body": {"subject": "x"}}]}
    assert await status_of(graph.read_post(omar, "/$batch", smuggled)) == 400
    drafts = [m for m in graph.mailboxes["omar.haddad"].values() if m.is_draft]
    assert drafts == []
    assert graph.writes == []


async def test_reads_cant_go_through_write(graph: MockGraph, omar: UserContext) -> None:
    assert await status_of(graph.write(omar, "POST", "/search/query", {"requests": []}, action_id=uuid.uuid4())) == 400
    assert graph.writes == []


async def test_failed_writes_are_not_retried_with_the_same_action(graph: MockGraph, omar: UserContext) -> None:
    graph.inject_failure("/me/messages", GraphError(429, "TooManyRequests", "Slow down", retry_after=2))
    action = uuid.uuid4()
    assert await status_of(graph.write(omar, "POST", "/me/messages", {"subject": "x"}, action_id=action)) == 429
    assert await status_of(graph.write(omar, "POST", "/me/messages", {"subject": "x"}, action_id=action)) == 409
