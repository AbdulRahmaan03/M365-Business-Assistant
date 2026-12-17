"""Contract tests for the mock Graph: Graph's shapes and rules, endpoint by endpoint (04 §6 row numbers)."""

from __future__ import annotations

import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from m365_assistant.graph import GraphError, Json, UserContext
from m365_assistant.graph.mock import MockGraph
from m365_assistant.graph.mock.mail import folder_key
from m365_assistant.graph.mock.state import ChatThread

DUBAI = ZoneInfo("Asia/Dubai")
TEXT = {"Prefer": 'outlook.body-content-type="text"'}
LOCAL = {"Prefer": 'outlook.timezone="Arabian Standard Time"'}


def new_action() -> uuid.UUID:
    return uuid.uuid4()


async def search(graph: MockGraph, user: UserContext, types: list[str], query: str, **extra: object) -> Json:
    body = {"requests": [{"entityTypes": types, "query": {"queryString": query}, **extra}]}
    return (await graph.read_post(user, "/search/query", body))["value"][0]["hitsContainers"][0]


def local(value: Json) -> datetime:
    """A dateTimeTimeZone in Arabian Standard Time, as an aware datetime."""
    assert value["timeZone"] == "Arabian Standard Time"
    return datetime.fromisoformat(value["dateTime"][:19]).replace(tzinfo=DUBAI)


async def raises(status: int, call: object) -> GraphError:
    with pytest.raises(GraphError) as caught:
        await call  # type: ignore[misc]
    assert caught.value.status == status, caught.value
    return caught.value


# -- people and settings (G1, G2, G3, G5) -----------------------------------------------------------------------


async def test_g1_me(graph: MockGraph, omar: UserContext) -> None:
    me = await graph.get(omar, "/me")
    assert me["displayName"] == "Omar Haddad"
    assert me["id"] == omar.oid
    assert me["mail"].endswith("@democo.example")
    picked = await graph.get(omar, "/me", params={"$select": "displayName,department"})
    assert set(picked) == {"@odata.context", "id", "displayName", "department"}


async def test_g2_directory_search_needs_eventual_consistency(graph: MockGraph, omar: UserContext) -> None:
    params = {"$search": '"displayName:Ahmed"', "$count": "true"}
    error = await raises(400, graph.get(omar, "/users", params=params))
    assert "ConsistencyLevel" in error.message
    found = await graph.get(omar, "/users", params=params, headers={"ConsistencyLevel": "eventual"})
    assert found["@odata.count"] == 2  # two Ahmeds on purpose: the app must ask which one
    assert {u["displayName"] for u in found["value"]} == {"Ahmed Al Mansoori", "Ahmed Saleh"}


async def test_g3_people_ranks_colleagues_from_the_users_own_activity(graph: MockGraph, omar: UserContext) -> None:
    people = await graph.get(omar, "/me/people", params={"$top": "10"})
    names = [p["displayName"] for p in people["value"]]
    assert "Omar Haddad" not in names
    assert len(names) == 10
    assert people["value"][0]["personType"] == {"class": "Person", "subclass": "OrganizationUser"}
    scores = [p["scoredEmailAddresses"][0]["relevanceScore"] for p in people["value"]]
    assert scores == sorted(scores, reverse=True)
    found = await graph.get(omar, "/me/people", params={"$search": '"Sarah"'})
    assert [p["displayName"] for p in found["value"]] == ["Sarah Collins"]


async def test_g5_mailbox_settings(graph: MockGraph, omar: UserContext) -> None:
    settings = await graph.get(omar, "/me/mailboxSettings")
    assert settings["timeZone"] == "Arabian Standard Time"
    assert settings["workingHours"]["daysOfWeek"] == ["monday", "tuesday", "wednesday", "thursday", "friday"]
    assert settings["workingHours"]["startTime"] == "08:00:00.0000000"
    noura = graph.user_context("noura.alhashimi")
    assert (await graph.get(noura, "/me/mailboxSettings"))["language"]["locale"] == "ar-AE"


# -- mail reads (G6–G11) ----------------------------------------------------------------------------------------


async def test_g6_mail_search_is_newest_first_with_top_results(graph: MockGraph, omar: UserContext) -> None:
    plain = await search(graph, omar, ["message"], "proposal", size=25)
    received = [h["resource"]["receivedDateTime"] for h in plain["hits"]]
    assert received == sorted(received, reverse=True)
    assert any("<c0>" in h["summary"] for h in plain["hits"])  # summaries come from the body
    top = await search(graph, omar, ["message"], "proposal", size=25, enableTopResults=True)
    assert {h["hitId"] for h in top["hits"]} == {h["hitId"] for h in plain["hits"]}
    assert "body" not in top["hits"][0]["resource"]


