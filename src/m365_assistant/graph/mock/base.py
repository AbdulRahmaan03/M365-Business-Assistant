"""Shared plumbing for the mock Graph: state built from DemoCo, IDs, request parsing, paging and delta tokens."""

from __future__ import annotations

import base64
import html
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..types import GraphError, Json
from .data import Democo, Person, stable_uuid
from .state import (
    Address,
    Attachment,
    Attendee,
    Change,
    ChatPost,
    ChatThread,
    DriveFile,
    Meeting,
    Message,
    Plan,
    PlanTask,
    TodoItem,
    TodoList,
    WriteRecord,
    planner_id,
    short_hash,
)

GRAPH_ROOT = "https://graph.microsoft.com/v1.0"
UID_PREFIX = "040000008200E00074C5B7101A82E00800000000"
WINDOWS_ZONES = {
    "Arabian Standard Time": "Asia/Dubai",
    "Arab Standard Time": "Asia/Riyadh",
    "UTC": "UTC",
    "Coordinated Universal Time": "UTC",
    "GMT Standard Time": "Europe/London",
    "India Standard Time": "Asia/Kolkata",
    "Pakistan Standard Time": "Asia/Karachi",
    "Egypt Standard Time": "Africa/Cairo",
}
NOT_FOUND = "The specified object was not found in the store."
NEVER = "0001-01-01T00:00:00Z"
LOCALES = {"en": ("en-GB", "English (United Kingdom)"), "ar": ("ar-AE", "Arabic (U.A.E.)")}
WORK_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday"]
WORK_START, WORK_END = 8, 17  # DemoCo's working hours, local time
_FILTER_CLAUSE = re.compile(r"\s*(\w+)\s+(eq|ne|gt|ge|lt|le)\s+('(?:[^']|'')*'|[\w:.+-]+)\s*", re.IGNORECASE)


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(WINDOWS_ZONES.get(name, name))
    except (ZoneInfoNotFoundError, ValueError):
        raise GraphError(400, "ErrorTimeZoneNotSupportedException", f"Time zone {name!r} isn't supported.") from None


def iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def graph_time(moment: datetime, tz_name: str) -> Json:
    """Graph's dateTimeTimeZone shape."""
    return {"dateTime": moment.astimezone(zone(tz_name)).strftime("%Y-%m-%dT%H:%M:%S.0000000"), "timeZone": tz_name}


def parse_graph_time(value: Any, name: str) -> datetime:
    if not isinstance(value, dict) or not isinstance(value.get("dateTime"), str):
        raise GraphError(400, "ErrorInvalidRequest", f"{name} needs dateTime and timeZone.")
    tz = zone(value.get("timeZone") or "UTC")
    try:
        moment = datetime.fromisoformat(value["dateTime"][:19])
    except ValueError:
        raise GraphError(400, "ErrorInvalidRequest", f"{name}.dateTime isn't a valid date and time.") from None
    return moment.replace(tzinfo=tz) if moment.tzinfo is None else moment


def parse_query_time(value: str | None, name: str) -> datetime:
    """startDateTime and endDateTime query parameters: ISO 8601, UTC unless an offset is given."""
    if not value:
        raise GraphError(
            400, "ErrorInvalidParameter",
            "This request requires a time window specified by the query string parameters StartDateTime and "
            "EndDateTime.",
        )  # fmt: skip
    try:
        moment = datetime.fromisoformat(value.strip().replace(" ", "+"))  # a '+' offset can arrive as a space
    except ValueError:
        raise GraphError(400, "ErrorInvalidParameter", f"{name} isn't a valid date and time.") from None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def parse_duration(value: str) -> timedelta:
    match = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", value or "")
    if not match or not any(match.groups()):
        raise GraphError(400, "ErrorInvalidRequest", "meetingDuration must be an ISO 8601 duration such as PT1H.")
    days, hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return timedelta(days=days, hours=hours, minutes=minutes, seconds=seconds)


def select(resource: Json, fields: set[str] | None) -> Json:
    if not fields:
        return resource
    keep = {f.lower() for f in fields} | {"id"}
    return {k: v for k, v in resource.items() if k.lower() in keep or k.startswith("@odata.")}


def preview(text: str) -> str:
    return " ".join(text.split())[:255]


