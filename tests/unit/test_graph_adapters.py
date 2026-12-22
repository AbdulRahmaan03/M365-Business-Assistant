"""Contract tests for the Phase 1 adapters (G1–G3, G5–G7, G10, G18–G20, G51) against the mock Graph, plus
hand-made Graph shapes for the edge cases. A last group runs every adapter through the real client, so each
request it makes must pass the client's documented-route checks."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
import pytest

from m365_assistant.graph import GraphClient, GraphError, Json, UserContext, calendar, mail, people
from m365_assistant.graph.mock import MockGraph
from m365_assistant.graph.paging import BATCH_SIZE, batch_get, graph_datetime, segment, utc_param


class Recorder:
    """Wraps a GraphApi and records each call: (method, path, params, headers, body)."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.calls: list[tuple[str, str, dict[str, str], dict[str, str], Json | None]] = []

    async def get(self, user: UserContext, path: str, *, params: Any = None, headers: Any = None) -> Json:
        self.calls.append(("GET", path, dict(params or {}), dict(headers or {}), None))
        return await self.inner.get(user, path, params=params, headers=headers)

    async def read_post(self, user: UserContext, path: str, body: Json) -> Json:
        self.calls.append(("POST", path, {}, {}, body))
        return await self.inner.read_post(user, path, body)


class Scripted:
    """A GraphApi that answers GETs from a list of pages (for shapes the mock can't easily produce)."""

    def __init__(self, *pages: Json) -> None:
        self.pages = list(pages)
        self.paths: list[str] = []

    async def get(self, user: UserContext, path: str, *, params: Any = None, headers: Any = None) -> Json:
        self.paths.append(path)
        return self.pages.pop(0)


USER = UserContext(UUID(int=1), "oid", "tid")


# -- G1, G2, G3, G5 -----------------------------------------------------------------------------------------


async def test_profile(graph: MockGraph, omar: UserContext) -> None:
    recorder = Recorder(graph)
    profile = await people.get_profile(recorder, omar)
    assert profile.display_name == "Omar Haddad" and profile.email.endswith("@democo.example")
    assert profile.id == omar.oid
    assert recorder.calls[0][2] == {"$select": people.PROFILE_FIELDS}


async def test_colleagues_come_ranked_first_then_from_the_directory(graph: MockGraph, omar: UserContext) -> None:
    recorder = Recorder(graph)
    found = await people.find_colleagues(recorder, omar, "Ahmed")
    assert found and all("ahmed" in c.display_name.lower() for c in found)
    assert len({c.email.lower() for c in found}) == len(found)  # one entry per address
    sources = [c.source for c in found]
    assert sources == sorted(sources, key=lambda s: s != "people")  # people (G3) before directory (G2)
    (_, g3, g3_params, _, _), (_, g2, g2_params, g2_headers, _) = recorder.calls
    assert g3 == "/me/people" and g3_params["$search"] == '"Ahmed"'
    assert g2 == "/users" and g2_params["$search"] == '"displayName:Ahmed"' and g2_params["$count"] == "true"
    assert g2_headers == {"ConsistencyLevel": "eventual"}


async def test_colleague_names_cant_break_out_of_the_search(graph: MockGraph, omar: UserContext) -> None:
    recorder = Recorder(graph)
    await people.find_colleagues(recorder, omar, 'Ahmed" OR "mail:x\\')
    for _, _, params, _, _ in recorder.calls:
        assert params["$search"].count('"') == 2 and "\\" not in params["$search"]
    assert await people.find_colleagues(recorder, omar, ' "" ') == []
    assert len(recorder.calls) == 2  # an empty name makes no call


async def test_a_directory_only_match_is_found(graph: MockGraph, omar: UserContext) -> None:
    scripted = Scripted(
        {"value": []},
        {"value": [{"id": "u1", "displayName": "Dana Example", "userPrincipalName": "dana@democo.example"}]},
    )
    (dana,) = await people.find_colleagues(scripted, omar, "Dana")
    assert (dana.email, dana.source) == ("dana@democo.example", "directory")


async def test_mailbox_settings(graph: MockGraph, omar: UserContext) -> None:
    settings = await people.get_mailbox_settings(graph, omar)
    assert settings.time_zone == "Arabian Standard Time"
    assert settings.working_days[0] == "monday" and (settings.work_start, settings.work_end) == ("08:00", "17:00")
    assert settings.language


# -- G6 mail search -----------------------------------------------------------------------------------------