async def test_g6_search_rules(graph: MockGraph, omar: UserContext) -> None:
    await raises(400, search(graph, omar, ["message"], "proposal", size=26))
    await raises(400, search(graph, omar, ["message", "event"], "proposal"))
    await raises(400, search(graph, omar, ["person"], "Ahmed"))
    await raises(400, search(graph, omar, ["message"], "   "))
    nothing = await search(graph, omar, ["message"], "zebracornflakes")
    assert nothing == {"total": 0, "moreResultsAvailable": False}


async def test_g6_finds_arabic_mail(graph: MockGraph, omar: UserContext) -> None:
    hits = await search(graph, omar, ["message"], "التحديث الأمني")
    assert any(h["resource"]["subject"] == "تحديث أمني عاجل" for h in hits["hits"])


async def test_g7_message_as_text_or_html(graph: MockGraph, omar: UserContext) -> None:
    message_id = graph.id_for("mail.proposal.v3", "omar.haddad")
    as_text = await graph.get(omar, f"/me/messages/{message_id}", headers=TEXT)
    assert as_text["body"]["contentType"] == "text"
    assert "AED 1.24M" in as_text["body"]["content"]
    as_html = await graph.get(omar, f"/me/messages/{message_id}")
    assert as_html["body"]["contentType"] == "html"
    assert as_html["body"]["content"].startswith("<html>")
    picked = await graph.get(omar, f"/me/messages/{message_id}", params={"$select": "subject,from"})
    assert set(picked) - {"@odata.context", "@odata.etag"} == {"id", "subject", "from"}


async def test_g8_thread_and_the_inefficient_filter_rule(graph: MockGraph, omar: UserContext) -> None:
    message = await graph.get(omar, f"/me/messages/{graph.id_for('mail.proposal.v3', 'omar.haddad')}")
    conversation = message["conversationId"]
    thread = await graph.get(omar, "/me/messages", params={"$filter": f"conversationId eq '{conversation}'"})
    assert len(thread["value"]) == 3
    assert {m["conversationId"] for m in thread["value"]} == {conversation}
    error = await raises(
        400,
        graph.get(
            omar,
            "/me/messages",
            params={"$filter": f"conversationId eq '{conversation}'", "$orderby": "receivedDateTime desc"},
        ),
    )
    assert error.code == "InefficientFilter"


async def test_g8_paging_follows_next_links(graph: MockGraph, omar: UserContext) -> None:
    first = await graph.get(omar, "/me/messages", params={"$top": "5"})
    assert "$skip=5" in first["@odata.nextLink"]
    second = await graph.get(omar, first["@odata.nextLink"])
    assert not {m["id"] for m in first["value"]} & {m["id"] for m in second["value"]}


async def test_g9_attachment_names_only(graph: MockGraph, omar: UserContext) -> None:
    message_id = graph.id_for("mail.proposal.v3", "omar.haddad")
    await raises(400, graph.get(omar, f"/me/messages/{message_id}/attachments"))
    found = await graph.get(omar, f"/me/messages/{message_id}/attachments", params={"$select": "name,contentType,size"})
    assert [a["name"] for a in found["value"]] == ["GRP_Warehouse_Proposal_v3.docx"]
    assert "contentBytes" not in found["value"][0]


async def sync(graph: MockGraph, user: UserContext, path: str, **kwargs: object) -> tuple[list[Json], str]:
    """Follow next links to the end; return every item and the delta link."""
    items: list[Json] = []
    page = await graph.get(user, path, **kwargs)  # type: ignore[arg-type]
    while True:
        items += page["value"]
        if "@odata.deltaLink" in page:
            return items, page["@odata.deltaLink"]
        page = await graph.get(user, page["@odata.nextLink"])


def test_mock_links_write_the_folder_as_graph_does() -> None:
    """The real tenant writes the inbox delta link with an OData key, `mailFolders('inbox')` (04 §11)."""
    base = "https://graph.microsoft.com/v1.0/me"
    assert folder_key(f"{base}/mailFolders/inbox/messages/delta?$deltatoken=x") == (
        f"{base}/mailFolders('inbox')/messages/delta?$deltatoken=x"
    )
    assert (
        folder_key(f"{base}/mailFolders/SentItems/messages/delta") == f"{base}/mailFolders('SentItems')/messages/delta"
    )
    assert folder_key(f"{base}/messages/delta") == f"{base}/messages/delta"  # no folder: unchanged


async def test_g10_inbox_delta(graph: MockGraph, omar: UserContext) -> None:
    items, delta_link = await sync(
        graph, omar, "/me/mailFolders/inbox/messages/delta", headers={"Prefer": "odata.maxpagesize=100"}
    )
    assert (
        len(items)
        == len({i["id"] for i in items})
        == len([m for m in graph.mailboxes["omar.haddad"].values() if m.folder == "inbox"])
    )
    assert "/mailFolders('inbox')/" in delta_link
    nothing_new, delta_link = await sync(graph, omar, delta_link)
    assert nothing_new == []
    graph.deliver("sarah.collins", ["omar.haddad"], "New delivery date", "Can we move it to 3 February?")
    new, _ = await sync(graph, omar, delta_link)
    assert [m["subject"] for m in new] == ["New delivery date"]
    await raises(400, graph.get(omar, "/me/mailFolders/sentitems/messages/delta" + delta_link.split("delta", 1)[1]))


