"""The DemoCo "world": organisation-wide records, before they're projected into each user's mailbox,
calendar, drive and chats. The mock Graph renders them in Graph's JSON shapes.

Times are written in Dubai local time ("2027-01-19 10:15") and stored in UTC. Every record has a
stable `key`. Eval labels use keys, and the mock Graph derives its IDs from them.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

DUBAI = ZoneInfo("Asia/Dubai")
# DemoCo's "now": Thursday 21 January 2027, 09:00 in Dubai. Evals use this; the mock can shift it to today.
ANCHOR = datetime(2027, 1, 21, 9, 0, tzinfo=DUBAI)
HISTORY_START = datetime(2026, 12, 10, 0, 0, tzinfo=DUBAI)
FUTURE_END = datetime(2027, 2, 6, 0, 0, tzinfo=DUBAI)


def at(local: str) -> datetime:
    """'2027-01-19 10:15' in Dubai time, as an aware UTC datetime."""
    return datetime.strptime(local, "%Y-%m-%d %H:%M").replace(tzinfo=DUBAI).astimezone(UTC)


def iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class Mail:
    key: str
    sender: str  # person key
    to: list[str]
    subject: str
    body: str
    sent: datetime
    cc: list[str] = field(default_factory=list)
    attachments: list[tuple[str, str, int]] = field(default_factory=list)  # name, content type, bytes
    lang: str = "en"
    thread: str | None = None  # replies share the first message's thread key
    importance: str = "normal"
    reply_to: str | None = None  # person key, when replies should go somewhere other than the sender
    unread_for: list[str] = field(default_factory=list)  # persona keys who haven't read it
    tags: list[str] = field(default_factory=list)


@dataclass
class Event:
    key: str
    organizer: str
    attendees: list[str]
    subject: str
    start: datetime
    minutes: int
    body: str = ""
    location: str = ""
    online: bool = True
    lang: str = "en"
    optional: list[str] = field(default_factory=list)
    responses: dict[str, str] = field(default_factory=dict)  # attendee key -> accepted, tentativelyAccepted, ...
    weekly_until: datetime | None = None  # weekly series ending on this date
    allow_new_time_proposals: bool = True
    tags: list[str] = field(default_factory=list)

    @property
    def end(self) -> datetime:
        return self.start + timedelta(minutes=self.minutes)


@dataclass
class File:
    key: str
    location: str  # a site key from people.SITES, or "onedrive:<person key>"
    folder: str
    name: str
    author: str
    created: datetime
    modified: datetime
    text: str = ""  # docx and pdf: paragraphs separated by blank lines; "# " starts a heading
    rows: list[list[str | float]] = field(default_factory=list)  # xlsx
    slides: list[tuple[str, list[str]]] = field(default_factory=list)  # pptx: title, bullets
    lang: str = "en"
    modified_by: str | None = None
    tags: list[str] = field(default_factory=list)

    @property
    def fmt(self) -> str:
        return self.name.rsplit(".", 1)[-1].lower()

    def plain_text(self) -> str:
        if self.fmt == "xlsx":
            return "\n".join(" | ".join(str(cell) for cell in row) for row in self.rows)
        if self.fmt == "pptx":
            return "\n\n".join(title + "\n" + "\n".join(bullets) for title, bullets in self.slides)
        return self.text.replace("# ", "")


@dataclass
class Chat:
    key: str
    kind: str  # oneOnOne, group or meeting
    members: list[str]
    created: datetime
    topic: str | None = None
    event: str | None = None  # meeting chats belong to an event key
    tags: list[str] = field(default_factory=list)


@dataclass
class ChatMessage:
    key: str
    chat: str
    sender: str
    sent: datetime
    text: str
    lang: str = "en"
    importance: str = "normal"
    tags: list[str] = field(default_factory=list)


@dataclass
class TodoTask:
    key: str
    owner: str
    list_name: str
    title: str
    created: datetime
    due: datetime | None = None
    status: str = "notStarted"
    importance: str = "normal"
    body: str = ""


@dataclass
class Plan:
    """A basic Planner plan, owned by a Microsoft 365 group."""

    key: str
    title: str
    members: list[str]  # the group's members
    buckets: list[str]
    created: datetime


@dataclass
class PlannerTask:
    key: str
    plan: str  # plan key
    bucket: str
    title: str
    created: datetime
    assignees: list[str] = field(default_factory=list)
    due: datetime | None = None
    percent_complete: int = 0


@dataclass
class Fact:
    """A planted fact with a known answer, and the records that hold it."""

    key: str
    answer: str
    sources: list[str]  # record keys
    questions: list[tuple[str, str]]  # (language, question)


@dataclass
class World:
    mails: list[Mail] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    files: list[File] = field(default_factory=list)
    chats: list[Chat] = field(default_factory=list)
    chat_messages: list[ChatMessage] = field(default_factory=list)
    todo: list[TodoTask] = field(default_factory=list)
    plans: list[Plan] = field(default_factory=list)
    planner: list[PlannerTask] = field(default_factory=list)
    facts: list[Fact] = field(default_factory=list)
    no_answer: list[tuple[str, str]] = field(default_factory=list)  # (language, question)

    def keys(self) -> set[str]:
        records = [*self.mails, *self.events, *self.files, *self.chats, *self.chat_messages, *self.todo, *self.planner]
        return {r.key for r in records}

    def to_json(self) -> dict[str, object]:
        def dump(items: list) -> list[dict]:  # type: ignore[type-arg]
            return [{k: _jsonable(v) for k, v in asdict(item).items()} for item in items]

        return {
            "anchor": iso(ANCHOR),
            "mails": dump(self.mails),
            "events": dump(self.events),
            "files": dump(self.files),
            "chats": dump(self.chats),
            "chat_messages": dump(self.chat_messages),
            "todo": dump(self.todo),
            "plans": dump(self.plans),
            "planner": dump(self.planner),
            "facts": dump(self.facts),
            "no_answer": [list(q) for q in self.no_answer],
        }


def _jsonable(value: object) -> object:
    if isinstance(value, datetime):
        return iso(value)
    if isinstance(value, list | tuple):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    return value
