"""One user's tools for one request (02 §10, 03 §5).

- **The user comes from the session,** never from the model: no tool takes a user, mailbox or tenant argument.
- **References, not IDs or links.** Results carry short references (E1 for an email, M1 for a meeting, P1 for a
  person). The session maps them back to Graph IDs and web links for the cards. Graph IDs, web links and URLs
  never go into what the model reads, so a tool can only open what an earlier result in this session showed.
- **Untrusted content is spotlighted** with one random boundary per session (security/spotlight.py).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from ..graph import GraphApi, UserContext
from ..graph.people import MailboxSettings, Profile, get_mailbox_settings, get_profile
from ..security.injection import detect
from ..security.spotlight import new_boundary, spotlight
from ..text import visible
from ..times import TimeStyle, uses_24_hour_clock, zone_for

PREFIXES = {"email": "E", "meeting": "M", "person": "P"}
WARNING = "has instructions for AI"  # a block header's warning, in the words of the briefing skill's rule 4
MAX_SOURCES = 200  # references kept per conversation; the oldest go first
_URL = re.compile(r"(?i)\b(?:https?://|www\.)\S+")
_REF = re.compile(r"[A-Z]\d{1,4}")


class ToolError(Exception):
    """A tool couldn't do what was asked. The message is safe to show the model and the user."""


@dataclass(frozen=True, slots=True)
class Source:
    """What a reference points at. Kept in code for cards and citations; only `ref` reaches the model."""

    ref: str
    kind: str  # email, meeting or person
    graph_id: str
    title: str  # subject or name: untrusted, for showing on cards
    web_link: str = ""
    when: datetime | None = None


class ToolSession:
    def __init__(
        self,
        user: UserContext,
        graph: GraphApi,
        *,
        now: Callable[[], datetime] | None = None,
        sources: dict[str, Source] | None = None,
        profile: Profile | None = None,
        settings: MailboxSettings | None = None,
    ) -> None:
        self.user = user
        self.graph = graph
        self.boundary = new_boundary()
        self.sources: dict[str, Source] = dict(sources or {})  # earlier results in this conversation
        self._now = now or (lambda: datetime.now(UTC))
        self._profile = profile
        self._settings = settings
        self.needs_sign_in = False  # set when a tool found the sign-in gone: the bot then shows the sign-in card

    # -- the user's profile and settings, read once per session --------------------------------------------------

    async def profile(self) -> Profile:
        if self._profile is None:
            self._profile = await get_profile(self.graph, self.user)
        return self._profile

    async def settings(self) -> MailboxSettings:
        if self._settings is None:
            self._settings = await get_mailbox_settings(self.graph, self.user)
        return self._settings

    async def style(self) -> TimeStyle:
        """The user's time zone and clock. An unknown zone falls back to UTC, and the zone name says so."""
        settings = await self.settings()
        zone = zone_for(settings.time_zone) or UTC
        return TimeStyle(zone, uses_24_hour_clock(settings.time_format), self._now())

    async def own_domain(self) -> str:
        email = (await self.profile()).email
        return email.rsplit("@", 1)[-1].lower() if "@" in email else ""

    def now(self) -> datetime:
        return self._now()

    # -- references ----------------------------------------------------------------------------------------------

    def add(self, kind: str, graph_id: str, title: str, web_link: str = "", when: datetime | None = None) -> str:
        """The reference for an item, reusing the one it already has in this session."""
        for source in self.sources.values():
            if source.kind == kind and source.graph_id == graph_id:
                return source.ref
        prefix = PREFIXES[kind]
        taken = [int(ref[1:]) for ref in self.sources if ref.startswith(prefix) and ref[1:].isdigit()]
        ref = f"{prefix}{max(taken, default=0) + 1}"
        self.sources[ref] = Source(ref, kind, graph_id, title, web_link, when)
        return ref

    def export_sources(self) -> dict[str, dict[str, str]]:
        """The references as plain data, for the conversation's checkpoint: the newest MAX_SOURCES."""
        kept = list(self.sources.values())[-MAX_SOURCES:]
        return {source.ref: source_to_state(source) for source in kept}

    def source(self, ref: str, kind: str) -> Source:
        cleaned = ref.strip().upper()
        found = self.sources.get(cleaned) if _REF.fullmatch(cleaned) else None
        if found is None or found.kind != kind:
            raise ToolError(  # the model's text isn't echoed: it may carry content, and the SDK logs this message
                f"There is no {kind} with that reference in this conversation. "
                f"Use a reference such as {PREFIXES[kind]}1 from an earlier result."
            )
        return found

    # -- spotlighting ----------------------------------------------------------------------------------------------

    def block(self, text: str, *, source: str, ref: str, **attributes: str) -> str:
        """Untrusted content, wrapped. Links in it become [link]: URLs never go into prompts (03 §5). When the
        injection detector finds instructions for an AI in it, its header says so (05 §5 layer 4)."""
        if detect(text):
            attributes = {**attributes, "warning": WARNING}
        return spotlight(clean(text), source=source, ref=ref, boundary=self.boundary, **attributes)


def clean(text: str) -> str:
    """Content as the model and the user should see it: hidden characters removed (05 §5), links replaced, and
    runs of blank lines squeezed."""
    text = _URL.sub("[link]", visible(text))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def one_line(text: str, limit: int) -> str:
    """A subject, name or location on one line, cut to `limit` characters."""
    flat = " ".join(clean(text).split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def source_to_state(source: Source) -> dict[str, str]:
    """A Source as plain strings, so checkpoints hold no Python objects (02 §11)."""
    return {
        "ref": source.ref,
        "kind": source.kind,
        "graph_id": source.graph_id,
        "title": source.title,
        "web_link": source.web_link,
        "when": source.when.isoformat() if source.when else "",
    }


def sources_from_state(data: Mapping[str, Any] | None) -> dict[str, Source]:
    """References saved by `export_sources`. Anything malformed is dropped rather than trusted."""
    sources: dict[str, Source] = {}
    for ref, item in (data or {}).items():
        if not isinstance(item, Mapping) or item.get("ref") != ref or not _REF.fullmatch(str(ref)):
            continue
        kind = str(item.get("kind", ""))
        if PREFIXES.get(kind) != ref[0] or not item.get("graph_id"):
            continue
        try:
            when = datetime.fromisoformat(str(item["when"])) if item.get("when") else None
        except ValueError:
            when = None
        title, link = str(item.get("title", "")), str(item.get("web_link", ""))
        sources[ref] = Source(ref, kind, str(item["graph_id"]), title, link, when)
    return sources