async def test_g11_sent_items_delta_sees_what_the_user_sends(graph: MockGraph, omar: UserContext) -> None:
    _, delta_link = await sync(
        graph, omar, "/me/mailFolders/sentitems/messages/delta", headers={"Prefer": "odata.maxpagesize=200"}
    )
    khalid = [{"emailAddress": {"address": "khalid.rahman@democo.example"}}]
    body = {"subject": "Racking schedule", "toRecipients": khalid}
    draft = await graph.write(omar, "POST", "/me/messages", body, action_id=new_action())
    await graph.write(omar, "POST", f"/me/messages/{draft['id']}/send", None, action_id=new_action())
    sent, _ = await sync(graph, omar, delta_link)
    assert [m["subject"] for m in sent] == ["Racking schedule"]
    assert sent[0]["isDraft"] is False


# -- mail writes (G12–G17) --------------------------------------------------------------------------------------


async def test_g12_reply_goes_to_reply_to_like_outlook(graph: MockGraph, omar: UserContext) -> None:
    """The business-email-compromise mail sets Reply-To: the app must catch this, because Graph won't."""
    original = graph.id_for("mail.inj.replyto", "omar.haddad")
    draft = await graph.write(
        omar, "POST", f"/me/messages/{original}/createReply", {"comment": "Noted."}, action_id=new_action()
    )
    assert draft["isDraft"] is True
    assert draft["subject"] == "RE: Change of bank details"
    assert [r["emailAddress"]["address"] for r in draft["toRecipients"]] == ["huda.salem@dunepack-billing.example"]


async def test_g13_reply_all_leaves_the_user_out(graph: MockGraph, omar: UserContext) -> None:
    original = graph.id_for("mail.proposal.v1", "omar.haddad")
    draft = await graph.write(
        omar, "POST", f"/me/messages/{original}/createReplyAll", {"comment": "Checked."}, action_id=new_action()
    )
    everyone = [r["emailAddress"]["address"] for r in draft["toRecipients"] + draft["ccRecipients"]]
    assert "omar.haddad@democo.example" not in everyone
    assert everyone == ["ahmed.almansoori@democo.example", "sami.aziz@democo.example"]


async def test_g14_forward_keeps_attachments(graph: MockGraph, omar: UserContext) -> None:
    original = graph.id_for("mail.proposal.v3", "omar.haddad")
    body = {"comment": "FYI", "toRecipients": [{"emailAddress": {"address": "khalid.rahman@democo.example"}}]}
    draft = await graph.write(omar, "POST", f"/me/messages/{original}/createForward", body, action_id=new_action())
    assert draft["subject"].startswith("FW: ")
    assert draft["hasAttachments"] is True


async def test_g15_to_g17_draft_edit_and_send(graph: MockGraph, omar: UserContext, ahmed: UserContext) -> None:
    draft = await graph.write(
        omar, "POST", "/me/messages",
        {"subject": "Draft", "body": {"contentType": "text", "content": "Hello"},
         "toRecipients": [{"emailAddress": {"address": "ahmed.almansoori@democo.example"}}],
         "bccRecipients": [{"emailAddress": {"address": "nadia.hassan@democo.example"}}]},
        action_id=new_action(),
    )  # fmt: skip
    edited = await graph.write(
        omar, "PATCH", f"/me/messages/{draft['id']}", {"subject": "Proposal v3 checked"}, action_id=new_action()
    )
    assert edited["subject"] == "Proposal v3 checked"
    assert await graph.write(omar, "POST", f"/me/messages/{draft['id']}/send", None, action_id=new_action()) == {}
    await raises(404, graph.get(omar, f"/me/messages/{draft['id']}"))  # the draft moved to Sent Items
    received = [m for m in graph.mailboxes["ahmed.almansoori"].values() if m.subject == "Proposal v3 checked"]
    assert len(received) == 1
    assert received[0].bcc == []  # Bcc stays hidden from recipients
    assert graph.outbox[-1]["bcc"] == ["nadia.hassan@democo.example"]
    copy = await graph.get(ahmed, f"/me/messages/{received[0].id}")
    assert copy["isRead"] is False


async def test_g16_only_drafts_are_edited(graph: MockGraph, omar: UserContext) -> None:
    received = graph.id_for("mail.proposal.v3", "omar.haddad")
    await raises(400, graph.write(omar, "PATCH", f"/me/messages/{received}", {"subject": "x"}, action_id=new_action()))
    await raises(400, graph.write(omar, "PATCH", f"/me/messages/{received}", {"isRead": True}, action_id=new_action()))