def test_mail_query() -> None:
    assert mail.mail_query("  delivery   date ") == "delivery date"
    assert (
        mail.mail_query("PO", sender='Sara "x" \\', since=date(2027, 1, 1), until=date(2027, 1, 31))
        == 'PO from:"Sara x" received>=2027-01-01 received<=2027-01-31'
    )
    assert mail.mail_query("", sender="Sara") == 'from:"Sara"'
    with pytest.raises(GraphError):
        mail.mail_query("   ", sender=' " ')


def test_mail_query_alternatives_share_the_sender_and_dates() -> None:
    query = mail.mail_query(["تصاريح المواقف", "parking  permits", " "], sender="Sara", since=date(2027, 1, 1))
    assert query == (
        '(تصاريح المواقف from:"Sara" received>=2027-01-01) OR (parking permits from:"Sara" received>=2027-01-01)'
    )
    assert mail.mail_query(["delivery", ""]) == "delivery"
    assert mail.mail_query([], until=date(2027, 1, 2)) == "received<=2027-01-02"


async def test_mail_search_matches_either_alternative(graph: MockGraph, omar: UserContext) -> None:
    english = await mail.search_mail(graph, omar, "forklift")
    either = await mail.search_mail(graph, omar, ["nosuchwordanywhere", "forklift"])
    assert english and {h.summary.id for h in either} == {h.summary.id for h in english}
    later = await mail.search_mail(graph, omar, ["nosuchwordanywhere", "forklift"], since=date(2027, 1, 20))
    assert later and all(h.summary.received and h.summary.received.date() >= date(2027, 1, 19) for h in later)
    assert len(later) < len(either)  # the dates apply to every alternative


async def test_mail_search(graph: MockGraph, omar: UserContext) -> None:
    recorder = Recorder(graph)
    hits = await mail.search_mail(recorder, omar, "delivery", size=500)
    assert hits and all(h.summary.id and h.summary.received for h in hits)
    assert all("<c0>" not in h.snippet and "<ddd/>" not in h.snippet for h in hits)
    (request,) = recorder.calls[0][4]["requests"]
    assert request["entityTypes"] == ["message"] and request["size"] == mail.MAX_SEARCH
    assert request["enableTopResults"] is True


async def test_mail_search_by_sender_and_dates(graph: MockGraph, omar: UserContext) -> None:
    hits = await mail.search_mail(graph, omar, "delivery")
    sender = hits[0].summary.sender
    assert sender is not None
    day = hits[0].summary.received.astimezone(graph.local_zone).date()  # type: ignore[union-attr]
    narrowed = await mail.search_mail(graph, omar, "delivery", sender=sender.name, since=day, until=day)
    assert hits[0].summary.id in {h.summary.id for h in narrowed}
    assert all(h.summary.sender == sender for h in narrowed)


# -- G7 and G51 ---------------------------------------------------------------------------------------------


async def test_read_a_message_as_plain_text(graph: MockGraph, omar: UserContext) -> None:
    (hit, *_) = await mail.search_mail(graph, omar, "delivery")
    recorder = Recorder(graph)
    message = await mail.read_message(recorder, omar, hit.summary.id)
    assert message.summary == hit.summary
    assert message.body and "<" not in message.body
    assert recorder.calls[0][3] == mail.TEXT_BODY


def test_an_html_body_is_refused() -> None:
    with pytest.raises(GraphError):
        mail.message({"id": "m1", "body": {"contentType": "html", "content": "<p>x</p>"}})


async def test_read_several_messages_in_order(graph: MockGraph, omar: UserContext) -> None:
    hits = await mail.search_mail(graph, omar, "delivery")
    ids = [h.summary.id for h in hits[:3]]
    recorder = Recorder(graph)
    results = await mail.read_messages(recorder, omar, [*ids, "missing-id"])
    assert [r.summary.id for r in results[:3]] == ids  # type: ignore[union-attr]
    assert isinstance(results[3], GraphError) and results[3].status == 404
    assert [c[1] for c in recorder.calls] == ["/$batch"]


async def test_large_reads_are_split_into_batches_of_twenty(graph: MockGraph, omar: UserContext) -> None:
    recorder = Recorder(graph)
    results = await mail.read_messages(recorder, omar, [f"missing-{i}" for i in range(BATCH_SIZE + 5)])
    assert len(results) == BATCH_SIZE + 5 and len(recorder.calls) == 2
    assert [len(c[4]["requests"]) for c in recorder.calls] == [20, 5]  # type: ignore[index]


class Sleeps:
    def __init__(self) -> None:
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


