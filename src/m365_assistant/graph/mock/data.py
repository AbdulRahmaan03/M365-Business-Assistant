"""DemoCo's JSON document (written by `python -m synthetic.generate`), parsed into typed records.

The app never imports the generator: in synthetic mode it only reads this file.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from m365_assistant.config import REPO_ROOT

DEFAULT_PATH = REPO_ROOT / "data" / "synthetic" / "democo.json"
SUPPORTED_FORMAT = 1
_NAMESPACE = uuid.UUID("6f1d3c2a-9b8e-4f7a-a1c3-d3e0c0000001")


class DemocoMissingError(FileNotFoundError):
    pass


def stable_uuid(*parts: str) -> str:
    return str(uuid.uuid5(_NAMESPACE, "/".join(parts)))


@dataclass(frozen=True, slots=True)
class Person:
    key: str
    id: str  # Entra object ID (internal staff) or a stable ID for external contacts
    name: str
    email: str
    job_title: str
    department: str
    org: str
    language: str
    office: str
    internal: bool

    @property
    def first(self) -> str:
        return self.name.split()[0]

    @property
    def last(self) -> str:
        return self.name.split(maxsplit=1)[-1]


@dataclass(slots=True)
class MailRecord:
    key: str
    sender: str
    to: list[str]
    cc: list[str]
    subject: str
    body: str
    sent: datetime
    attachments: list[tuple[str, str, int]]
    lang: str
    thread: str | None
    importance: str
    reply_to: str | None
    unread_for: list[str]
    tags: list[str]


@dataclass(slots=True)
class EventRecord:
    key: str
    organizer: str
    attendees: list[str]
    optional: list[str]
    subject: str
    start: datetime
    minutes: int
    body: str
    location: str
    online: bool
    lang: str
    responses: dict[str, str]
    weekly_until: datetime | None
    allow_new_time_proposals: bool
    tags: list[str]


@dataclass(slots=True)
class FileRecord:
    key: str
    location: str  # site key or "onedrive:<person key>"
    folder: str
    name: str
    author: str
    created: datetime
    modified: datetime
    text: str
    rows: list[list[Any]]
    slides: list[tuple[str, list[str]]]
    lang: str
    modified_by: str | None
    tags: list[str]

    @property
    def fmt(self) -> str:
        return self.name.rsplit(".", 1)[-1].lower()

    def plain_text(self) -> str:
        if self.fmt == "xlsx":
            return "\n".join(" | ".join(str(cell) for cell in row) for row in self.rows)
        if self.fmt == "pptx":
            return "\n\n".join(title + "\n" + "\n".join(bullets) for title, bullets in self.slides)
        return self.text.replace("# ", "")


@dataclass(slots=True)
class ChatRecord:
    key: str
    kind: str
    members: list[str]
    created: datetime
    topic: str | None
    event: str | None
    tags: list[str]


@dataclass(slots=True)
class ChatMessageRecord:
    key: str
    chat: str
    sender: str
    sent: datetime
    text: str
    lang: str
    importance: str
    tags: list[str]


@dataclass(slots=True)
class TodoRecord:
    key: str
    owner: str
    list_name: str
    title: str
    created: datetime
    due: datetime | None
    status: str
    importance: str
    body: str


@dataclass(slots=True)
class PlanRecord:
    key: str
    title: str
    members: list[str]
    buckets: list[str]
    created: datetime


@dataclass(slots=True)
class PlannerRecord:
    key: str
    plan: str
    bucket: str
    title: str
    created: datetime
    assignees: list[str]
    due: datetime | None
    percent_complete: int


@dataclass(slots=True)
class Democo:
    tenant_id: str
    domain: str
    windows_time_zone: str
    anchor: datetime  # DemoCo's "now", shifted if asked
    personas: list[str]
    sites: dict[str, str]
    site_members: dict[str, frozenset[str]]
    people: dict[str, Person]
    mails: list[MailRecord]
    events: list[EventRecord]
    files: list[FileRecord]
    chats: list[ChatRecord]
    chat_messages: list[ChatMessageRecord]
    todo: list[TodoRecord]
    plans: list[PlanRecord]
    planner: list[PlannerRecord]
    facts: list[dict[str, Any]] = field(default_factory=list)
    no_answer: list[list[str]] = field(default_factory=list)
    _by_email: dict[str, Person] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self._by_email = {p.email.lower(): p for p in self.people.values()}

    def person_by_email(self, email: str) -> Person | None:
        return self._by_email.get(email.lower())

    def can_read_site(self, person_key: str, site: str) -> bool:
        members = self.site_members.get(site)
        return self.people[person_key].internal and (members is None or person_key in members)


def load_democo(path: Path = DEFAULT_PATH, *, shift: timedelta = timedelta(0)) -> Democo:
    if not path.is_file():
        raise DemocoMissingError(f"DemoCo data not found at {path}. Generate it with: python -m synthetic.generate")
    return parse_democo(json.loads(path.read_text(encoding="utf-8")), shift=shift)


def weeks_until(anchor: datetime, today: date) -> timedelta:
    """A whole-week shift that moves DemoCo's 'now' into today's week, so weekdays still line up.

    Dates written inside message text aren't shifted.
    """
    return timedelta(weeks=round((today - anchor.date()).days / 7))


def parse_democo(document: dict[str, Any], *, shift: timedelta = timedelta(0)) -> Democo:
    if document.get("format") != SUPPORTED_FORMAT:
        raise ValueError(f"Unsupported DemoCo format {document.get('format')!r}. Regenerate the data.")

    def when(value: str | None) -> datetime | None:
        return None if value is None else datetime.fromisoformat(value) + shift

    def at(value: str) -> datetime:
        return datetime.fromisoformat(value) + shift

    people = {
        p["key"]: Person(
            key=p["key"],
            id=stable_uuid("user", p["key"]),
            name=p["name"],
            email=p["email"],
            job_title=p["job_title"],
            department=p["department"],
            org=p["org"],
            language=p["language"],
            office=p["office"],
            internal=p["internal"],
        )
        for p in document["people"]
    }
    return Democo(
        tenant_id=document["tenant_id"],
        domain=document["domain"],
        windows_time_zone=document["windows_time_zone"],
        anchor=at(document["anchor"]),
        personas=list(document["personas"]),
        sites=dict(document["sites"]),
        site_members={site: frozenset(members) for site, members in document["site_members"].items()},
        people=people,
        mails=[
            MailRecord(
                m["key"],
                m["sender"],
                m["to"],
                m["cc"],
                m["subject"],
                m["body"],
                at(m["sent"]),
                [tuple(a) for a in m["attachments"]],
                m["lang"],
                m["thread"],
                m["importance"],
                m["reply_to"],
                m["unread_for"],
                m["tags"],
            )
            for m in document["mails"]
        ],
        events=[
            EventRecord(
                e["key"],
                e["organizer"],
                e["attendees"],
                e["optional"],
                e["subject"],
                at(e["start"]),
                e["minutes"],
                e["body"],
                e["location"],
                e["online"],
                e["lang"],
                e["responses"],
                when(e["weekly_until"]),
                e["allow_new_time_proposals"],
                e["tags"],
            )
            for e in document["events"]
        ],
        files=[
            FileRecord(
                f["key"],
                f["location"],
                f["folder"],
                f["name"],
                f["author"],
                at(f["created"]),
                at(f["modified"]),
                f["text"],
                f["rows"],
                [(title, bullets) for title, bullets in f["slides"]],
                f["lang"],
                f["modified_by"],
                f["tags"],
            )
            for f in document["files"]
        ],
        chats=[
            ChatRecord(c["key"], c["kind"], c["members"], at(c["created"]), c["topic"], c["event"], c["tags"])
            for c in document["chats"]
        ],
        chat_messages=[
            ChatMessageRecord(
                m["key"], m["chat"], m["sender"], at(m["sent"]), m["text"], m["lang"], m["importance"], m["tags"]
            )
            for m in document["chat_messages"]
        ],
        todo=[
            TodoRecord(
                t["key"],
                t["owner"],
                t["list_name"],
                t["title"],
                at(t["created"]),
                when(t["due"]),
                t["status"],
                t["importance"],
                t["body"],
            )
            for t in document["todo"]
        ],
        plans=[
            PlanRecord(p["key"], p["title"], p["members"], p["buckets"], at(p["created"])) for p in document["plans"]
        ],
        planner=[
            PlannerRecord(
                t["key"],
                t["plan"],
                t["bucket"],
                t["title"],
                at(t["created"]),
                t["assignees"],
                when(t["due"]),
                t["percent_complete"],
            )
            for t in document["planner"]
        ],
        facts=list(document.get("facts", [])),
        no_answer=list(document.get("no_answer", [])),
    )