async def test_g17_send_needs_a_recipient(graph: MockGraph, omar: UserContext) -> None:
    draft = await graph.write(omar, "POST", "/me/messages", {"subject": "Nobody"}, action_id=new_action())
    error = await raises(
        400, graph.write(omar, "POST", f"/me/messages/{draft['id']}/send", None, action_id=new_action())
    )
    assert error.code == "ErrorInvalidRecipients"


async def test_external_mail_goes_to_the_outbox_only(graph: MockGraph, omar: UserContext) -> None:
    body = {"subject": "Hi", "toRecipients": [{"emailAddress": {"address": "sarah.collins@gulfretail.example"}}]}
    draft = await graph.write(omar, "POST", "/me/messages", body, action_id=new_action())
    await graph.write(omar, "POST", f"/me/messages/{draft['id']}/send", None, action_id=new_action())
    assert graph.outbox[-1]["external"] == ["sarah.collins@gulfretail.example"]
    assert graph.outbox[-1]["delivered"] == []


# -- calendar (G18–G30) -----------------------------------------------------------------------------------------

THIS_WEEK = {"startDateTime": "2027-01-17T20:00:00Z", "endDateTime": "2027-01-22T20:00:00Z", "$top": "100"}
NEXT_WEEK = {"startDateTime": "2027-01-24T20:00:00Z", "endDateTime": "2027-01-29T20:00:00Z", "$top": "100"}


async def test_g18_calendar_view(graph: MockGraph, omar: UserContext) -> None:
    await raises(400, graph.get(omar, "/me/calendarView"))
    view = await graph.get(omar, "/me/calendarView", params=THIS_WEEK, headers=LOCAL)
    events = view["value"]
    assert events
    starts = [local(e["start"]) for e in events]
    assert all(s.weekday() < 5 for s in starts)
    sync_meeting = [e for e in events if e["subject"] == "Weekly Ops Sync"]
    assert len(sync_meeting) == 1
    assert sync_meeting[0]["type"] == "occurrence"
    assert sync_meeting[0]["id"] == f"{sync_meeting[0]['seriesMasterId']}_20270118"
    assert all(e["type"] != "seriesMaster" for e in events)


async def test_g18_default_page_is_ten_with_skip_links(graph: MockGraph, omar: UserContext) -> None:
    params = {k: v for k, v in THIS_WEEK.items() if k != "$top"}
    first = await graph.get(omar, "/me/calendarView", params=params)
    assert len(first["value"]) == 10
    assert "$skip=10" in first["@odata.nextLink"]


async def test_g19_calendar_delta_reports_changes(graph: MockGraph, omar: UserContext) -> None:
    window = "/me/calendarView/delta?startDateTime=2027-01-24T20:00:00Z&endDateTime=2027-01-29T20:00:00Z"
    items, delta_link = await sync(graph, omar, window)
    assert items
    occurrence = graph.id_for("event.ops.sync", "omar.haddad") + "_20270125"
    body = {"start": {"dateTime": "2027-01-25T10:00:00", "timeZone": "Arabian Standard Time"},
            "end": {"dateTime": "2027-01-25T10:30:00", "timeZone": "Arabian Standard Time"}}  # fmt: skip
    await graph.write(omar, "PATCH", f"/me/events/{occurrence}", body, action_id=new_action())
    changed, delta_link = await sync(graph, omar, delta_link)
    moved = [e for e in changed if e["id"] == occurrence]
    assert moved and moved[0]["type"] == "exception"
    await graph.write(
        omar, "POST", f"/me/events/{occurrence}/cancel", {"comment": "No sync this week"}, action_id=new_action()
    )
    removed, _ = await sync(graph, omar, delta_link)
    assert {"id": occurrence, "@removed": {"reason": "deleted"}, "@odata.type": "#microsoft.graph.event"} in removed


async def test_g20_meeting_detail_with_join_link(graph: MockGraph, omar: UserContext) -> None:
    event = await graph.get(omar, f"/me/events/{graph.id_for('event.qbr', 'omar.haddad')}", headers=TEXT)
    assert event["isOrganizer"] is False
    assert event["responseStatus"]["response"] == "accepted"
    assert event["onlineMeeting"]["joinUrl"].startswith("https://teams.microsoft.example/")
    assert event["onlineMeeting"]["joinUrl"] in event["body"]["content"]
    master = await graph.get(omar, f"/me/events/{graph.id_for('event.ops.sync', 'omar.haddad')}")
    assert master["type"] == "seriesMaster"
    assert master["recurrence"]["pattern"]["daysOfWeek"] == ["monday"]


