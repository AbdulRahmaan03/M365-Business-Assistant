"""G18, G19 and G20: meetings in a date range, calendar changes for precompute, and one meeting in full.

Times are asked for in UTC (`Prefer: outlook.timezone="UTC"`) and returned as aware UTC datetimes; the bot shows
them in the user's mailbox time zone. Subjects, bodies and locations are untrusted content.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .paging import get_all, graph_datetime, segment, utc_param
from .records import Address, address, removed, text
from .types import GraphApi, GraphError, Json, UserContext

EVENT_FIELDS = (
    "id,subject,start,end,isAllDay,isCancelled,isOnlineMeeting,organizer,attendees,location,onlineMeeting,"
    "webLink,responseStatus,type,seriesMasterId,bodyPreview,showAs,sensitivity,originalStartTimeZone"
)
UTC_TIMES = 'outlook.timezone="UTC"'
MAX_RANGE = timedelta(days=62)


@dataclass(frozen=True, slots=True)
class Attendee:
    address: Address
    type: str  # required, optional or resource
    response: str  # none, accepted, tentativelyAccepted, declined, notResponded, organizer


@dataclass(frozen=True, slots=True)
class Meeting:
    id: str
    subject: str
    start: datetime | None
    end: datetime | None
    is_all_day: bool
    is_cancelled: bool
    organizer: Address | None
    attendees: tuple[Attendee, ...]
    location: str
    join_url: str
    web_link: str
    my_response: str
    type: str  # singleInstance, occurrence, exception or seriesMaster
    series_master_id: str
    preview: str
    show_as: str
    is_private: bool
    zone: str = ""  # the time zone it was created in (Windows name): an all-day event's days are in this zone
    body: str = ""  # only from get_meeting (G20), as plain text


@dataclass(frozen=True, slots=True)
class CalendarChanges:
    meetings: list[Meeting]
    removed_ids: list[str]
    delta_link: str | None  # keep it for next time; None means start again next time


def meeting(item: Json, *, with_body: bool = False) -> Meeting:
    location = item.get("location") or {}
    online = item.get("onlineMeeting") or {}
    response = item.get("responseStatus") or {}
    body = item.get("body") or {}
    if with_body and isinstance(body, dict) and str(body.get("contentType", "text")).lower() != "text":
        raise GraphError(502, "UnexpectedBody", "Graph returned an HTML body although plain text was asked for.")
    attendees = []
    for entry in item.get("attendees") or []:
        who = address(entry)
        if who is not None:
            status = entry.get("status") or {}
            attendees.append(Attendee(who, text(entry, "type"), text(status, "response") if status else ""))
    return Meeting(
        id=text(item, "id"),
        subject=text(item, "subject"),
        start=graph_datetime(item.get("start")),
        end=graph_datetime(item.get("end")),
        is_all_day=item.get("isAllDay") is True,
        is_cancelled=item.get("isCancelled") is True,
        organizer=address(item.get("organizer")),
        attendees=tuple(attendees),
        location=text(location, "displayName") if isinstance(location, dict) else "",
        join_url=text(online, "joinUrl") if isinstance(online, dict) else "",
        web_link=text(item, "webLink"),
        my_response=text(response, "response") if isinstance(response, dict) else "",
        type=text(item, "type"),
        series_master_id=text(item, "seriesMasterId"),
        preview=text(item, "bodyPreview"),
        show_as=text(item, "showAs"),
        is_private=text(item, "sensitivity").lower() in {"private", "confidential"},
        zone=text(item, "originalStartTimeZone"),
        body=text(body, "content") if with_body and isinstance(body, dict) else "",
    )


def _window(start: datetime, end: datetime) -> dict[str, str]:
    if end <= start:
        raise GraphError(400, "BadRequest", "The end of the range must be after its start.")
    if end - start > MAX_RANGE:
        raise GraphError(400, "BadRequest", "Ask for at most 62 days of calendar at a time.")
    return {"startDateTime": utc_param(start), "endDateTime": utc_param(end)}


# G18
async def calendar_view(graph: GraphApi, user: UserContext, start: datetime, end: datetime) -> list[Meeting]:
    """Every meeting overlapping [start, end), with recurring meetings expanded, in start order."""
    params = {**_window(start, end), "$select": EVENT_FIELDS, "$orderby": "start/dateTime", "$top": "50"}
    items, _ = await get_all(graph, user, "/me/calendarView", params=params, headers={"Prefer": UTC_TIMES})
    meetings = [meeting(i) for i in items]
    meetings.sort(key=lambda m: (m.start is None, m.start or datetime.min.replace(tzinfo=start.tzinfo)))
    return meetings


# G19
async def calendar_changes(
    graph: GraphApi,
    user: UserContext,
    *,
    delta_link: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
) -> CalendarChanges:
    """Changes in a window since `delta_link`. Without one, `start` and `end` set the window and every meeting
    in it is returned, with a delta link for next time. A delta link keeps its window."""
    headers = {"Prefer": f"{UTC_TIMES}, odata.maxpagesize=50"}
    if delta_link:
        items, next_delta = await get_all(graph, user, delta_link, headers=headers)
    elif start is not None and end is not None:
        items, next_delta = await get_all(
            graph, user, "/me/calendarView/delta", params=_window(start, end), headers=headers
        )
    else:
        raise GraphError(400, "BadRequest", "Calendar changes need a delta link, or a start and an end.")
    return CalendarChanges(
        [meeting(i) for i in items if not removed(i)], [text(i, "id") for i in items if removed(i)], next_delta
    )


# G20
async def get_meeting(graph: GraphApi, user: UserContext, event_id: str) -> Meeting:
    """One meeting with its attendees, join link and body as plain text."""
    item = await graph.get(
        user,
        f"/me/events/{segment(event_id)}",
        params={"$select": f"{EVENT_FIELDS},body"},
        headers={"Prefer": f'{UTC_TIMES}, outlook.body-content-type="text"'},
    )
    return meeting(item, with_body=True)
