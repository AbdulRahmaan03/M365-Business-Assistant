"""The first read tools (02 §10, 07 Phase 1 task 4): people_resolve, mailbox_settings, mail_search, mail_read and
calendar_view. Each takes a ToolSession (the signed-in user's) and the model's arguments, and returns text for the
model: short and spotlighted, with references instead of IDs or links.

Tools log their name, the number of results and the time taken. Never names, subjects, queries or bodies.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable
from datetime import date, timedelta

from ..graph import GraphError, SignInRequired
from ..graph import calendar as graph_calendar
from ..graph import mail as graph_mail
from ..graph import people as graph_people
from ..graph.records import Address
from ..times import TimeStyle, zone_for
from .session import ToolError, ToolSession, one_line

log = logging.getLogger(__name__)

MAX_PEOPLE = 8
MAX_HITS = 10
MAX_MEETINGS = 40
MAX_DAYS = 31
MAX_BODY_CHARS = 3000  # about 750 tokens: half the evidence budget (03 §5)
MAX_SNIPPET_CHARS = 300
WEEK = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


# -- people_resolve (G2, G3) -----------------------------------------------------------------------------------


async def people_resolve(session: ToolSession, name: str) -> str:
    """Colleagues and contacts matching a name, people the user works with first."""
    if not name.strip():
        raise ToolError("Give a name to look up.")
    started = time.monotonic()
    found = await _graph(graph_people.find_colleagues(session.graph, session.user, name, limit=MAX_PEOPLE))
    _log("people_resolve", len(found), started)
    if not found:
        return "Nobody with that name was found in the directory or among the people the user works with."
    own = await _graph(session.own_domain())
    refs, lines = [], []
    for person in found:
        ref = session.add("person", person.email.lower(), person.display_name)
        if is_internal(person.email, own):
            where = "colleague"
        else:
            where = "external" + (f" ({one_line(person.company, 60)})" if person.company else "")
        role = ", ".join(one_line(p, 60) for p in (person.job_title, person.department) if p)
        refs.append(ref)
        lines.append(" · ".join(p for p in (ref, one_line(person.display_name, 80), role, person.email, where) if p))
    header = (
        f"{len(found)} {'person matches' if len(found) == 1 else 'people match'} (people the user works with first):"
    )
    parts = [header, session.block("\n".join(lines), source="directory", ref=_span(refs))]
    if len(found) > 1:
        parts.append("If more than one person could be meant, ask the user which one.")
    return "\n".join(parts)


# -- mailbox_settings (G5) --------------------------------------------------------------------------------------


async def mailbox_settings(session: ToolSession) -> str:
    """The user's time zone, working hours and language."""
    started = time.monotonic()
    settings = await _graph(session.settings())
    style = await _graph(session.style())
    _log("mailbox_settings", 1, started)
    span = _working_days(settings.working_days)
    hours = f"{settings.work_start}–{settings.work_end}" if settings.work_start and settings.work_end else "not set"
    return "\n".join(
        [
            f"Time zone: {settings.time_zone or 'not set'} ({style.zone}). It is now {style.when(session.now())}.",
            f"Working days: {span}. Working hours: {hours}.",
            f"Language: {settings.language or 'not set'}. Clock: {'24-hour' if style.hour24 else '12-hour'}.",
        ]
    )


# -- mail_search (G6) -------------------------------------------------------------------------------------------