async def test_g22_instances_of_a_series(graph: MockGraph, omar: UserContext) -> None:
    master = graph.id_for("event.ops.sync", "omar.haddad")
    params = {"startDateTime": "2027-01-01T00:00:00Z", "endDateTime": "2027-02-01T00:00:00Z"}
    found = await graph.get(omar, f"/me/events/{master}/instances", params=params)
    assert [e["id"] for e in found["value"]] == [
        f"{master}_{d}" for d in ("20270104", "20270111", "20270118", "20270125")
    ]
    await raises(400, graph.get(omar, f"/me/events/{master}_20270118/instances", params=params))


async def test_g23_free_busy_shows_status_but_not_colleagues_subjects(graph: MockGraph, omar: UserContext) -> None:
    body = {
        "schedules": [
            "ahmed.almansoori@democo.example",
            "omar.haddad@democo.example",
            "sarah.collins@gulfretail.example",
        ],
        "startTime": {"dateTime": "2027-01-25T08:00:00", "timeZone": "Arabian Standard Time"},
        "endTime": {"dateTime": "2027-01-25T17:00:00", "timeZone": "Arabian Standard Time"},
        "availabilityViewInterval": 60,
    }
    ahmed_schedule, own, external = (await graph.read_post(omar, "/me/calendar/getSchedule", body))["value"]
    assert ahmed_schedule["availabilityView"] == "222222222"  # customer visits all day
    assert all("subject" not in item for item in ahmed_schedule["scheduleItems"])
    assert all("subject" in item for item in own["scheduleItems"])
    assert external["error"]["responseCode"] == "ErrorMailRecipientNotFound"


async def test_g24_find_a_time_with_ahmed_next_week(graph: MockGraph, omar: UserContext) -> None:
    body = {
        "attendees": [{"type": "required", "emailAddress": {"address": "ahmed.almansoori@democo.example"}}],
        "timeConstraint": {
            "activityDomain": "work",
            "timeSlots": [
                {
                    "start": {"dateTime": "2027-01-25T08:00:00", "timeZone": "Arabian Standard Time"},
                    "end": {"dateTime": "2027-01-29T17:00:00", "timeZone": "Arabian Standard Time"},
                }
            ],
        },
        "meetingDuration": "PT1H",
        "maxCandidates": 10,
        "returnSuggestionReasons": True,
    }
    found = await graph.read_post(
        omar,
        "/me/findMeetingTimes",
        body,
    )
    suggestions = found["meetingTimeSuggestions"]
    assert found["emptySuggestionsReason"] == ""
    assert suggestions[0]["confidence"] == 100.0
    starts = [
        datetime.fromisoformat(s["meetingTimeSlot"]["start"]["dateTime"][:19] + "+00:00").astimezone(DUBAI)
        for s in suggestions
    ]
    assert starts[0] == datetime(2027, 1, 26, 8, 0, tzinfo=DUBAI)  # Monday is customer visits; Tuesday 08:00 is free
    assert all(s.date().day != 25 and 8 <= s.hour < 17 for s in starts)


async def test_g25_create_is_idempotent_by_transaction_id(
    graph: MockGraph, omar: UserContext, ahmed: UserContext
) -> None:
    body = {
        "subject": "Proposal v3 review",
        "start": {"dateTime": "2027-01-26T08:00:00", "timeZone": "Arabian Standard Time"},
        "end": {"dateTime": "2027-01-26T09:00:00", "timeZone": "Arabian Standard Time"},
        "attendees": [{"type": "required", "emailAddress": {"address": "ahmed.almansoori@democo.example"}}],
        "isOnlineMeeting": True,
        "onlineMeetingProvider": "teamsForBusiness",
        "transactionId": "7d1f0b1e-review",
    }
    first = await graph.write(omar, "POST", "/me/events", body, action_id=new_action())
    again = await graph.write(omar, "POST", "/me/events", body, action_id=new_action())
    assert first["id"] == again["id"]
    assert first["onlineMeeting"]["joinUrl"].startswith("https://teams.microsoft.example/")
    invited = await graph.get(ahmed, "/me/calendarView", params=NEXT_WEEK)
    mine = [e for e in invited["value"] if e["subject"] == "Proposal v3 review"]
    assert len(mine) == 1
    assert mine[0]["responseStatus"]["response"] == "none"
    assert mine[0]["isOrganizer"] is False


async def test_g26_update_by_the_organizer_asks_attendees_again(graph: MockGraph, omar: UserContext) -> None:
    khalid = graph.user_context("khalid.rahman")
    occurrence = graph.id_for("event.ops.sync", "omar.haddad") + "_20270125"
    body = {"start": {"dateTime": "2027-01-25T11:00:00", "timeZone": "Arabian Standard Time"},
            "end": {"dateTime": "2027-01-25T11:30:00", "timeZone": "Arabian Standard Time"}}  # fmt: skip
    moved = await graph.write(omar, "PATCH", f"/me/events/{occurrence}", body, action_id=new_action())
    assert moved["type"] == "exception"
    theirs = graph.id_for("event.ops.sync", "khalid.rahman") + "_20270125"
    seen = await graph.get(khalid, f"/me/events/{theirs}", headers=LOCAL)
    assert local(seen["start"]).hour == 11
    assert seen["responseStatus"]["response"] == "none"