async def test_throttled_batch_requests_are_sent_again(graph: MockGraph, omar: UserContext) -> None:
    ids = [h.summary.id for h in (await mail.search_mail(graph, omar, "delivery"))[:3]]
    paths = [f"/me/messages/{i}" for i in ids]
    graph.inject_failure("/me/messages/", GraphError(429, "ApplicationThrottled", "Slow down.", retry_after=3))
    recorder, sleeps = Recorder(graph), Sleeps()
    results = await batch_get(recorder, omar, paths, sleep=sleeps)
    assert all(not isinstance(r, GraphError) for r in results)
    assert [r["id"] for r in results] == ids  # type: ignore[index]
    assert sleeps.calls == [3.0]
    assert [len(c[4]["requests"]) for c in recorder.calls] == [3, 1]  # type: ignore[index]  # only the throttled one again


async def test_a_batch_request_throttled_three_times_is_an_error(graph: MockGraph, omar: UserContext) -> None:
    (hit, *_) = await mail.search_mail(graph, omar, "delivery")
    for _ in range(3):
        graph.inject_failure("/me/messages/", GraphError(503, "ServiceUnavailable", "Busy."))
    sleeps = Sleeps()
    (result,) = await batch_get(graph, omar, [f"/me/messages/{hit.summary.id}"], sleep=sleeps)
    assert isinstance(result, GraphError) and result.status == 503
    assert sleeps.calls == [1.0, 2.0]


# -- G10 inbox changes --------------------------------------------------------------------------------------


async def test_inbox_changes_start_from_a_time_then_report_nothing_new(graph: MockGraph, omar: UserContext) -> None:
    first = await mail.inbox_changes(graph, omar, received_since=graph.now - timedelta(days=30))
    assert first.messages and first.delta_link and first.removed_ids == []
    received = [m.received for m in first.messages]
    assert received == sorted(received)  # type: ignore[type-var]
    again = await mail.inbox_changes(graph, omar, delta_link=first.delta_link)
    assert again.messages == [] and again.delta_link


async def test_the_first_inbox_sync_needs_a_start_time(graph: MockGraph, omar: UserContext) -> None:
    recorder = Recorder(graph)
    with pytest.raises(GraphError):
        await mail.inbox_changes(recorder, omar)
    assert recorder.calls == []


async def test_inbox_changes_since_a_time(graph: MockGraph, omar: UserContext) -> None:
    recorder = Recorder(graph)
    since = graph.now - timedelta(days=2)
    recent = await mail.inbox_changes(recorder, omar, received_since=since)
    assert all(m.received and m.received >= since for m in recent.messages)
    assert recorder.calls[0][2]["$filter"] == f"receivedDateTime ge {utc_param(since)}"


async def test_inbox_changes_report_removed_mail() -> None:
    link = "https://graph.microsoft.com/v1.0/me/mailFolders/inbox/messages/delta?$deltatoken=a"
    scripted = Scripted(
        {
            "value": [
                {"id": "m2", "subject": "New", "receivedDateTime": "2027-01-02T08:00:00Z"},
                {"id": "m1", "@removed": {"reason": "deleted"}},
            ],
            "@odata.deltaLink": link + "b",
        }
    )
    changes = await mail.inbox_changes(scripted, USER, delta_link=link)
    assert [m.id for m in changes.messages] == ["m2"] and changes.removed_ids == ["m1"]
    assert changes.delta_link == link + "b" and scripted.paths == [link]


# -- G8 and G52: unread mail in the inbox and the user's own folders ----------------------------------------


def omar_mail(graph: MockGraph) -> list[Any]:
    return sorted(graph.mailboxes["omar.haddad"].values(), key=lambda m: m.received)


