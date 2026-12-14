"""G6, G21, G31 and G37: POST /search/query over mail, meetings, files and chat messages.

Results are trimmed to what the user can open. Message hits come newest first; with enableTopResults the three most
relevant come first. Files and meetings come by relevance. KQL support is the subset in kql.py.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from ..types import GraphError, Json
from . import kql
from .base import Call, address_json, iso, only_fields, preview, select, to_text
from .calendar import CalendarMixin
from .chats import ChatsMixin
from .files import FilesMixin
from .mail import MailMixin

_LIMITS = {"message": 25, "event": 25, "chatMessage": 25, "driveItem": 500, "listItem": 500}
_REQUEST_FIELDS = {"entityTypes", "query", "from", "size", "enableTopResults", "fields", "region"}
_SERVED = set(_LIMITS)


@dataclass(slots=True)
class _Hit:
    hit_id: str
    score: float
    when: datetime
    text: str
    resource: Json


def _score(doc: kql.Doc, highlights: set[str], title: str) -> float:
    words = kql.tokens(doc.text)
    title_words = set(kql.tokens(title))
    return sum(words.count(h) + 2 * (h in title_words) for h in highlights)


class SearchMixin(MailMixin, CalendarMixin, FilesMixin, ChatsMixin):
    def search(self, call: Call) -> Json:
        body = only_fields(call.body, {"requests"}, "search")
        requests = body.get("requests")
        if not isinstance(requests, list) or len(requests) != 1:
            raise GraphError(400, "BadRequest", "Mock: send exactly one search request per call.")
        request = only_fields(requests[0], _REQUEST_FIELDS, "a search request")
        types = request.get("entityTypes")
        if not isinstance(types, list) or not types or not set(types) <= _SERVED:
            raise GraphError(400, "BadRequest", "Mock Graph doesn't serve this entity type. Add a row to 04 first.")
        kinds = set(types)
        if len(kinds) > 1 and not kinds <= {"driveItem", "listItem"}:
            raise GraphError(
                400, "BadRequest",
                "Mock: message, event and chatMessage are searched alone; only driveItem and listItem combine.",
            )  # fmt: skip
        query = request.get("query")
        query_string = query.get("queryString") if isinstance(query, dict) else None
        if not isinstance(query_string, str) or not query_string.strip():
            raise GraphError(400, "BadRequest", "The query string can't be empty.")
        start, size = request.get("from", 0), request.get("size", 25)
        limit = min(_LIMITS[k] for k in kinds)
        if not isinstance(start, int) or not isinstance(size, int) or start < 0 or not 1 <= size <= limit:
            raise GraphError(400, "BadRequest", f"from must be 0 or more and size 1 to {limit} for {', '.join(types)}.")
        parsed = kql.parse(query_string)
        if parsed.is_empty():
            raise GraphError(400, "BadRequest", "The query string has no search terms.")
        finders: dict[str, Callable[[Call, kql.Query], list[_Hit]]] = {
            "message": self._message_hits,
            "event": self._event_hits,
            "chatMessage": self._chat_hits,
        }
        if kinds <= {"driveItem", "listItem"}:
            hits = self._file_hits(call, parsed)
            hits.sort(key=lambda h: (-h.score, -h.when.timestamp()))
        else:
            (kind,) = kinds
            hits = finders[kind](call, parsed)
            if kind == "message":
                hits.sort(key=lambda h: h.when, reverse=True)
                if request.get("enableTopResults") is True:
                    top = sorted(hits, key=lambda h: (-h.score, -h.when.timestamp()))[:3]
                    hits = top + [h for h in hits if h not in top]
            else:
                hits.sort(key=lambda h: (-h.score, -h.when.timestamp()))
        fields = request.get("fields")
        if fields is not None and not (isinstance(fields, list) and all(isinstance(f, str) for f in fields)):
            raise GraphError(400, "BadRequest", "fields must be a list of property names.")
        highlights = parsed.highlights()
        container: Json = {"total": len(hits), "moreResultsAvailable": start + size < len(hits)}
        page = hits[start : start + size]
        if page:
            container["hits"] = [
                {
                    "hitId": hit.hit_id,
                    "rank": start + index + 1,
                    "summary": kql.summary(hit.text, highlights),
                    "resource": select(hit.resource, set(fields)) if fields else hit.resource,
                }
                for index, hit in enumerate(page)
            ]
        terms = [t.value for alt in parsed.alternatives for t in alt if not t.negated and t.prop is None]
        return {
            "@odata.context": self.context("Collection(microsoft.graph.searchResponse)"),
            "value": [{"searchTerms": terms, "hitsContainers": [container]}],
        }

    # -- per entity -----------------------------------------------------------------------------------------------

    def _message_hits(self, call: Call, query: kql.Query) -> list[_Hit]:
        highlights = query.highlights()
        hits = []
        for message in self.mailboxes[call.me.key].values():
            plain = message.body if message.body_type == "text" else to_text(message.body)
            names = " ".join(a.name for a in message.attachments)

            def people(addresses: list[tuple[str, str]]) -> str:
                return " ".join(f"{name} {email}" for name, email in addresses)

            doc = kql.Doc(
                f"{message.subject}\n{plain}\n{names}",
                fields={
                    "from": people([message.sender]),
                    "to": people(message.to),
                    "cc": people(message.cc),
                    "participants": people([message.sender, *message.to, *message.cc]),
                    "subject": message.subject,
                    "body": plain,
                    "attachment": names,
                    "hasattachment": "true" if message.attachments else "false",
                    "importance": message.importance,
                },
                dates={"received": message.received, "sent": message.sent or message.received},
                tz=self.local_zone,
            )
            if query.matches(doc):
                resource = {
                    "@odata.type": "#microsoft.graph.message",
                    **self.message_json(message, None, with_body=False),
                }
                resource.pop("@odata.etag", None)
                hits.append(
                    _Hit(message.id, _score(doc, highlights, message.subject), message.received, plain, resource)
                )
        return hits

    def _event_hits(self, call: Call, query: kql.Query) -> list[_Hit]:
        highlights = query.highlights()
        key = call.me.key
        hits = []
        for meeting in self.meetings.values():
            if not self.role(meeting, key):
                continue
            item = self.master(meeting) if meeting.weekly_until else self.occurrences(meeting)[0]
            if not self.visible(item, key):
                continue
            plain = meeting.body if meeting.body_type == "text" else to_text(meeting.body)
            attendees = " ".join(f"{a.name} {a.email}" for a in meeting.attendees)
            doc = kql.Doc(
                f"{meeting.subject}\n{plain}\n{meeting.location}",
                fields={
                    "subject": meeting.subject,
                    "body": plain,
                    "location": meeting.location,
                    "organizer": f"{meeting.organizer[0]} {meeting.organizer[1]}",
                    "attendees": attendees,
                },
                dates={"start": meeting.start},
                tz=self.local_zone,
            )
            if not query.matches(doc):
                continue
            full = self.event_json(key, meeting, None, None)
            resource = {
                "@odata.type": "#microsoft.graph.event",
                **{
                    k: full[k]
                    for k in (
                        "id",
                        "subject",
                        "bodyPreview",
                        "start",
                        "end",
                        "location",
                        "organizer",
                        "attendees",
                        "isAllDay",
                        "isCancelled",
                        "isOnlineMeeting",
                        "hasAttachments",
                        "type",
                        "webLink",
                    )
                },
            }
            hits.append(_Hit(full["id"], _score(doc, highlights, meeting.subject), meeting.start, plain, resource))
        return hits

    def _file_hits(self, call: Call, query: kql.Query) -> list[_Hit]:
        highlights = query.highlights()
        hits = []
        for file in self.files.values():
            if not self.can_read_file(call.me.key, file):
                continue
            plain = file.plain_text()
            title = file.name.rsplit(".", 1)[0]
            doc = kql.Doc(
                f"{file.name}\n{plain}",
                fields={
                    "filename": file.name,
                    "filetype": file.fmt,
                    "fileextension": file.fmt,
                    "author": self.person(file.created_by).name,
                    "title": title,
                    "path": self.file_web_url(file),
                    "site": file.site or "",
                },
                dates={"lastmodifiedtime": file.modified, "created": file.created},
                tz=self.local_zone,
            )
            if not query.matches(doc):
                continue
            item = self.driveitem_json(file)
            resource = {
                "@odata.type": "#microsoft.graph.driveItem",
                "id": file.id,
                "name": file.name,
                "webUrl": item["webUrl"],
                "size": item["size"],
                "createdDateTime": item["createdDateTime"],
                "lastModifiedDateTime": item["lastModifiedDateTime"],
                "createdBy": item["createdBy"],
                "lastModifiedBy": item["lastModifiedBy"],
                "fileSystemInfo": item["fileSystemInfo"],
                "parentReference": {
                    "driveId": file.drive_id,
                    "id": file.folder_id,
                    "siteId": item["parentReference"]["siteId"],
                    "sharepointIds": {"listItemUniqueId": self.file_unique_id(file)},
                },
            }
            hits.append(_Hit(file.id, _score(doc, highlights, title), file.modified, plain, resource))
        return hits

    def _chat_hits(self, call: Call, query: kql.Query) -> list[_Hit]:
        highlights = query.highlights()
        hits = []
        for thread in self.chats.values():
            if call.me.key not in thread.members:
                continue
            for post in thread.posts:
                plain = self.post_text(post)
                sender = self.person(post.sender)
                doc = kql.Doc(
                    plain,
                    fields={"from": f"{sender.name} {sender.email}", "topic": thread.topic or ""},
                    dates={"sent": post.created, "created": post.created},
                    tz=self.local_zone,
                )
                if not query.matches(doc):
                    continue
                resource = {
                    "@odata.type": "#microsoft.graph.chatMessage",
                    "id": post.id,
                    "createdDateTime": iso(post.created),
                    "lastModifiedDateTime": iso(post.modified),
                    "subject": None,
                    "importance": post.importance,
                    "webLink": f"https://teams.microsoft.example/l/message/{thread.id}/{post.id}",
                    "from": address_json((sender.name, sender.email)),
                    "body": {"content": preview(plain)},
                    "chatId": thread.id,
                    "channelIdentity": None,
                }
                hits.append(_Hit(post.id, _score(doc, highlights, ""), post.created, plain, resource))
        return hits