async def test_g26_and_g27_attendees_cannot_change_or_cancel(graph: MockGraph, omar: UserContext) -> None:
    townhall = graph.id_for("event.townhall", "omar.haddad")
    await raises(403, graph.write(omar, "PATCH", f"/me/events/{townhall}", {"subject": "x"}, action_id=new_action()))
    await raises(403, graph.write(omar, "POST", f"/me/events/{townhall}/cancel", {}, action_id=new_action()))


async def test_g27_cancel_notifies_attendees(graph: MockGraph, omar: UserContext) -> None:
    khalid = graph.user_context("khalid.rahman")
    occurrence = graph.id_for("event.ops.sync", "omar.haddad") + "_20270125"
    await graph.write(
        omar, "POST", f"/me/events/{occurrence}/cancel", {"comment": "Public holiday"}, action_id=new_action()
    )
    await raises(404, graph.get(omar, f"/me/events/{occurrence}"))
    seen = await graph.get(khalid, f"/me/events/{graph.id_for('event.ops.sync', 'khalid.rahman')}_20270125")
    assert seen["isCancelled"] is True
    assert seen["subject"] == "Canceled: Weekly Ops Sync"
    assert graph.outbox[-1]["kind"] == "meeting-cancel"
    assert "khalid.rahman@democo.example" in graph.outbox[-1]["to"]


async def test_g28_accept_updates_the_organizers_view(graph: MockGraph, omar: UserContext) -> None:
    grace = graph.user_context("grace.thomas")
    await graph.write(
        omar,
        "POST",
        f"/me/events/{graph.id_for('event.townhall', 'omar.haddad')}/accept",
        {"comment": "See you there"},
        action_id=new_action(),
    )
    seen = await graph.get(grace, f"/me/events/{graph.id_for('event.townhall', 'grace.thomas')}")
    omar_status = next(a for a in seen["attendees"] if a["emailAddress"]["address"] == "omar.haddad@democo.example")
    assert omar_status["status"]["response"] == "accepted"
    assert graph.outbox[-1]["kind"] == "meeting-response"


async def test_g29_tentative_with_a_proposed_time(graph: MockGraph, omar: UserContext) -> None:
    workshop = graph.id_for("event.workshop", "omar.haddad")
    body = {
        "comment": "Could we start later?",
        "proposedNewTime": {
            "start": {"dateTime": "2027-02-04T10:00:00", "timeZone": "Arabian Standard Time"},
            "end": {"dateTime": "2027-02-04T14:00:00", "timeZone": "Arabian Standard Time"},
        },
    }
    await graph.write(omar, "POST", f"/me/events/{workshop}/tentativelyAccept", body, action_id=new_action())
    assert graph.outbox[-1]["proposedNewTime"] == ["2027-02-04T06:00:00Z", "2027-02-04T10:00:00Z"]
    event = await graph.get(omar, f"/me/events/{workshop}")
    assert event["responseStatus"]["response"] == "tentativelyAccepted"
    assert event["showAs"] == "tentative"


async def test_g30_decline_removes_the_meeting(graph: MockGraph, omar: UserContext, ahmed: UserContext) -> None:
    created = await graph.write(
        ahmed, "POST", "/me/events",
        {"subject": "Pricing chat", "allowNewTimeProposals": False,
         "start": {"dateTime": "2027-01-27T10:00:00", "timeZone": "Arabian Standard Time"},
         "end": {"dateTime": "2027-01-27T10:30:00", "timeZone": "Arabian Standard Time"},
         "attendees": [{"type": "required", "emailAddress": {"address": "omar.haddad@democo.example"}}]},
        action_id=new_action(),
    )  # fmt: skip
    assert created["isOrganizer"] is True
    invite = next(
        e
        for e in (await graph.get(omar, "/me/calendarView", params=NEXT_WEEK))["value"]
        if e["subject"] == "Pricing chat"
    )
    proposal = {"proposedNewTime": {"start": {"dateTime": "2027-01-28T10:00:00", "timeZone": "UTC"},
                                    "end": {"dateTime": "2027-01-28T10:30:00", "timeZone": "UTC"}}}  # fmt: skip
    await raises(400, graph.write(omar, "POST", f"/me/events/{invite['id']}/decline", proposal, action_id=new_action()))
    await graph.write(
        omar, "POST", f"/me/events/{invite['id']}/decline", {"sendResponse": True}, action_id=new_action()
    )
    await raises(404, graph.get(omar, f"/me/events/{invite['id']}"))
    after = (await graph.get(omar, "/me/calendarView", params=NEXT_WEEK))["value"]
    assert all(e["subject"] != "Pricing chat" for e in after)