async def mail_search(
    session: ToolSession,
    query: str,
    from_person: str | None = None,
    since: str | None = None,
    until: str | None = None,
) -> str:
    """Emails the user can open that match the words (and optionally a sender and dates as YYYY-MM-DD)."""
    first, last = _date(since, "since"), _date(until, "until")
    if first and last and last < first:
        raise ToolError("'until' is before 'since'.")
    if not query.strip() and not (from_person or "").strip() and not first and not last:
        raise ToolError("Give words to look for, a sender or dates.")
    started = time.monotonic()
    search = graph_mail.search_mail(
        session.graph, session.user, query, sender=from_person, since=first, until=last, size=MAX_HITS
    )
    hits = await _graph(search)
    _log("mail_search", len(hits), started)
    if not hits:
        return "No emails matched. Try other words, a different sender or a longer date range."
    style, own = await _graph(session.style()), await _graph(session.own_domain())
    blocks = []
    for hit in hits:
        mail = hit.summary
        ref = session.add("email", mail.id, mail.subject, mail.web_link, mail.received)
        text = f"Subject: {one_line(mail.subject, 200)}\n{one_line(hit.snippet or mail.preview, MAX_SNIPPET_CHARS)}"
        blocks.append(session.block(text, source="email", ref=ref, **mail_attributes(mail, style, own)))
    header = (
        f"{len(hits)} email{'s' if len(hits) != 1 else ''} found. The first three are the best matches, the rest "
        "are newest first. Read one with mail_read and its reference."
    )
    return "\n".join([header, *blocks])


# -- mail_read (G7) ---------------------------------------------------------------------------------------------


async def mail_read(session: ToolSession, ref: str) -> str:
    """One email from an earlier result, as plain text."""
    source = session.source(ref, "email")
    started = time.monotonic()
    message = await _graph(graph_mail.read_message(session.graph, session.user, source.graph_id))
    _log("mail_read", 1, started)
    style, own = await _graph(session.style()), await _graph(session.own_domain())
    mail = message.summary
    body = message.body.strip()
    if len(body) > MAX_BODY_CHARS:
        body = body[:MAX_BODY_CHARS].rstrip() + "\n[The rest of this email is cut.]"
    attributes = mail_attributes(mail, style, own)
    recipients = [*mail.to, *mail.cc]
    if recipients:
        names = ", ".join(_name(a) for a in recipients[:5])
        attributes["to"] = names + (f" and {len(recipients) - 5} more" if len(recipients) > 5 else "")
    text = f"Subject: {one_line(mail.subject, 200)}\n\n{body}"
    return session.block(text, source="email", ref=source.ref, **attributes)


# -- calendar_view (G18) ----------------------------------------------------------------------------------------


async def calendar_view(session: ToolSession, start: str, end: str | None = None) -> str:
    """Meetings from `start` to `end` (dates as YYYY-MM-DD, both included; `end` defaults to `start`)."""
    first = _date(start, "start")
    if first is None:
        raise ToolError("Give a start date as YYYY-MM-DD.")
    last = _date(end, "end") or first
    if last < first:
        raise ToolError("'end' is before 'start'.")
    if (last - first).days + 1 > MAX_DAYS:
        raise ToolError(f"Ask for at most {MAX_DAYS} days at a time.")
    style = await _graph(session.style())
    window = (style.day_start(first), style.day_start(last + timedelta(days=1)))
    started = time.monotonic()
    meetings = await _graph(graph_calendar.calendar_view(session.graph, session.user, *window))
    _log("calendar_view", len(meetings), started)
    days = style.day(first) if first == last else f"{style.day(first)} to {style.day(last)}"
    if not meetings:
        return f"No meetings from {days}."
    me = (await _graph(session.profile())).email.lower()
    refs, lines = [], []
    for meeting in meetings[:MAX_MEETINGS]:
        ref = session.add("meeting", meeting.id, meeting.subject, meeting.web_link, meeting.start)
        refs.append(ref)
        when = "time unknown"
        if meeting.start and meeting.end:
            when = style.span(meeting.start, meeting.end, all_day=meeting.is_all_day, zone=zone_for(meeting.zone))
        organiser = meeting.organizer
        mine = organiser is not None and organiser.email.lower() == me
        parts = [
            ref,
            when,
            one_line(meeting.subject, 100) or "(no subject)",
            "organised by the user" if mine else f"organiser {_name(organiser)}",
            f"{len(meeting.attendees)} invited",
        ]
        if meeting.location:
            parts.append(one_line(meeting.location, 60))
        if meeting.join_url:
            parts.append("online")
        if meeting.is_cancelled:
            parts.append("CANCELLED")
        elif meeting.my_response not in {"", "organizer", "none"}:
            parts.append(f"user's response: {meeting.my_response}")
        lines.append(" · ".join(parts))
    header = f"{len(meetings)} meeting{'s' if len(meetings) != 1 else ''} from {days} (times in {style.zone}):"
    parts = [header, session.block("\n".join(lines), source="calendar", ref=_span(refs))]
    if len(meetings) > MAX_MEETINGS:
        parts.append(f"And {len(meetings) - MAX_MEETINGS} more. Ask for fewer days to see them.")
    return "\n".join(parts)


