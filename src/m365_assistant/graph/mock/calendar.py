"""G18–G30: calendar views and delta, meeting details, free/busy, suggested times, and meeting writes.

A meeting is one shared object. Each participant sees it under their own event ID, and an occurrence of a weekly
series is "{that event ID}_{YYYYMMDD}". Organizers who cancel no longer see the meeting; attendees see it marked
cancelled. Attendees who decline no longer see it.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from urllib.parse import quote

from ..types import GraphError, Json
from .base import (
    NEVER,
    NOT_FOUND,
    UID_PREFIX,
    Call,
    MockBase,
    address_json,
    etag,
    graph_time,
    iso,
    join_url,
    only_fields,
    parse_duration,
    parse_graph_time,
    parse_item_body,
    parse_query_time,
    parse_recipients,
    parse_when,
    preview,
    select,
    to_html,
    to_text,
)
from .state import Attendee, Meeting, Override, short_hash

DAY_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
STEP = timedelta(minutes=30)
_SHOW_AS = {"organizer": "busy", "accepted": "busy", "tentativelyAccepted": "tentative", "declined": "free"}
_DIGIT = {"free": "0", "tentative": "1", "busy": "2"}
_CONFIDENCE = {"free": 100.0, "tentative": 50.0, "busy": 0.0, "unknown": 49.0}
_EVENT_FIELDS = {
    "subject", "body", "start", "end", "location", "attendees", "isOnlineMeeting", "onlineMeetingProvider",
    "transactionId", "allowNewTimeProposals",
}  # fmt: skip
_FIND_FIELDS = {
    "attendees", "locationConstraint", "timeConstraint", "meetingDuration", "maxCandidates", "isOrganizerOptional",
    "returnSuggestionReasons", "minimumAttendeePercentage",
}  # fmt: skip


@dataclass(slots=True)
class Instance:
    """One meeting as it falls on the calendar: a single meeting, or one occurrence of a series."""

    meeting: Meeting
    date_key: str  # "" for a single meeting, YYYYMMDD for an occurrence
    start: datetime
    end: datetime
    subject: str
    cancelled: bool
    kind: str  # singleInstance, occurrence, exception or seriesMaster
    responses: dict[str, str] = field(default_factory=dict)  # this occurrence's own responses, by attendee email


class CalendarMixin(MockBase):
    # -- the model ------------------------------------------------------------------------------------------------

    def role(self, meeting: Meeting, key: str) -> str | None:
        email = self.person(key).email
        if meeting.is_organizer(email):
            return "organizer"
        return "attendee" if meeting.attendee(email) else None

    def occurrences(self, meeting: Meeting) -> list[Instance]:
        if meeting.weekly_until is None:
            return [
                Instance(meeting, "", meeting.start, meeting.end, meeting.subject, meeting.cancelled, "singleInstance")
            ]
        out = []
        for date_key, start, end in meeting.occurrence_dates(meeting.start, meeting.weekly_until + timedelta(days=1)):
            override = meeting.overrides.get(date_key)
            if override is None:
                out.append(Instance(meeting, date_key, start, end, meeting.subject, meeting.cancelled, "occurrence"))
            else:
                out.append(
                    Instance(
                        meeting,
                        date_key,
                        override.start or start,
                        override.end or end,
                        override.subject or meeting.subject,
                        meeting.cancelled or override.cancelled,
                        "exception",
                        dict(override.responses),
                    )
                )
        return out

    def master(self, meeting: Meeting) -> Instance:
        return Instance(meeting, "", meeting.start, meeting.end, meeting.subject, meeting.cancelled, "seriesMaster")

    def response_of(self, instance: Instance, email: str) -> str:
        if instance.meeting.is_organizer(email):
            return "organizer"
        attendee = instance.meeting.attendee(email)
        if attendee is None:
            return "none"
        return instance.responses.get(email.lower()) or attendee.response

    def visible(self, instance: Instance, key: str) -> bool:
        role = self.role(instance.meeting, key)
        if role == "organizer":
            return not instance.cancelled
        return role == "attendee" and self.response_of(instance, self.person(key).email) != "declined"

    def window(self, key: str, start: datetime, end: datetime) -> list[Instance]:
        """The instances on someone's calendar that overlap [start, end)."""
        out = [
            instance
            for meeting in self.meetings.values()
            if self.role(meeting, key)
            for instance in self.occurrences(meeting)
            if instance.start < end and instance.end > start and self.visible(instance, key)
        ]
        out.sort(key=lambda i: (i.start, i.meeting.uid))
        return out

    def status_for(self, instance: Instance, key: str) -> str:
        """free, tentative or busy, as free/busy shows it. Unanswered invitations count as tentative."""
        if instance.cancelled:
            return "free"
        return _SHOW_AS.get(self.response_of(instance, self.person(key).email), "tentative")

    def busy_periods(self, key: str, start: datetime, end: datetime) -> list[tuple[datetime, datetime, str]]:
        periods = [(i.start, i.end, self.status_for(i, key)) for i in self.window(key, start, end)]
        return [p for p in periods if p[2] != "free"]

    def resolve_event(self, key: str, event_id: str) -> tuple[Meeting, str | None]:
        """The meeting behind one of the user's event IDs, and the occurrence's date key if it names one."""
        base, _, date_key = event_id.partition("_")
        owner_uid = self.event_ids.get(base)
        if owner_uid is None or owner_uid[0] != key:
            raise GraphError(404, "ErrorItemNotFound", NOT_FOUND)
        meeting = self.meetings[owner_uid[1]]
        if date_key:
            instance = next((i for i in self.occurrences(meeting) if i.date_key == date_key), None)
        else:
            instance = self.master(meeting) if meeting.weekly_until else self.occurrences(meeting)[0]
        if instance is None or not self.visible(instance, key):
            raise GraphError(404, "ErrorItemNotFound", NOT_FOUND)
        return meeting, date_key or None

    def instance_for(self, meeting: Meeting, date_key: str) -> Instance:
        for instance in self.occurrences(meeting):
            if instance.date_key == date_key:
                return instance
        raise GraphError(404, "ErrorItemNotFound", NOT_FOUND)

    def ical_uid(self, meeting: Meeting, date_key: str) -> str:
        """iCalUId differs for each occurrence (the date is part of it); uid is the same across a series."""
        if not date_key:
            return meeting.uid
        day = datetime.strptime(date_key, "%Y%m%d")  # only the calendar date is used
        return meeting.uid[:32] + f"{day.year:04X}{day.month:02X}{day.day:02X}" + meeting.uid[40:]

    # -- shapes ---------------------------------------------------------------------------------------------------

    def event_json(self, key: str, meeting: Meeting, date_key: str | None, call: Call | None) -> Json:
        tz = call.time_zone if call else "UTC"
        person = self.person(key)
        base_id = self.event_id(key, meeting.uid)
        if date_key is None and meeting.weekly_until is not None:
            instance, event_id = self.master(meeting), base_id
        else:
            instance = self.instance_for(meeting, date_key or "")
            event_id = f"{base_id}_{date_key}" if date_key else base_id
        organizer = meeting.is_organizer(person.email)
        attendee = meeting.attendee(person.email)
        if organizer or attendee is None:
            status: Json = {"response": "organizer", "time": NEVER}
        else:
            responded = iso(attendee.response_time) if attendee.response_time else NEVER
            status = {"response": self.response_of(instance, person.email), "time": responded}
        subject = instance.subject
        if instance.cancelled and not organizer:
            subject = "Canceled: " + subject
        content_type, content = self._event_body(meeting, call.text_bodies if call else False)
        location = (
            {"displayName": meeting.location, "locationType": "default", "uniqueId": meeting.location,
             "uniqueIdType": "private"}
            if meeting.location
            else {"displayName": "", "locationType": "default", "uniqueIdType": "unknown"}
        )  # fmt: skip
        tag = etag(meeting.uid, str(meeting.version), date_key or "")
        out: Json = {
            "@odata.etag": tag,
            "id": event_id,
            "createdDateTime": iso(meeting.created),
            "lastModifiedDateTime": iso(meeting.modified),
            "changeKey": tag[3:-1],
            "categories": [],
            "transactionId": meeting.transaction_id if organizer else None,
            "originalStartTimeZone": self.democo.windows_time_zone,
            "originalEndTimeZone": self.democo.windows_time_zone,
            "iCalUId": self.ical_uid(meeting, instance.date_key if instance.kind != "seriesMaster" else ""),
            "uid": meeting.uid,
            "reminderMinutesBeforeStart": 15,
            "isReminderOn": True,
            "hasAttachments": False,
            "subject": subject,
            "bodyPreview": preview(content if content_type == "text" else to_text(content)),
            "importance": "normal",
            "sensitivity": "normal",
            "isAllDay": False,
            "isCancelled": instance.cancelled,
            "isOrganizer": organizer,
            "responseRequested": True,
            "seriesMasterId": base_id if instance.kind in {"occurrence", "exception"} else None,
            "showAs": "free" if instance.cancelled else _SHOW_AS.get(status["response"], "tentative"),
            "type": instance.kind,
            "webLink": "https://outlook.office.example/owa/?itemid="
            + quote(event_id, safe="")
            + "&exvsurl=1&path=/calendar/item",
            "onlineMeetingUrl": None,
            "isOnlineMeeting": meeting.online,
            "onlineMeetingProvider": "teamsForBusiness" if meeting.online else "unknown",
            "allowNewTimeProposals": meeting.allow_new_time_proposals,
            "occurrenceId": (
                f"OID.{base_id}.{instance.date_key[:4]}-{instance.date_key[4:6]}-{instance.date_key[6:]}"
                if instance.kind in {"occurrence", "exception"}
                else None
            ),
            "isDraft": False,
            "hideAttendees": False,
            "responseStatus": status,
            "body": {"contentType": content_type, "content": content},
            "start": graph_time(instance.start, tz),
            "end": graph_time(instance.end, tz),
            "location": location,
            "locations": [location] if meeting.location else [],
            "recurrence": self._recurrence(meeting) if instance.kind == "seriesMaster" else None,
            "attendees": [
                {
                    "type": a.type,
                    "status": {
                        "response": instance.responses.get(a.email.lower()) or a.response,
                        "time": iso(a.response_time) if a.response_time else NEVER,
                    },
                    "emailAddress": {"name": a.name, "address": a.email},
                }
                for a in meeting.attendees
            ],
            "organizer": address_json(meeting.organizer),
            "onlineMeeting": {"joinUrl": meeting.join_url} if meeting.join_url else None,
        }
        return select(out, call.select if call else None)

    def _event_body(self, meeting: Meeting, wants_text: bool) -> tuple[str, str]:
        join = meeting.join_url
        if meeting.body_type == "text":
            text = meeting.body
            if join:
                text += f"\n\n________________________________________\nMicrosoft Teams meeting\nJoin: {join}"
            return ("text", text) if wants_text else ("html", to_html(text, meeting.lang))
        markup = meeting.body
        if join:
            link = f'<div><a href="{join}">Join the meeting now</a></div>'
            markup = markup.replace("</body>", link + "</body>") if "</body>" in markup else markup + link
        return ("text", to_text(markup)) if wants_text else ("html", markup)

    def _recurrence(self, meeting: Meeting) -> Json:
        local = meeting.start.astimezone(self.local_zone)
        until = (meeting.weekly_until or meeting.start).astimezone(self.local_zone)
        return {
            "pattern": {
                "type": "weekly",
                "interval": 1,
                "month": 0,
                "dayOfMonth": 0,
                "daysOfWeek": [DAY_NAMES[local.weekday()]],
                "firstDayOfWeek": "sunday",
                "index": "first",
            },
            "range": {
                "type": "endDate",
                "startDate": local.date().isoformat(),
                "endDate": until.date().isoformat(),
                "recurrenceTimeZone": self.democo.windows_time_zone,
                "numberOfOccurrences": 0,
            },
        }

    # -- reads ----------------------------------------------------------------------------------------------------

    @staticmethod
    def _query_window(call: Call) -> tuple[datetime, datetime]:
        start = parse_query_time(call.params.get("startDateTime"), "startDateTime")
        end = parse_query_time(call.params.get("endDateTime"), "endDateTime")
        if end <= start:
            raise GraphError(400, "ErrorInvalidParameter", "endDateTime must be after startDateTime.")
        return start, end

    # G18
    def calendar_view(self, call: Call) -> Json:
        start, end = self._query_window(call)
        if "$filter" in call.params:
            raise GraphError(400, "BadRequest", "Mock: calendarView is filtered by its time window, not $filter.")
        instances = self.window(call.me.key, start, end)
        if "$orderby" in call.params:
            prop, _, direction = call.params["$orderby"].strip().partition(" ")
            if prop.lower() not in {"start/datetime", "end/datetime"}:
                raise GraphError(400, "BadRequest", "Mock: calendarView sorts by start/dateTime or end/dateTime.")
            by_start = prop.lower().startswith("start")
            instances.sort(key=lambda i: i.start if by_start else i.end, reverse=direction.strip().lower() == "desc")
        items = [self.event_json(call.me.key, i.meeting, i.date_key or None, call) for i in instances]
        page = self.page(call, items, default_top=10, max_top=1000, style="skip")
        return {"@odata.context": self.context(f"users('{call.me.id}')/calendarView"), **page}

    # G19
    def calendar_delta(self, call: Call) -> Json:
        key, params = call.me.key, call.params
        if {"$select", "$filter", "$orderby", "$expand", "$search", "$top"} & params.keys():
            raise GraphError(
                400, "BadRequest", "Mock: calendarView delta takes its time window and Prefer: odata.maxpagesize only."
            )  # fmt: skip
        since: int | None
        if "$deltatoken" in params:
            token = self.decode_token(params["$deltatoken"])
            window, since, upto, offset = token.get("w"), token.get("s"), len(self.changes), 0
        elif "$skiptoken" in params:
            token = self.decode_token(params["$skiptoken"])
            window, since, upto, offset = token.get("w"), token.get("from"), token.get("to"), token.get("o")
        else:
            start, end = self._query_window(call)
            token, window, since, upto, offset = {"k": "cal"}, [iso(start), iso(end)], None, len(self.changes), 0
        if token.get("k") != "cal" or not isinstance(window, list) or not isinstance(upto, int):
            raise GraphError(400, "BadRequest", "The paging or delta token isn't valid for this request.")
        start, end = parse_when(window[0], "start"), parse_when(window[1], "end")
        entries: list[Json] = []
        if since is None:
            entries = [self.event_json(key, i.meeting, i.date_key or None, call) for i in self.window(key, start, end)]
        else:
            for uid in dict.fromkeys(c.ref for c in self.changes[since:upto] if c.owner == key and c.kind == "meeting"):
                meeting = self.meetings[uid]
                base_id = self.event_id(key, uid)
                for instance in self.occurrences(meeting):
                    event_id = f"{base_id}_{instance.date_key}" if instance.date_key else base_id
                    inside = instance.start < end and instance.end > start
                    if inside and self.visible(instance, key):
                        entries.append(self.event_json(key, meeting, instance.date_key or None, call))
                    else:
                        entries.append(
                            {"@odata.type": "#microsoft.graph.event", "id": event_id, "@removed": {"reason": "deleted"}}
                        )
        size = call.top(10, 1000)
        out: Json = {"@odata.context": self.context("Collection(event)"), "value": entries[offset : offset + size]}
        if offset + size < len(entries):
            state = {"k": "cal", "w": window, "from": since, "to": upto, "o": offset + size}
            out["@odata.nextLink"] = self.link(call.path, {"$skiptoken": self.encode_token(state)})
        else:
            out["@odata.deltaLink"] = self.link(
                call.path, {"$deltatoken": self.encode_token({"k": "cal", "w": window, "s": upto})}
            )
        return out

    # G20
    def get_event(self, call: Call) -> Json:
        meeting, date_key = self.resolve_event(call.me.key, call.ids["id"])
        context = self.context(f"users('{call.me.id}')/events/$entity")
        return {"@odata.context": context, **self.event_json(call.me.key, meeting, date_key, call)}

    # G22
    def list_instances(self, call: Call) -> Json:
        meeting, date_key = self.resolve_event(call.me.key, call.ids["id"])
        if date_key is not None:
            raise GraphError(400, "ErrorInvalidRequest", "Mock: list instances from the series master's ID.")
        start, end = self._query_window(call)
        key = call.me.key
        instances = [i for i in self.occurrences(meeting) if i.start < end and i.end > start and self.visible(i, key)]
        items = [self.event_json(key, meeting, i.date_key or None, call) for i in instances]
        page = self.page(call, items, default_top=10, max_top=1000, style="skip")
        return {"@odata.context": self.context(f"users('{call.me.id}')/events('{call.ids['id']}')/instances"), **page}

    # G23
    def get_schedule(self, call: Call) -> Json:
        body = only_fields(call.body, {"schedules", "startTime", "endTime", "availabilityViewInterval"}, "getSchedule")
        schedules = body.get("schedules")
        if not isinstance(schedules, list) or not schedules or not all(isinstance(s, str) for s in schedules):
            raise GraphError(400, "ErrorInvalidRequest", "schedules must list at least one email address.")
        if len(schedules) > 20:
            raise GraphError(400, "ErrorInvalidRequest", "Mock: getSchedule takes up to 20 schedules per call.")
        start, end = (
            parse_graph_time(body.get("startTime"), "startTime"),
            parse_graph_time(body.get("endTime"), "endTime"),
        )
        if end <= start or end - start > timedelta(days=62):
            raise GraphError(400, "ErrorInvalidParameter", "The time window must be positive and at most 62 days.")
        interval = body.get("availabilityViewInterval", 30)
        if not isinstance(interval, int) or not 5 <= interval <= 1440:
            raise GraphError(400, "ErrorInvalidParameter", "availabilityViewInterval must be 5 to 1440 minutes.")
        tz = call.time_zone
        values = []
        for address in schedules:
            person = self.democo.person_by_email(address)
            if person is None or not person.internal:
                values.append(
                    {
                        "scheduleId": address,
                        "availabilityView": "",
                        "scheduleItems": [],
                        "error": {
                            "message": "Mock: free/busy is only available for people in your organization.",
                            "responseCode": "ErrorMailRecipientNotFound",
                        },
                    }
                )
                continue
            own = person.key == call.me.key
            instances = [(i, self.status_for(i, person.key)) for i in self.window(person.key, start, end)]
            instances = [(i, s) for i, s in instances if s != "free"]
            view, slot = "", start
            while slot < end:
                slot_end = min(slot + timedelta(minutes=interval), end)
                view += max((_DIGIT[s] for i, s in instances if i.start < slot_end and i.end > slot), default="0")
                slot = slot_end
            items = []
            for instance, status in instances:
                item: Json = {
                    "isPrivate": False,
                    "status": status,
                    "isMeeting": True,
                    "isRecurring": instance.kind != "singleInstance",
                    "isException": instance.kind == "exception",
                    "isReminderSet": True,
                    "start": graph_time(instance.start, tz),
                    "end": graph_time(instance.end, tz),
                }
                if own:  # colleagues' calendars share free/busy only, which is Exchange's default
                    item = {**item, "subject": instance.subject, "location": instance.meeting.location}
                items.append(item)
            values.append(
                {
                    "scheduleId": address,
                    "availabilityView": view,
                    "scheduleItems": items,
                    "workingHours": self.working_hours(),
                }
            )
        return {"@odata.context": self.context("Collection(microsoft.graph.scheduleInformation)"), "value": values}

    # G24
    def find_meeting_times(self, call: Call) -> Json:
        body = only_fields(call.body, _FIND_FIELDS, "findMeetingTimes")
        me = call.me
        attendees: list[tuple[str, str]] = []
        for item in body.get("attendees") or []:
            if not isinstance(item, dict):
                raise GraphError(400, "ErrorInvalidRequest", "Each attendee needs type and emailAddress.")
            address = parse_recipients([{"emailAddress": item.get("emailAddress")}], "attendees")[0][1]
            kind = item.get("type", "required")
            if kind not in {"required", "optional"}:
                raise GraphError(400, "ErrorInvalidRequest", "Attendee type must be required or optional.")
            attendees.append((kind, address))
        duration = parse_duration(body.get("meetingDuration") or "PT30M")
        constraint = only_fields(body.get("timeConstraint"), {"activityDomain", "timeSlots"}, "timeConstraint")
        domain = constraint.get("activityDomain", "work")
        if domain not in {"work", "personal", "unrestricted", "unknown"}:
            raise GraphError(400, "ErrorInvalidRequest", "activityDomain must be work, personal or unrestricted.")
        slots = [
            (parse_graph_time(s.get("start"), "timeSlots.start"), parse_graph_time(s.get("end"), "timeSlots.end"))
            for s in constraint.get("timeSlots") or []
            if isinstance(s, dict)
        ] or [(self.now, self.now + timedelta(days=2))]
        max_candidates = body.get("maxCandidates", 20)
        if not isinstance(max_candidates, int) or max_candidates < 1:
            raise GraphError(400, "ErrorInvalidRequest", "maxCandidates must be a positive whole number.")
        minimum = float(body.get("minimumAttendeePercentage", 50))
        organizer_optional = body.get("isOrganizerOptional", False) is True
        reasons = body.get("returnSuggestionReasons", False) is True
        locations = self._suggested_locations(body.get("locationConstraint"))
        first, last = min(s for s, _ in slots), max(e for _, e in slots)
        periods = {me.email.lower(): self.busy_periods(me.key, first, last)}
        for _, address in attendees:
            person = self.democo.person_by_email(address)
            if person and person.internal:
                periods[address.lower()] = self.busy_periods(person.key, first, last)

        def availability(address: str, start: datetime, end: datetime) -> str:
            if address.lower() not in periods:
                return "unknown"
            statuses = {s for a, b, s in periods[address.lower()] if a < end and b > start}
            return "busy" if "busy" in statuses else "tentative" if "tentative" in statuses else "free"

        suggestions: list[tuple[float, datetime, Json]] = []
        organizer_free_somewhere = False
        for slot_start, slot_end in slots:
            moment = self._next_step(max(slot_start, self.now))
            while moment + duration <= slot_end:
                end = moment + duration
                if domain == "work" and not self.in_working_hours(moment, end):
                    moment += STEP
                    continue
                organizer = availability(me.email, moment, end)
                if organizer == "busy" and not organizer_optional:
                    moment += STEP
                    continue
                organizer_free_somewhere = True
                found = [(kind, address, availability(address, moment, end)) for kind, address in attendees]
                confidence = sum(_CONFIDENCE[a] for _, _, a in found) / len(found) if found else 100.0
                if confidence >= minimum:
                    everyone = all(a == "free" for _, _, a in found)
                    reason = (
                        "Suggested because it is one of the nearest times when all attendees are available."
                        if everyone
                        else "Suggested because it is one of the nearest times when most attendees are available."
                    )
                    suggestion: Json = {
                        "confidence": confidence,
                        "organizerAvailability": organizer,
                        "suggestionReason": reason if reasons else "",
                        "meetingTimeSlot": {
                            "start": graph_time(moment, call.time_zone),
                            "end": graph_time(end, call.time_zone),
                        },
                        "attendeeAvailability": [
                            {"attendee": {"type": kind, "emailAddress": {"address": address}}, "availability": a}
                            for kind, address, a in found
                        ],
                        "locations": locations,
                    }
                    suggestions.append((confidence, moment, suggestion))
                moment += STEP
        suggestions.sort(key=lambda s: (-s[0], s[1]))
        chosen = [s[2] for s in suggestions[:max_candidates]]
        empty = ""
        if not chosen:
            empty = "AttendeesUnavailable" if organizer_free_somewhere else "OrganizerUnavailable"
        return {
            "@odata.context": self.context("microsoft.graph.meetingTimeSuggestionsResult"),
            "emptySuggestionsReason": empty,
            "meetingTimeSuggestions": chosen,
        }

    def _next_step(self, moment: datetime) -> datetime:
        floor = moment.replace(minute=0, second=0, microsecond=0)
        while floor < moment:
            floor += STEP
        return floor

    @staticmethod
    def _suggested_locations(value: object) -> list[Json]:
        constraint = only_fields(value, {"isRequired", "suggestLocation", "locations"}, "locationConstraint")
        out = []
        for location in constraint.get("locations") or []:
            name = location.get("displayName") if isinstance(location, dict) else None
            if isinstance(name, str) and name:
                out.append({"displayName": name, "locationEmailAddress": "", "address": {}})
        return out

    # -- writes (G25–G30) -----------------------------------------------------------------------------------------

    def _attendees(self, value: object, *, organizer: str) -> list[Attendee]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise GraphError(400, "ErrorInvalidRequest", "attendees must be a list.")
        out: list[Attendee] = []
        for item in value:
            if not isinstance(item, dict):
                raise GraphError(400, "ErrorInvalidRequest", "Each attendee needs type and emailAddress.")
            name, email = parse_recipients([{"emailAddress": item.get("emailAddress")}], "attendees")[0]
            kind = item.get("type", "required")
            if kind not in {"required", "optional"}:
                raise GraphError(400, "ErrorInvalidRequest", "Attendee type must be required or optional.")
            if email.lower() != organizer.lower() and all(a.email.lower() != email.lower() for a in out):
                out.append(Attendee(name, email, kind, "none"))
        return out

    @staticmethod
    def _location(value: object) -> str:
        if value is None:
            return ""
        location = only_fields(value, {"displayName"}, "location")
        name = location.get("displayName", "")
        if not isinstance(name, str):
            raise GraphError(400, "ErrorInvalidRequest", "location.displayName must be a string.")
        return name

    def participants(self, meeting: Meeting) -> list[str]:
        """DemoCo people with a calendar who are in the meeting."""
        keys: list[str] = []
        for email in [meeting.organizer[1], *(a.email for a in meeting.attendees)]:
            key = self.mailbox_key(email)
            if key and key not in keys:
                keys.append(key)
        return keys

    def _touch(self, meeting: Meeting, *, also: list[str] | None = None, bump: bool = True) -> None:
        if bump:
            meeting.version += 1
            meeting.modified = self.now
        for key in dict.fromkeys([*self.participants(meeting), *(also or [])]):
            self.event_id(key, meeting.uid)
            self.changed(key, "meeting", meeting.uid)

    def _notice(self, kind: str, meeting: Meeting, sender: str, recipients: list[str], **extra: object) -> None:
        self.outbox.append(
            {"kind": kind, "from": sender, "to": recipients, "subject": meeting.subject, "sent": iso(self.now), **extra}
        )

    # G25
    def create_event(self, call: Call) -> Json:
        me = call.me
        if isinstance(call.body, dict) and "recurrence" in call.body:
            raise GraphError(400, "BadRequest", "Mock: the pilot doesn't create recurring meetings.")
        body = only_fields(call.body, _EVENT_FIELDS, "a new meeting")
        transaction = body.get("transactionId")
        if transaction is not None:
            if not isinstance(transaction, str) or not transaction:
                raise GraphError(400, "ErrorInvalidRequest", "transactionId must be a non-empty string.")
            for existing in self.meetings.values():
                if existing.transaction_id == transaction and existing.is_organizer(me.email):
                    return self.event_json(me.key, existing, None, call)  # a retried create returns the first one
        start, end = parse_graph_time(body.get("start"), "start"), parse_graph_time(body.get("end"), "end")
        if end <= start:
            raise GraphError(400, "ErrorInvalidRequest", "The meeting must end after it starts.")
        online = body.get("isOnlineMeeting", False) is True
        provider = body.get("onlineMeetingProvider", "teamsForBusiness" if online else "unknown")
        if provider not in {"teamsForBusiness", "unknown"}:
            raise GraphError(400, "ErrorInvalidRequest", "Mock: Teams is the only online meeting provider.")
        content, content_type = parse_item_body(body.get("body"), "body")
        ref, now = self.next_ref(), self.tick()
        join = join_url(ref) if online and provider == "teamsForBusiness" else None
        meeting = Meeting(
            UID_PREFIX + short_hash("uid", ref, length=32).upper(), (me.name, me.email),
            self._attendees(body.get("attendees"), organizer=me.email), str(body.get("subject") or ""), content,
            content_type, start, end, self._location(body.get("location")), online, join, now, now,
            allow_new_time_proposals=body.get("allowNewTimeProposals", True) is not False,
            transaction_id=transaction, source=ref,
        )  # fmt: skip
        self.meetings[meeting.uid] = meeting
        self._touch(meeting, bump=False)
        self._notice("meeting-invite", meeting, me.email, [a.email for a in meeting.attendees])
        return self.event_json(me.key, meeting, None, call)

    def _organizer_only(self, meeting: Meeting, email: str, verb: str) -> None:
        if not meeting.is_organizer(email):
            message = f"Mock: only the organizer can {verb} this meeting. Attendees respond instead."
            raise GraphError(403, "ErrorAccessDenied", message)

    # G26
    def update_event(self, call: Call) -> Json:
        me = call.me
        meeting, date_key = self.resolve_event(me.key, call.ids["id"])
        self._organizer_only(meeting, me.email, "change")
        allowed = (
            {"subject", "start", "end"} if date_key else _EVENT_FIELDS - {"transactionId", "onlineMeetingProvider"}
        )
        body = only_fields(call.body, allowed, "an occurrence update" if date_key else "a meeting update")
        if not body:
            raise GraphError(400, "BadRequest", "Mock: the update is empty.")
        removed: list[str] = []
        if date_key:
            instance = self.instance_for(meeting, date_key)
            override = meeting.overrides.setdefault(date_key, Override())
            if "start" in body or "end" in body:
                start = parse_graph_time(body["start"], "start") if "start" in body else instance.start
                end = parse_graph_time(body["end"], "end") if "end" in body else instance.end
                if end <= start:
                    raise GraphError(400, "ErrorInvalidRequest", "The meeting must end after it starts.")
                override.start, override.end = start, end
                override.responses = {a.email.lower(): "none" for a in meeting.attendees}  # a new time asks again
            if "subject" in body:
                override.subject = str(body["subject"] or "")
        else:
            if "start" in body or "end" in body:
                start = parse_graph_time(body["start"], "start") if "start" in body else meeting.start
                end = parse_graph_time(body["end"], "end") if "end" in body else meeting.end
                if end <= start:
                    raise GraphError(400, "ErrorInvalidRequest", "The meeting must end after it starts.")
                if meeting.weekly_until is not None:  # moving a series drops its exceptions, as Outlook does
                    meeting.weekly_until += start - meeting.start
                    meeting.overrides.clear()
                meeting.start, meeting.end = start, end
                for attendee in meeting.attendees:
                    attendee.response, attendee.response_time = "none", None
            if "subject" in body:
                meeting.subject = str(body["subject"] or "")
            if "body" in body:
                meeting.body, meeting.body_type = parse_item_body(body["body"], "body")
            if "location" in body:
                meeting.location = self._location(body["location"])
            if "allowNewTimeProposals" in body:
                meeting.allow_new_time_proposals = body["allowNewTimeProposals"] is not False
            if "isOnlineMeeting" in body:
                meeting.online = body["isOnlineMeeting"] is True
                if meeting.online and meeting.join_url is None:
                    meeting.join_url = join_url(meeting.uid)
            if "attendees" in body:
                wanted = self._attendees(body["attendees"], organizer=me.email)
                current = {a.email.lower(): a for a in meeting.attendees}
                kept = {a.email.lower() for a in wanted}
                removed = [k for e in current if e not in kept and (k := self.mailbox_key(e))]
                meeting.attendees = [
                    replace(current[a.email.lower()], type=a.type) if a.email.lower() in current else a for a in wanted
                ]
        self.tick()
        self._touch(meeting, also=removed)
        self._notice("meeting-update", meeting, me.email, [a.email for a in meeting.attendees], occurrence=date_key)
        return self.event_json(me.key, meeting, date_key, call)

    # G27
    def cancel_event(self, call: Call) -> Json:
        me = call.me
        meeting, date_key = self.resolve_event(me.key, call.ids["id"])
        self._organizer_only(meeting, me.email, "cancel")
        body = only_fields(call.body, {"comment"}, "cancel")
        if date_key:
            meeting.overrides.setdefault(date_key, Override()).cancelled = True
        else:
            meeting.cancelled = True
        self.tick()
        self._touch(meeting)
        recipients = [a.email for a in meeting.attendees]
        self._notice(
            "meeting-cancel", meeting, me.email, recipients, occurrence=date_key, comment=body.get("comment", "")
        )
        return {}

    # G28, G29 and G30
    def accept_event(self, call: Call) -> Json:
        return self._respond(call, "accepted")

    def tentatively_accept_event(self, call: Call) -> Json:
        return self._respond(call, "tentativelyAccepted")

    def decline_event(self, call: Call) -> Json:
        return self._respond(call, "declined")

    def _respond(self, call: Call, response: str) -> Json:
        me = call.me
        meeting, date_key = self.resolve_event(me.key, call.ids["id"])
        if meeting.is_organizer(me.email):
            raise GraphError(400, "ErrorInvalidRequest", "Mock: you can't respond to a meeting you organized.")
        allowed = {"comment", "sendResponse"} | ({"proposedNewTime"} if response != "accepted" else set())
        body = only_fields(call.body, allowed, "a meeting response")
        instance = self.instance_for(meeting, date_key) if date_key else self.master(meeting)
        if instance.cancelled:
            raise GraphError(
                400, "ErrorInvalidRequest", "Mock: this meeting was cancelled, so there's nothing to answer."
            )
        send = body.get("sendResponse", True)
        if not isinstance(send, bool):
            raise GraphError(400, "ErrorInvalidRequest", "sendResponse must be true or false.")
        proposal = None
        if "proposedNewTime" in body:
            if not meeting.allow_new_time_proposals:
                raise GraphError(
                    400, "ErrorInvalidRequest", "Mock: the organizer doesn't allow new time proposals here."
                )
            if not send:
                raise GraphError(400, "ErrorInvalidRequest", "A proposed new time needs sendResponse to be true.")
            proposed = only_fields(body["proposedNewTime"], {"start", "end"}, "proposedNewTime")
            start = parse_graph_time(proposed.get("start"), "proposedNewTime.start")
            end = parse_graph_time(proposed.get("end"), "proposedNewTime.end")
            if end <= start:
                raise GraphError(400, "ErrorInvalidRequest", "The proposed time must end after it starts.")
            proposal = [iso(start), iso(end)]
        now = self.tick()
        attendee = meeting.attendee(me.email)
        if attendee is None:  # resolve_event already checked; kept for type narrowing
            raise GraphError(404, "ErrorItemNotFound", NOT_FOUND)
        if date_key:
            meeting.overrides.setdefault(date_key, Override()).responses[me.email.lower()] = response
        else:
            attendee.response, attendee.response_time = response, now
            for override in meeting.overrides.values():
                override.responses.pop(me.email.lower(), None)
        self._touch(meeting)
        if send:
            self._notice(
                "meeting-response", meeting, me.email, [meeting.organizer[1]], response=response,
                occurrence=date_key, comment=body.get("comment", ""), proposedNewTime=proposal,
            )  # fmt: skip
        return {}