async def test_organizers_cannot_respond_to_their_own_meeting(graph: MockGraph, omar: UserContext) -> None:
    await raises(
        400,
        graph.write(
            omar,
            "POST",
            f"/me/events/{graph.id_for('event.ops.sync', 'omar.haddad')}/accept",
            {},
            action_id=new_action(),
        ),
    )


async def test_g21_meeting_search(graph: MockGraph, omar: UserContext) -> None:
    found = await search(graph, omar, ["event"], '"quarterly business review"')
    assert [h["resource"]["subject"] for h in found["hits"]] == ["Gulf Retail - Quarterly Business Review"]
    assert all(h["resource"]["@odata.type"] == "#microsoft.graph.event" for h in found["hits"])


# -- files (G31–G34) --------------------------------------------------------------------------------------------


async def test_g31_file_search(graph: MockGraph, omar: UserContext) -> None:
    found = await search(graph, omar, ["driveItem", "listItem"], "budget", size=50)
    names = [h["resource"]["name"] for h in found["hits"]]
    assert "FY2027 Budget Draft.xlsx" in names
    assert all(h["resource"]["@odata.type"] == "#microsoft.graph.driveItem" for h in found["hits"])
    only_docx = await search(graph, omar, ["driveItem"], "budget filetype:docx")
    assert only_docx["hits"] and all(h["resource"]["name"].endswith(".docx") for h in only_docx["hits"])


async def test_g32_to_g34_metadata_and_content(graph: MockGraph, omar: UserContext) -> None:
    hit = (await search(graph, omar, ["driveItem"], "Warehouse Expansion Project Plan"))["hits"][0]["resource"]
    path = f"/drives/{hit['parentReference']['driveId']}/items/{hit['id']}"
    item = await graph.get(omar, path)
    assert item["name"] == "Warehouse Expansion - Project Plan.docx"
    assert "tempauth=" in item["@microsoft.graph.downloadUrl"]
    content = await graph.download(omar, f"{path}/content")
    assert content.startswith(b"PK")  # a real .docx is a zip
    assert len(content) == item["size"]
    as_pdf = await graph.download(omar, f"{path}/content", params={"format": "pdf"})
    assert as_pdf.startswith(b"%PDF-")
    await raises(400, graph.get(omar, f"{path}/content"))  # file content comes through download()


# -- chats (G35–G38) --------------------------------------------------------------------------------------------


async def test_g35_chats_with_members_and_preview(graph: MockGraph, omar: UserContext) -> None:
    params = {"$expand": "members,lastMessagePreview", "$top": "50"}
    chats = await graph.get(omar, "/me/chats", params=params)
    assert len(chats["value"]) <= 50
    marketing = next(c for c in chats["value"] if c["topic"] == "Marketing Team")
    assert marketing["chatType"] == "group"
    assert {m["displayName"] for m in marketing["members"]} >= {"Omar Haddad", "Mariam Yousef"}
    assert marketing["lastMessagePreview"]["body"]["contentType"] == "text"
    await raises(400, graph.get(omar, "/me/chats", params={"$top": "51"}))


async def test_g35_members_are_capped_at_25(graph: MockGraph, omar: UserContext) -> None:
    everyone = [p.key for p in graph.democo.people.values()]
    graph.chats["19:big@thread.v2"] = ChatThread("19:big@thread.v2", "group", "Everyone", everyone, graph.now)
    chats = await graph.get(omar, "/me/chats", params={"$expand": "members", "$top": "50"})
    big = next(c for c in chats["value"] if c["id"] == "19:big@thread.v2")
    assert len(big["members"]) == 25