# -- helpers ----------------------------------------------------------------------------------------------------


async def _graph[T](call: Awaitable[T]) -> T:
    """Graph errors as tool errors. A lost sign-in goes up as it is, so the bot can show the sign-in card."""
    try:
        return await call
    except SignInRequired:
        raise
    except GraphError as error:
        raise _tool_error(error) from None


def _tool_error(error: GraphError) -> ToolError:
    """A short, fixed message: Graph's own message isn't passed on."""
    if error.status == 404:
        return ToolError("That item no longer exists, or the user can't open it.")
    if error.status == 403:
        return ToolError("The user doesn't have access to that in Microsoft 365.")
    if error.status in {429, 503, 504}:
        return ToolError("Microsoft 365 is busy. Try again in a minute.")
    if error.status == 400:
        return ToolError("Microsoft 365 couldn't run that request. Try simpler words or other dates.")
    return ToolError(f"Microsoft 365 returned an error ({error.status}).")


def _working_days(names: tuple[str, ...]) -> str:
    """ "Sunday–Thursday" for a run of days in a row (it may wrap past Sunday), otherwise the days listed."""
    days = sorted({d.lower() for d in names if d.lower() in WEEK}, key=WEEK.index)
    if not days:
        return "not set"
    if len(days) == 1 or len(days) == len(WEEK):
        return ", ".join(d.capitalize() for d in days) if len(days) == 1 else "every day"
    firsts = [d for d in days if WEEK[WEEK.index(d) - 1] not in days]
    if len(firsts) == 1:  # one run of days in a row
        start = WEEK.index(firsts[0])
        return f"{WEEK[start].capitalize()}–{WEEK[(start + len(days) - 1) % 7].capitalize()}"
    return ", ".join(d.capitalize() for d in days)


def _date(value: str | None, name: str) -> date | None:
    if value is None or not value.strip():
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise ToolError(f"'{name}' must be a date as YYYY-MM-DD.") from None


def is_internal(email: str, own_domain: str) -> bool:
    domain = email.rsplit("@", 1)[-1].lower() if "@" in email else ""
    return bool(own_domain) and (domain == own_domain or domain.endswith("." + own_domain))


def _name(address: Address | None) -> str:
    return one_line(address.name or address.email, 80) if address else "unknown"


def _span(refs: list[str]) -> str:
    return refs[0] if len(refs) == 1 else f"{refs[0]}–{refs[-1]}"


def mail_attributes(mail: graph_mail.MailSummary, style: TimeStyle, own: str) -> dict[str, str]:
    sender = mail.sender
    side = "unknown"
    if sender and sender.email:
        side = "internal" if is_internal(sender.email, own) else "external"
    attributes = {"from": _name(sender), "sender": side}
    if mail.received:
        attributes["received"] = style.when(mail.received)
    if mail.has_attachments:
        attributes["attachments"] = "yes"
    if not mail.is_read:
        attributes["unread"] = "yes"
    return attributes


def _log(tool: str, count: int, started: float) -> None:
    log.info("Tool %s -> %s results in %s ms", tool, count, round((time.monotonic() - started) * 1000))