async def test_unread_mail_reads_the_inbox_and_the_users_own_folders(graph: MockGraph, omar: UserContext) -> None:
    """22 December 2026: the pilot user's rules file mail in folders of their own, which the inbox alone missed."""
    since = graph.now - timedelta(days=3)
    recent = [m for m in omar_mail(graph) if m.folder == "inbox" and not m.is_read and m.received >= since]
    assert len(recent) >= 2
    recent[0].folder = "Suppliers"  # filed by a rule of the user's
    recent[1].folder = "junkemail"  # skipped, like Sent Items and Deleted Items
    old = next(m for m in omar_mail(graph) if m.folder == "inbox" and m.is_read and m.received < since)
    old.is_read, old.folder = False, "Projects"  # unread, but older than the time asked
    recorder = Recorder(graph)

    unread = await mail.unread_mail(recorder, omar, received_since=since)

    ids = [m.id for m in unread.messages]
    assert recent[0].id in ids and recent[1].id not in ids and old.id not in ids
    assert all(not m.is_read and m.received and m.received >= since for m in unread.messages)
    assert [m.received for m in unread.messages] == sorted(m.received for m in unread.messages if m.received)
    by_name = {folder.name: folder for folder in unread.folders.values()}
    assert set(by_name) == {"Inbox", "Suppliers", "Projects"}  # each folder with unread mail, of any age
    in_inbox = sum(1 for m in omar_mail(graph) if m.folder == "inbox" and not m.is_read)
    assert by_name["Inbox"].inbox and by_name["Inbox"].unread == in_inbox  # as Outlook counts it
    assert (by_name["Suppliers"].unread, by_name["Projects"].unread, by_name["Suppliers"].inbox) == (1, 1, False)
    filed = next(m for m in unread.messages if m.id == recent[0].id)
    assert unread.folders[filed.folder_id].name == "Suppliers"

    listed, anywhere, folders = recorder.calls
    assert listed[:2] == anywhere[:2] == ("GET", "/me/messages")
    assert listed[2] == {
        "$filter": f"isRead eq false and receivedDateTime ge {utc_param(since)}",
        "$select": f"{mail.SUMMARY_FIELDS},parentFolderId",
        "$top": "50",
    }
    assert anywhere[2] == {"$filter": "isRead eq false", "$select": "parentFolderId", "$top": "500"}
    assert folders[:2] == ("POST", "/$batch")
    urls = [request["url"] for request in (folders[4] or {})["requests"]]
    names = ("inbox", *mail.SKIPPED_FOLDERS)
    assert urls[: len(names)] == [f"/me/mailFolders/{name}?$select={mail.FOLDER_FIELDS}" for name in names]
    assert len(urls) == len(names) + 4  # and the inbox, Suppliers, Projects and Junk Email by ID


async def test_a_folder_the_mailbox_lacks_or_cant_read_is_not_skipped(graph: MockGraph, omar: UserContext) -> None:
    since = graph.now - timedelta(days=3)
    recent = [m for m in omar_mail(graph) if m.folder == "inbox" and not m.is_read and m.received >= since]
    recent[0].folder = "archive"
    graph.inject_failure("/me/mailFolders/archive", GraphError(404, "ErrorItemNotFound", "Not found."))
    unread = await mail.unread_mail(graph, omar, received_since=since)
    kept = next(m for m in unread.messages if m.id == recent[0].id)  # no archive to skip, as far as Graph said
    assert kept.folder_id in unread.folders and unread.folders[kept.folder_id].name == "Archive"


# -- G18, G19, G20 calendar ---------------------------------------------------------------------------------


async def test_calendar_view_in_utc_and_start_order(graph: MockGraph, omar: UserContext) -> None:
    recorder = Recorder(graph)
    meetings = await calendar.calendar_view(recorder, omar, graph.now, graph.now + timedelta(days=7))
    assert meetings
    starts = [m.start for m in meetings]
    assert all(s is not None and s.tzinfo == UTC for s in starts) and starts == sorted(starts)  # type: ignore[type-var]
    assert all(m.end and m.start and m.end > m.start for m in meetings)
    _, path, params, headers, _ = recorder.calls[0]
    assert path == "/me/calendarView" and headers == {"Prefer": calendar.UTC_TIMES}
    assert params["startDateTime"].endswith("Z") and params["$orderby"] == "start/dateTime"


@pytest.mark.parametrize("days", [0, -1, 63])
async def test_calendar_windows_are_checked(graph: MockGraph, omar: UserContext, days: int) -> None:
    with pytest.raises(GraphError):
        await calendar.calendar_view(graph, omar, graph.now, graph.now + timedelta(days=days))


async def test_times_sent_to_graph_must_be_aware(graph: MockGraph, omar: UserContext) -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        await calendar.calendar_view(graph, omar, datetime(2027, 1, 1), datetime(2027, 1, 2))


async def test_one_meeting_in_full(graph: MockGraph, omar: UserContext) -> None:
    meetings = await calendar.calendar_view(graph, omar, graph.now, graph.now + timedelta(days=7))
    online = next(m for m in meetings if m.join_url)
    full = await calendar.get_meeting(graph, omar, online.id)
    assert full.id == online.id and full.start == online.start
    assert full.body and "<" not in full.body and full.join_url.startswith("https://")
    assert full.organizer is not None and full.my_response