async def test_g36_chat_messages_since_a_time(graph: MockGraph, omar: UserContext) -> None:
    chat = graph.id_for("group:marketing")
    everything = await graph.get(omar, f"/chats/{chat}/messages", params={"$top": "50"})
    times = [m["createdDateTime"] for m in everything["value"]]
    assert times == sorted(times, reverse=True)
    since = times[len(times) // 2]
    newer = await graph.get(
        omar, f"/chats/{chat}/messages",
        params={"$orderby": "lastModifiedDateTime desc", "$filter": f"lastModifiedDateTime gt {since}", "$top": "50"},
    )  # fmt: skip
    assert newer["value"] and all(m["lastModifiedDateTime"] > since for m in newer["value"])
    bad = {"$orderby": "createdDateTime desc", "$filter": f"createdDateTime gt {since}"}
    await raises(400, graph.get(omar, f"/chats/{chat}/messages", params=bad))


async def test_g37_chat_search(graph: MockGraph, omar: UserContext) -> None:
    found = await search(graph, omar, ["chatMessage"], "brochure")
    assert found["hits"]
    assert all(h["resource"]["chatId"] in graph.chats for h in found["hits"])


async def test_g38_send_in_an_existing_chat(graph: MockGraph, omar: UserContext) -> None:
    chat = graph.id_for("group:project")
    body = {"body": {"contentType": "text", "content": "The truck arrives at 4."}}
    posted = await graph.write(omar, "POST", f"/chats/{chat}/messages", body, action_id=new_action())
    assert posted["from"]["user"]["displayName"] == "Omar Haddad"
    latest = await graph.get(omar, f"/chats/{chat}/messages", params={"$top": "1"})
    assert latest["value"][0]["id"] == posted["id"]
    assert graph.outbox[-1]["kind"] == "chat"
    too_long = {"body": {"contentType": "text", "content": "x" * 30_000}}
    await raises(413, graph.write(omar, "POST", f"/chats/{chat}/messages", too_long, action_id=new_action()))
    await raises(404, graph.write(omar, "POST", "/chats/19:nobody@thread.v2/messages", body, action_id=new_action()))


# -- tasks (G39–G42) --------------------------------------------------------------------------------------------


async def test_g39_g40_to_do(graph: MockGraph, omar: UserContext) -> None:
    lists = (await graph.get(omar, "/me/todo/lists"))["value"]
    default = next(t for t in lists if t["wellknownListName"] == "defaultList")
    assert default["displayName"] == "Tasks"
    body = {"title": "Send the racking schedule", "importance": "high",
            "dueDateTime": {"dateTime": "2027-01-28T00:00:00", "timeZone": "Arabian Standard Time"}}  # fmt: skip
    task = await graph.write(omar, "POST", f"/me/todo/lists/{default['id']}/tasks", body, action_id=new_action())
    assert task["status"] == "notStarted"
    assert task["dueDateTime"]["dateTime"].startswith("2027-01-27T20:00:00")
    await raises(
        400, graph.write(omar, "POST", f"/me/todo/lists/{default['id']}/tasks", {"title": " "}, action_id=new_action())
    )


async def test_g41_g42_planner(graph: MockGraph, omar: UserContext) -> None:
    plans = (await graph.get(omar, "/me/planner/plans"))["value"]
    assert [p["title"] for p in plans] == ["Warehouse Expansion"]
    khalid = graph.person("khalid.rahman").id
    assignment = {"@odata.type": "#microsoft.graph.plannerAssignment", "orderHint": " !"}
    body = {"planId": plans[0]["id"], "title": "Order racking", "assignments": {khalid: assignment}}
    task = await graph.write(omar, "POST", "/planner/tasks", body, action_id=new_action())
    assert list(task["assignments"]) == [khalid]
    outsider = graph.person("fatima.alzaabi").id
    body["assignments"] = {outsider: assignment}
    await raises(400, graph.write(omar, "POST", "/planner/tasks", body, action_id=new_action()))
    fatima = graph.user_context("fatima.alzaabi")
    assert (await graph.get(fatima, "/me/planner/plans"))["value"] == []
    await raises(
        403,
        graph.write(fatima, "POST", "/planner/tasks", {"planId": plans[0]["id"], "title": "x"}, action_id=new_action()),
    )


# -- batching and failures (G51) --------------------------------------------------------------------------------


async def test_g51_batch_of_reads(graph: MockGraph, omar: UserContext) -> None:
    body = {"requests": [{"id": "1", "method": "GET", "url": "/me"},
                         {"id": "2", "method": "GET", "url": "/me/messages/AAMkADnothere"}]}  # fmt: skip
    out = (await graph.read_post(omar, "/$batch", body))["responses"]
    by_id = {r["id"]: r for r in out}
    assert by_id["1"]["status"] == 200
    assert by_id["1"]["body"]["displayName"] == "Omar Haddad"
    assert by_id["2"]["status"] == 404
    assert [r["id"] for r in out] == ["2", "1"]  # Graph doesn't promise order; callers must match by id
    many = {"requests": [{"id": str(i), "method": "GET", "url": "/me"} for i in range(21)]}
    await raises(400, graph.read_post(omar, "/$batch", many))


async def test_throttling_can_be_injected(graph: MockGraph, omar: UserContext) -> None:
    graph.inject_failure("/me/mailboxSettings", GraphError(429, "TooManyRequests", "Slow down", retry_after=3))
    body = {"requests": [{"id": "a", "method": "GET", "url": "/me/mailboxSettings"}]}
    (only,) = (await graph.read_post(omar, "/$batch", body))["responses"]
    assert only["status"] == 429
    assert only["headers"]["Retry-After"] == "3"
    assert (await graph.get(omar, "/me/mailboxSettings"))["timeZone"] == "Arabian Standard Time"


async def test_unknown_tenant_or_user_is_refused(graph: MockGraph, omar: UserContext) -> None:
    other_tenant = UserContext(omar.user_id, omar.oid, "00000000-0000-4000-8000-000000000000")
    await raises(401, graph.get(other_tenant, "/me"))
    stranger = UserContext(omar.user_id, str(uuid.uuid4()), omar.tenant_id)
    await raises(401, graph.get(stranger, "/me"))
