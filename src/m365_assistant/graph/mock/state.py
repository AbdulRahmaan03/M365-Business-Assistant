"""The mock's mutable state: mailboxes, meetings, drives, chats and tasks, built from DemoCo and changed by writes."""

from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

Address = tuple[str, str]  # (display name, email address)
DOMAIN_SUFFIX = ".example"  # every mock link uses a reserved domain, so nothing points at a real tenant


def short_hash(*parts: str, length: int = 40) -> str:
    return hashlib.sha256("/".join(parts).encode()).hexdigest()[:length]


def planner_id(*parts: str) -> str:
    """Planner IDs are 28 URL-safe characters."""
    return base64.urlsafe_b64encode(hashlib.sha256("/".join(parts).encode()).digest()).decode()[:28]


@dataclass(slots=True)
class Attachment:
    id: str
    name: str
    content_type: str
    size: int


@dataclass(slots=True)
class Message:
    """One mailbox copy of a message. The sender's Sent Items copy and each recipient's copy are separate."""

    id: str
    owner: str  # person key
    folder: str  # inbox, sentitems or drafts
    subject: str
    body: str
    body_type: str  # text or html
    sender: Address
    to: list[Address]
    cc: list[Address]
    bcc: list[Address]
    reply_to: list[Address]
    created: datetime
    received: datetime
    sent: datetime | None
    modified: datetime
    is_read: bool
    is_draft: bool
    importance: str
    conversation_id: str
    internet_message_id: str
    attachments: list[Attachment] = field(default_factory=list)
    lang: str = "en"
    source: str | None = None  # DemoCo key
    version: int = 1
    tags: list[str] = field(default_factory=list)


@dataclass(slots=True)
class Attendee:
    name: str
    email: str
    type: str  # required or optional
    response: str  # none, notResponded, accepted, tentativelyAccepted or declined
    response_time: datetime | None = None


@dataclass(slots=True)
class Override:
    """One occurrence of a weekly series that differs from the pattern."""

    start: datetime | None = None
    end: datetime | None = None
    subject: str | None = None
    cancelled: bool = False
    responses: dict[str, str] = field(default_factory=dict)  # attendee email -> response


@dataclass(slots=True)
class Meeting:
    """One meeting, shared by everyone invited. Each participant sees it under their own event ID."""

    uid: str  # iCalUId
    organizer: Address
    attendees: list[Attendee]
    subject: str
    body: str
    body_type: str
    start: datetime
    end: datetime
    location: str
    online: bool
    join_url: str | None
    created: datetime
    modified: datetime
    weekly_until: datetime | None = None
    allow_new_time_proposals: bool = True
    cancelled: bool = False
    overrides: dict[str, Override] = field(default_factory=dict)  # keyed by the occurrence's original date, YYYYMMDD
    transaction_id: str | None = None
    lang: str = "en"
    source: str | None = None
    version: int = 1
    tags: list[str] = field(default_factory=list)

    def attendee(self, email: str) -> Attendee | None:
        return next((a for a in self.attendees if a.email.lower() == email.lower()), None)

    def is_organizer(self, email: str) -> bool:
        return self.organizer[1].lower() == email.lower()

    def occurrence_dates(self, window_start: datetime, window_end: datetime) -> list[tuple[str, datetime, datetime]]:
        """(date key, start, end) of the pattern's occurrences that overlap the window, before overrides."""
        if self.weekly_until is None:
            return [("", self.start, self.end)] if self.start < window_end and self.end > window_start else []
        length, out, start = self.end - self.start, [], self.start
        while start <= self.weekly_until and start < window_end:
            if start + length > window_start:
                out.append((start.strftime("%Y%m%d"), start, start + length))
            start += timedelta(weeks=1)
        return out


@dataclass(slots=True)
class DriveFile:
    id: str
    drive_id: str
    site: str | None  # site key, or None for a OneDrive file
    owner: str | None  # OneDrive owner's person key
    folder: str
    folder_id: str
    name: str
    created_by: str  # person key
    modified_by: str
    created: datetime
    modified: datetime
    text: str
    rows: list[list[Any]]
    slides: list[tuple[str, list[str]]]
    lang: str
    source: str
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


@dataclass(slots=True)
class ChatPost:
    id: str
    chat_id: str
    sender: str  # person key
    created: datetime
    modified: datetime
    text: str
    content_type: str  # text or html
    importance: str = "normal"
    lang: str = "en"
    source: str | None = None
    tags: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ChatThread:
    id: str
    kind: str  # oneOnOne, group or meeting
    topic: str | None
    members: list[str]  # person keys
    created: datetime
    meeting_uid: str | None = None
    source: str | None = None
    posts: list[ChatPost] = field(default_factory=list)

    @property
    def last_updated(self) -> datetime:
        return max([self.created, *(p.modified for p in self.posts)])


@dataclass(slots=True)
class TodoList:
    id: str
    owner: str
    name: str
    wellknown: str  # defaultList or none


@dataclass(slots=True)
class TodoItem:
    id: str
    list_id: str
    title: str
    status: str
    importance: str
    created: datetime
    modified: datetime
    due: datetime | None
    body: str
    source: str | None = None


@dataclass(slots=True)
class Plan:
    id: str
    title: str
    group_id: str
    members: list[str]  # person keys
    buckets: dict[str, str]  # bucket ID -> name
    created: datetime
    created_by: str  # person key
    source: str | None = None


@dataclass(slots=True)
class PlanTask:
    id: str
    plan_id: str
    bucket_id: str
    title: str
    created: datetime
    created_by: str  # person key
    assignees: list[str]  # person keys
    due: datetime | None
    percent_complete: int
    source: str | None = None


@dataclass(frozen=True, slots=True)
class Change:
    """One entry in the change log that delta queries read."""

    seq: int
    owner: str  # person key
    kind: str  # message or meeting
    ref: str  # message ID or meeting UID


@dataclass(frozen=True, slots=True)
class WriteRecord:
    """Every write the mock accepted, for tests to assert on."""

    action_id: str
    user: str  # person key
    method: str
    path: str
    body: dict[str, Any] | None