async def test_calendar_changes(graph: MockGraph, omar: UserContext) -> None:
    first = await calendar.calendar_changes(graph, omar, start=graph.now, end=graph.now + timedelta(days=7))
    assert first.meetings and first.delta_link
    again = await calendar.calendar_changes(graph, omar, delta_link=first.delta_link)
    assert again.meetings == [] and again.delta_link
    with pytest.raises(GraphError):
        await calendar.calendar_changes(graph, omar)


async def test_calendar_changes_report_removed_meetings() -> None:
    scripted = Scripted(
        {"value": [{"id": "e1", "@removed": {"reason": "deleted"}}], "@odata.deltaLink": "https://graph/d"}
    )
    changes = await calendar.calendar_changes(scripted, USER, delta_link="https://graph/c")
    assert changes.meetings == [] and changes.removed_ids == ["e1"]


def test_meeting_parsing_handles_sparse_items() -> None:
    meeting = calendar.meeting(
        {"id": "e1", "attendees": [{"emailAddress": {}}, "junk", {"emailAddress": {"address": "a@x"}}]}
    )
    assert meeting.start is None and meeting.organizer is None and meeting.join_url == ""
    assert [a.address.email for a in meeting.attendees] == ["a@x"]
    private = calendar.meeting({"id": "e2", "sensitivity": "private"})
    assert private.is_private


# -- shared helpers -----------------------------------------------------------------------------------------


def test_graph_datetimes() -> None:
    expected = datetime(2027, 1, 22, 12, 0, 0, 123456, tzinfo=UTC)
    assert graph_datetime({"dateTime": "2027-01-22T12:00:00.1234567", "timeZone": "UTC"}) == expected
    assert graph_datetime("2027-01-22T12:00:00Z") == expected.replace(microsecond=0)
    assert graph_datetime(None) is None and graph_datetime({"dateTime": ""}) is None
    with pytest.raises(GraphError):
        graph_datetime({"dateTime": "2027-01-22T16:00:00", "timeZone": "Arabian Standard Time"})
    assert graph_datetime("2027-01-22T16:00:00.1234567+04:00") == expected  # the offset survives the trimming
    with pytest.raises(GraphError):
        graph_datetime("yesterday")


def test_ids_stay_one_path_segment() -> None:
    assert segment("AAMk/ab+c==") == "AAMk%2Fab%2Bc=="
    assert segment("a?b#c") == "a%3Fb%23c"
    for bad in ("", ".", ".."):
        with pytest.raises(GraphError):
            segment(bad)


# -- through the real client --------------------------------------------------------------------------------


def via_client(graph: MockGraph, user: UserContext) -> tuple[GraphClient, list[httpx.Request]]:
    """The real GraphClient, with the mock Graph standing in for Microsoft behind an in-memory transport."""
    seen: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.raw_path.decode().removeprefix("/v1.0")
        headers = {k: v for k, v in request.headers.items() if k.lower() in {"prefer", "consistencylevel"}}
        try:
            if request.method == "GET":
                body = await graph.get(user, path, headers=headers)
            else:
                body = await graph.read_post(user, path, httpx.Response(200, content=request.content).json())
        except GraphError as error:
            return httpx.Response(error.status, json=error.to_json())
        return httpx.Response(200, json=body)

    async def tokens(_: UUID) -> str:
        return "TOKEN"

    client = GraphClient(tokens, http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    return client, seen


async def test_every_adapter_passes_the_real_clients_checks(graph: MockGraph, omar: UserContext) -> None:
    client, seen = via_client(graph, omar)
    now = graph.now
    assert (await people.get_profile(client, omar)).display_name == "Omar Haddad"
    assert await people.find_colleagues(client, omar, "Ahmed")
    assert (await people.get_mailbox_settings(client, omar)).time_zone
    hits = await mail.search_mail(client, omar, "delivery")
    assert (await mail.read_message(client, omar, hits[0].summary.id)).body
    assert not any(isinstance(r, GraphError) for r in await mail.read_messages(client, omar, [hits[0].summary.id]))
    first = await mail.inbox_changes(client, omar, received_since=now - timedelta(days=3))
    assert (await mail.inbox_changes(client, omar, delta_link=first.delta_link)).delta_link
    meetings = await calendar.calendar_view(client, omar, now, now + timedelta(days=7))
    assert (await calendar.get_meeting(client, omar, meetings[0].id)).subject
    changes = await calendar.calendar_changes(client, omar, start=now, end=now + timedelta(days=7))
    assert (await calendar.calendar_changes(client, omar, delta_link=changes.delta_link)).delta_link
    assert all(str(r.url).startswith("https://graph.microsoft.com/v1.0/") for r in seen)
    assert {r.method for r in seen} == {"GET", "POST"}