def to_html(text: str, lang: str = "en") -> str:
    paragraphs = "".join(f"<p>{html.escape(p).replace(chr(10), '<br>')}</p>" for p in text.split("\n\n"))
    direction = ' dir="rtl"' if lang == "ar" else ""
    return (
        '<html><head>\r\n<meta http-equiv="Content-Type" content="text/html; charset=utf-8"></head>'
        f"<body><div{direction}>{paragraphs}</div></body></html>"
    )


def to_text(markup: str) -> str:
    text = re.sub(r"(?i)<br\s*/?>", "\n", markup)
    text = re.sub(r"(?i)</p\s*>", "\n\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    return html.unescape(text).strip()


def join_url(seed: str) -> str:
    """A Teams join link on a reserved domain, so nothing points at a real meeting."""
    thread = short_hash("join", seed, length=32)
    return f"https://teams.microsoft.example/l/meetup-join/19%3ameeting_{thread}%40thread.v2/0"


def address_json(address: Address) -> Json:
    return {"emailAddress": {"name": address[0], "address": address[1]}}


def etag(*parts: str) -> str:
    return 'W/"' + base64.b64encode(bytes.fromhex(short_hash("etag", *parts, length=40))).decode() + '"'


def parse_recipients(value: Any, name: str) -> list[Address]:
    """Graph's recipient list: [{"emailAddress": {"address": ..., "name": ...}}]."""
    if value is None:
        return []
    if not isinstance(value, list):
        raise GraphError(400, "ErrorInvalidRecipients", f"{name} must be a list of recipients.")
    out: list[Address] = []
    for item in value:
        email = item.get("emailAddress") if isinstance(item, dict) else None
        address = email.get("address") if isinstance(email, dict) else None
        if not isinstance(address, str) or not re.fullmatch(r"[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+", address):
            raise GraphError(400, "ErrorInvalidRecipients", f"At least one recipient in {name} isn't valid.")
        if all(a[1].lower() != address.lower() for a in out):
            out.append((str(email.get("name") or address), address))
    return out


def only_fields(body: Any, allowed: set[str], what: str) -> Json:
    """Refuse fields the pilot doesn't use, so the app can't quietly depend on something the mock ignores."""
    if body is None:
        return {}
    if not isinstance(body, dict):
        raise GraphError(400, "BadRequest", f"The body for {what} must be a JSON object.")
    unknown = sorted(k for k in body if k not in allowed and not k.startswith("@odata."))
    if unknown:
        raise GraphError(400, "BadRequest", f"Mock: {', '.join(unknown)} isn't used for {what}. Check 04 first.")
    return body


def parse_item_body(value: Any, what: str) -> tuple[str, str]:
    """Graph's itemBody, {"contentType": "text" or "html", "content": ...}, as (content, content type)."""
    if value is None:
        return "", "text"
    body = only_fields(value, {"contentType", "content"}, what)
    content, content_type = body.get("content", ""), str(body.get("contentType", "text")).lower()
    if not isinstance(content, str) or content_type not in {"text", "html"}:
        raise GraphError(400, "BadRequest", f"{what} needs contentType text or html, and content as a string.")
    return content, content_type


def parse_filter(text: str) -> list[tuple[str, str, str]]:
    """A conjunction of simple comparisons, such as conversationId eq 'x' and receivedDateTime ge 2027-01-01T00:00:00Z.

    Returns (lower-case property, operator, value) with quotes removed. Anything richer is refused.
    """
    clauses: list[tuple[str, str, str]] = []
    for part in re.split(r"\s+and\s+", text.strip(), flags=re.IGNORECASE):
        match = _FILTER_CLAUSE.fullmatch(part)
        if not match:
            raise GraphError(400, "BadRequest", f"Mock: the $filter clause {part!r} isn't supported.")
        prop, op, value = match.groups()
        if value.startswith("'"):
            value = value[1:-1].replace("''", "'")
        clauses.append((prop.lower(), op.lower(), value))
    return clauses


def parse_when(value: str, name: str) -> datetime:
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise GraphError(400, "BadRequest", f"{name} isn't a valid date and time.") from None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def compare(actual: datetime, op: str, wanted: datetime) -> bool:
    return {
        "eq": actual == wanted,
        "ne": actual != wanted,
        "gt": actual > wanted,
        "ge": actual >= wanted,
        "lt": actual < wanted,
        "le": actual <= wanted,
    }[op]


@dataclass(slots=True)
class Call:
    """One request, after its path, query string and headers have been parsed."""

    me: Person
    path: str  # without the version root or the query string
    params: dict[str, str]
    headers: dict[str, str]  # lower-case names
    body: Json | None = None
    ids: dict[str, str] = field(default_factory=dict)

    def prefer(self, name: str) -> str | None:
        for part in self.headers.get("prefer", "").split(","):
            key, _, value = part.strip().partition("=")
            if key.strip().lower() == name.lower():
                return value.strip().strip('"')
        return None

    @property
    def select(self) -> set[str] | None:
        value = self.params.get("$select")
        return {f.strip() for f in value.split(",") if f.strip()} if value else None

    def top(self, default: int, maximum: int) -> int:
        raw = self.params.get("$top") or self.prefer("odata.maxpagesize")
        if raw is None:
            return default
        try:
            value = int(raw)
        except ValueError:
            raise GraphError(400, "BadRequest", "$top must be a whole number.") from None
        if not 1 <= value <= maximum:
            raise GraphError(400, "BadRequest", f"$top must be between 1 and {maximum} for this endpoint.")
        return value

    @property
    def text_bodies(self) -> bool:
        return (self.prefer("outlook.body-content-type") or "html").lower() == "text"

    @property
    def time_zone(self) -> str:
        name = self.prefer("outlook.timezone") or "UTC"
        zone(name)
        return name


class MockBase:
    """State and helpers shared by the area mixins. See graph.py for the routes."""

    def __init__(self, democo: Democo) -> None:
        self.democo = democo
        self.now = democo.anchor
        self.writes: list[WriteRecord] = []
        self.outbox: list[Json] = []  # every message sent, internal or external
        self.changes: list[Change] = []
        self.mailboxes: dict[str, dict[str, Message]] = {k: {} for k, p in democo.people.items() if p.internal}
        self.meetings: dict[str, Meeting] = {}
        self.event_ids: dict[str, tuple[str, str]] = {}  # event ID -> (person key, meeting UID)
        self.drives: dict[str, tuple[str | None, str | None]] = {}  # drive ID -> (site key, OneDrive owner key)
        self.files: dict[str, DriveFile] = {}
        self.chats: dict[str, ChatThread] = {}
        self.todo_lists: dict[str, TodoList] = {}
        self.todo_items: dict[str, TodoItem] = {}
        self.plans: dict[str, Plan] = {}
        self.plan_tasks: dict[str, PlanTask] = {}
        self.keys: dict[str, str] = {}  # Graph ID (chat messages: "chatId|messageId") -> DemoCo key
        self.local_zone = zone(democo.windows_time_zone)
        self._by_oid = {p.id: p for p in democo.people.values()}
        self._failures: list[tuple[str, GraphError]] = []
        self._action_ids: set[str] = set()
        self._counter = 0
        self._content: dict[str, bytes] = {}
        self._uid_by_key: dict[str, str] = {}
        self._load_mail()
        self._load_meetings()
        self._load_files()
        self._load_chats()
        self._load_tasks()

    # -- people and IDs -------------------------------------------------------------------------------------------

    def person(self, key: str) -> Person:
        return self.democo.people[key]

    def address(self, key: str) -> Address:
        person = self.democo.people[key]
        return person.name, person.email

    def mailbox_key(self, email: str) -> str | None:
        """The person key behind an address, if they have a DemoCo mailbox."""
        person = self.democo.person_by_email(email)
        return person.key if person and person.key in self.mailboxes else None

    def key_of(self, graph_id: str, chat_id: str | None = None) -> str | None:
        """The DemoCo key behind a Graph ID, for scoring evals."""
        if chat_id:
            return self.keys.get(f"{chat_id}|{graph_id}")
        return self.keys.get(graph_id) or self.keys.get(graph_id.split("_")[0])

    def id_for(self, key: str, owner: str | None = None) -> str:
        """The Graph ID of a DemoCo record; for mail and meetings, as `owner` sees it. For tests and evals."""
        if key in self._uid_by_key:
            if owner is None:
                raise ValueError("a meeting has one event ID per participant: say whose")
            return self.event_id(owner, self._uid_by_key[key])
        for graph_id, source in self.keys.items():
            if source == key and "|" not in graph_id and (owner is None or graph_id in self.mailboxes.get(owner, {})):
                return graph_id
        raise KeyError(f"no Graph ID for {key!r}" + (f" in {owner}'s mailbox" if owner else ""))

    def next_ref(self) -> str:
        self._counter += 1
        return f"new-{self._counter}"

    def tick(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now

    def changed(self, owner: str, kind: str, ref: str) -> None:
        self.changes.append(Change(len(self.changes) + 1, owner, kind, ref))

    def message_id(self, owner: str, ref: str, folder: str) -> str:
        return "AAMkAD" + short_hash("message", owner, ref, folder)

    def folder_id(self, owner: str, folder: str) -> str:
        return "AAMkFL" + short_hash("folder", owner, folder)

    def event_id(self, owner: str, uid: str) -> str:
        event_id = "AAMkEV" + short_hash("event", owner, uid)
        self.event_ids[event_id] = (owner, uid)
        return event_id

    def onedrive_id(self, owner: str) -> str:
        return "b!" + short_hash("drive", "onedrive", owner)

    def site_drive_id(self, site: str) -> str:
        return "b!" + short_hash("drive", "site", site)

    # -- paging and tokens ----------------------------------------------------------------------------------------

    @staticmethod
    def encode_token(data: Json) -> str:
        return base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode()).decode().rstrip("=")

    @staticmethod
    def decode_token(token: str) -> Json:
        try:
            decoded = json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))
        except ValueError:
            raise GraphError(400, "BadRequest", "The paging or delta token isn't valid.") from None
        if not isinstance(decoded, dict):
            raise GraphError(400, "BadRequest", "The paging or delta token isn't valid.")
        return decoded

    @staticmethod
    def link(path: str, params: dict[str, str]) -> str:
        query = urlencode(params, quote_via=quote, safe="$'(),:@")
        return f"{GRAPH_ROOT}{quote(path, safe='/:@!')}?{query}"

    def page(self, call: Call, items: list[Json], *, default_top: int, max_top: int, style: str = "skiptoken") -> Json:
        """One page of `items`. Outlook and People lists page with $skip; Teams and directory lists with $skiptoken."""
        top = call.top(default_top, max_top)
        if style == "skip":
            raw = call.params.get("$skip", "0")
            if not raw.isdigit():
                raise GraphError(400, "BadRequest", "$skip must be a whole number.")
            offset = int(raw)
        elif "$skiptoken" in call.params:
            offset = int(self.decode_token(call.params["$skiptoken"]).get("o", 0))
        else:
            offset = 0
        out: Json = {"value": items[offset : offset + top]}
        if offset + top < len(items):
            params = {k: v for k, v in call.params.items() if k not in {"$skip", "$skiptoken"}}
            if style == "skip":
                params["$skip"] = str(offset + top)
            else:
                params["$skiptoken"] = self.encode_token({"o": offset + top})
            out["@odata.nextLink"] = self.link(call.path, params)
        return out

    def context(self, fragment: str) -> str:
        return f"{GRAPH_ROOT}/$metadata#{fragment}"

    def identity(self, key: str) -> Json:
        """A Teams user identity, as chat messages show their sender."""
        person = self.person(key)
        return {
            "application": None,
            "device": None,
            "user": {
                "@odata.type": "#microsoft.graph.teamworkUserIdentity",
                "id": person.id,
                "displayName": person.name,
                "userIdentityType": "aadUser" if person.internal else "federatedUser",
                "tenantId": self.democo.tenant_id if person.internal else None,
            },
        }

    def working_hours(self) -> Json:
        return {
            "daysOfWeek": list(WORK_DAYS),
            "startTime": f"{WORK_START:02d}:00:00.0000000",
            "endTime": f"{WORK_END:02d}:00:00.0000000",
            "timeZone": {"name": self.democo.windows_time_zone},
        }

    def in_working_hours(self, start: datetime, end: datetime) -> bool:
        local_start, local_end = start.astimezone(self.local_zone), end.astimezone(self.local_zone)
        day_start = local_start.replace(hour=WORK_START, minute=0, second=0, microsecond=0)
        day_end = local_start.replace(hour=WORK_END, minute=0, second=0, microsecond=0)
        return local_start.weekday() < len(WORK_DAYS) and day_start <= local_start and local_end <= day_end

    def inject_failure(self, path_prefix: str, error: GraphError) -> None:
        """Make the next call whose path starts with `path_prefix` fail with `error` (throttling tests)."""
        self._failures.append((path_prefix, error))

    def _maybe_fail(self, path: str) -> None:
        for index, (prefix, error) in enumerate(self._failures):
            if path.lower().startswith(prefix.lower()):
                del self._failures[index]
                raise error

    @staticmethod
    def split_path(path: str) -> tuple[str, dict[str, str]]:
        if path.lower().startswith(("http://", "https://")):
            parts = urlsplit(path)
            if parts.netloc.lower() != "graph.microsoft.com":
                raise GraphError(400, "BadRequest", "Only https://graph.microsoft.com links can be followed.")
            raw_path, query = parts.path, parts.query
        else:
            raw_path, _, query = path.partition("?")
        if raw_path.lower().startswith("/beta"):
            raise GraphError(400, "BadRequest", "Mock: beta endpoints aren't used. 04 §6 lists v1.0 endpoints only.")
        raw_path = re.sub(r"(?i)^/?v1\.0", "", raw_path)
        normalized = "/" + unquote(raw_path).strip("/")
        return normalized, dict(parse_qsl(query, keep_blank_values=True))

    # -- loading DemoCo -------------------------------------------------------------------------------------------

    def _internal(self, key: str) -> bool:
        return key in self.mailboxes

    def _load_mail(self) -> None:
        for mail in self.democo.mails:
            sender = self.address(mail.sender)
            to = [self.address(k) for k in mail.to]
            cc = [self.address(k) for k in mail.cc]
            reply_to = [self.address(mail.reply_to)] if mail.reply_to else []
            conversation = "AAQkAD" + short_hash("conversation", mail.thread or mail.key)
            message_id = f"<{short_hash('imid', mail.key, length=32)}@{sender[1].split('@')[1]}>"
            attachments = [
                Attachment("AAMkAT" + short_hash("attachment", mail.key, name), name, content_type, size)
                for name, content_type, size in mail.attachments
            ]
            copies = [(mail.sender, "sentitems")] if self._internal(mail.sender) else []
            copies += [(k, "inbox") for k in dict.fromkeys([*mail.to, *mail.cc]) if self._internal(k)]
            for owner, folder in copies:
                graph_id = self.message_id(owner, mail.key, folder)
                self.mailboxes[owner][graph_id] = Message(
                    graph_id, owner, folder, mail.subject, mail.body, "text", sender, to, cc, [], reply_to,
                    created=mail.sent, received=mail.sent, sent=mail.sent, modified=mail.sent,
                    is_read=folder == "sentitems" or owner not in mail.unread_for, is_draft=False,
                    importance=mail.importance, conversation_id=conversation, internet_message_id=message_id,
                    attachments=list(attachments), lang=mail.lang, source=mail.key, tags=list(mail.tags),
                )  # fmt: skip
                self.keys[graph_id] = mail.key

    def _load_meetings(self) -> None:
        for event in self.democo.events:
            uid = UID_PREFIX + short_hash("uid", event.key, length=32).upper()
            self._uid_by_key[event.key] = uid
            past = event.start < self.democo.anchor
            attendees = []
            for key, kind in [*((k, "required") for k in event.attendees), *((k, "optional") for k in event.optional)]:
                name, email = self.address(key)
                response = event.responses.get(key) or ("accepted" if past else "notResponded")
                responded = None if response == "notResponded" else event.start - timedelta(days=2)
                attendees.append(Attendee(name, email, kind, response, responded))
            created = min(event.start, self.democo.anchor) - timedelta(days=3)
            join = join_url(event.key) if event.online else None
            self.meetings[uid] = Meeting(
                uid, self.address(event.organizer), attendees, event.subject, event.body, "text", event.start,
                event.start + timedelta(minutes=event.minutes), event.location, event.online, join, created,
                created, weekly_until=event.weekly_until, allow_new_time_proposals=event.allow_new_time_proposals,
                lang=event.lang, source=event.key, tags=list(event.tags),
            )  # fmt: skip
            for key in [event.organizer, *event.attendees, *event.optional]:
                if self._internal(key):
                    self.keys[self.event_id(key, uid)] = event.key

    def _load_files(self) -> None:
        for site in self.democo.sites:
            self.drives[self.site_drive_id(site)] = (site, None)
        for key in self.mailboxes:
            self.drives[self.onedrive_id(key)] = (None, key)
        for record in self.democo.files:
            if record.location.startswith("onedrive:"):
                site, owner = None, record.location.split(":", 1)[1]
                drive = self.onedrive_id(owner)
            else:
                site, owner = record.location, None
                drive = self.site_drive_id(site)
            item_id = "01" + short_hash("item", record.key, length=32).upper()
            folder_id = "01" + short_hash("folder", drive, record.folder, length=32).upper()
            self.files[item_id] = DriveFile(
                item_id, drive, site, owner, record.folder, folder_id, record.name, record.author,
                record.modified_by or record.author, record.created, record.modified, record.text, record.rows,
                record.slides, record.lang, record.key, list(record.tags),
            )  # fmt: skip
            self.keys[item_id] = record.key

    def _load_chats(self) -> None:
        threads: dict[str, ChatThread] = {}
        for chat in self.democo.chats:
            if chat.kind == "oneOnOne":
                first, second = sorted(self.person(k).id for k in chat.members)
                chat_id = f"19:{first}_{second}@unq.gbl.spaces"
            elif chat.kind == "meeting":
                chat_id = f"19:meeting_{short_hash('meeting', chat.key)}@thread.v2"
            else:
                chat_id = f"19:{short_hash('chat', chat.key, length=32)}@thread.v2"
            meeting_uid = self._uid_by_key.get(chat.event) if chat.event else None
            thread = ChatThread(chat_id, chat.kind, chat.topic, list(chat.members), chat.created, meeting_uid, chat.key)
            self.chats[chat_id] = threads[chat.key] = thread
            self.keys[chat_id] = chat.key
        for record in sorted(self.democo.chat_messages, key=lambda m: m.sent):
            thread = threads[record.chat]
            post_id = self.post_id(thread, record.sent)
            text = "<p>" + html.escape(record.text).replace("\n", "<br>") + "</p>"
            post = ChatPost(post_id, thread.id, record.sender, record.sent, record.sent, text, "html",
                            record.importance, record.lang, record.key, list(record.tags))  # fmt: skip
            thread.posts.append(post)
            self.keys[f"{thread.id}|{post_id}"] = record.key

    def post_id(self, thread: ChatThread, moment: datetime) -> str:
        """Chat message IDs are millisecond timestamps, unique within a chat."""
        taken = {p.id for p in thread.posts}
        stamp = int(moment.timestamp() * 1000)
        while str(stamp) in taken:
            stamp += 1
        return str(stamp)

    def _load_tasks(self) -> None:
        def todo_list(owner: str, name: str) -> TodoList:
            list_id = "AAMkTL" + short_hash("todolist", owner, name)
            if list_id not in self.todo_lists:
                wellknown = "defaultList" if name == "Tasks" else "none"
                self.todo_lists[list_id] = TodoList(list_id, owner, name, wellknown)
            return self.todo_lists[list_id]

        for key in self.mailboxes:
            todo_list(key, "Tasks")
        for task in self.democo.todo:
            parent = todo_list(task.owner, task.list_name)
            item_id = "AAMkTK" + short_hash("todotask", task.key)
            self.todo_items[item_id] = TodoItem(item_id, parent.id, task.title, task.status, task.importance,
                                                task.created, task.created, task.due, task.body, task.key)  # fmt: skip
            self.keys[item_id] = task.key
        for record in self.democo.plans:
            plan_id = planner_id("plan", record.key)
            buckets = {planner_id("bucket", record.key, name): name for name in record.buckets}
            group_id = stable_uuid("group", record.key)
            self.plans[plan_id] = Plan(plan_id, record.title, group_id, list(record.members), buckets, record.created,
                                       record.members[0], record.key)  # fmt: skip
        plans_by_key = {p.source: p for p in self.plans.values()}
        for record in self.democo.planner:
            plan = plans_by_key[record.plan]
            bucket = next(b for b, name in plan.buckets.items() if name == record.bucket)
            task_id = planner_id("task", record.key)
            self.plan_tasks[task_id] = PlanTask(task_id, plan.id, bucket, record.title, record.created,
                                                plan.created_by, list(record.assignees), record.due,
                                                record.percent_complete, record.key)  # fmt: skip
            self.keys[task_id] = record.key
