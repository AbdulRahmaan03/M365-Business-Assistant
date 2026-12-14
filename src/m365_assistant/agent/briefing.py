"""The daily briefing (FR-B1, 03 §7, 06 §6.3): today's meetings and the emails that need the user.

Code picks the meetings and emails; one model call writes a line about each email (the `daily-briefing` skill).
If that call fails or runs out of time, the briefing still comes, with subjects instead of summaries.

Until inbox triage arrives (07 Phase 1 task 6), an email "needs you" when it is unread, not from the user, and
either addressed to them (To) or marked important. Only mail since the start of the previous working day counts.
Important ones come first, then the newest. The briefing is prepared on request for now; the 07:00 job (task 6)
will prepare it ahead.

An email from outside the company whose sender uses a colleague's exact name (the "CEO asks for an urgent
transfer" fraud) gets a ⚠ and its real address (05 S4). The model's summary of it is shown too, so the user sees
what it asks for, but never without the warning.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from ..config import DataClass
from ..graph import GraphError, SignInRequired
from ..graph import calendar as graph_calendar
from ..graph import mail as graph_mail
from ..graph import people as graph_people
from ..graph.calendar import Meeting
from ..graph.mail import MailSummary
from ..llm import LLMError, LLMRouter, Message, Task
from ..security.spotlight import STANDING_INSTRUCTION
from ..text import Language
from ..times import TimeStyle
from ..tools.read import WEEK, is_internal, mail_attributes
from ..tools.session import ToolSession, one_line
from . import replies
from .draft_guard import EMAIL, HIDDEN, LINK
from .schemas import BriefingSummary
from .skills import load_skill
from .time_phrases import normalise

log = logging.getLogger(__name__)

MAX_EMAILS = 5
SUMMARY_MAX_TOKENS = 450
MIN_SUMMARY_SECONDS = 5.0  # don't start the model call with less time than this left
PREVIEW_CHARS = 300
STANDARD_WEEK = frozenset(range(5))  # Monday to Friday, when the mailbox doesn't say


@dataclass(frozen=True, slots=True)
class Briefing:
    text: str
    meetings: list[dict[str, Any]]
    emails: list[dict[str, Any]]
    summarised: bool


async def prepare(
    session: ToolSession, router: LLMRouter, data: DataClass, language: Language, *, deadline: float
) -> Briefing:
    """Gather today's meetings and the emails that need the user, summarise the emails, and write the reply."""
    style = (await session.style()).in_language(language)
    settings = await session.settings()
    profile = await session.profile()
    me = profile.email.lower()
    own = await session.own_domain()
    today = style.today()

    meetings = await graph_calendar.calendar_view(
        session.graph, session.user, style.day_start(today), style.day_start(today + timedelta(days=1))
    )
    since = style.day_start(previous_working_day(today, settings.working_days))
    inbox = await graph_mail.inbox_changes(session.graph, session.user, received_since=since)
    chosen = needs_you(inbox.messages, me)[:MAX_EMAILS]

    meeting_items = [_meeting_item(session, meeting, me) for meeting in meetings]
    borrowed = await borrowed_names(session, chosen, own)
    email_items, refs = [], {}
    for mail in chosen:
        ref = session.add("email", mail.id, mail.subject, mail.web_link, mail.received)
        refs[ref] = mail
        sender = mail.sender
        email_items.append(
            {
                "ref": ref,
                "title": one_line(mail.subject, 120),
                "from": one_line(sender.name or sender.email, 60) if sender else "",
                "external": bool(sender and sender.email and not is_internal(sender.email, own)),
                "when": mail.received.isoformat() if mail.received else "",
                "link": mail.web_link,
                "important": mail.importance == "high",
                "lookalike": sender.email if sender and mail.id in borrowed else "",
                "summary": "",
                "why": "",
            }
        )

    summarised = not refs
    if refs:
        lines = await _summaries(session, router, data, refs, language, deadline)
        if lines is not None:
            summarised = True
            for item in email_items:
                item["summary"], item["why"] = lines.get(item["ref"], ("", ""))
    first_name = one_line(profile.display_name, 60).split(" ")[0] if profile.display_name else ""
    text = briefing_text(meeting_items, email_items, language, style, summarised=summarised, name=first_name)
    return Briefing(text, meeting_items, email_items, summarised)


def previous_working_day(today: date, working_days: tuple[str, ...]) -> date:
    """The last working day before today, from the mailbox's working days (Monday to Friday if not set)."""
    days = {WEEK.index(d.lower()) for d in working_days if d.lower() in WEEK} or STANDARD_WEEK
    day = today - timedelta(days=1)
    for _ in range(7):
        if day.weekday() in days:
            return day
        day -= timedelta(days=1)
    return today - timedelta(days=1)


def needs_you(messages: list[MailSummary], me: str) -> list[MailSummary]:
    """Unread mail to the user (To, or marked important), not from them: important first, then newest."""
    me = me.lower()
    picked = [
        m
        for m in messages
        if not m.is_read
        and m.sender is not None
        and m.sender.email.lower() != me
        and (m.importance == "high" or any(a.email.lower() == me for a in m.to))
    ]
    return sorted(picked, key=lambda m: (m.importance != "high", -(m.received.timestamp() if m.received else 0)))


async def borrowed_names(session: ToolSession, messages: list[MailSummary], own: str) -> set[str]:
    """IDs of emails from outside the company whose sender's name is a colleague's exact name. One directory
    lookup (G2, G3) per name; if a lookup fails, that email just isn't flagged."""
    flagged: set[str] = set()
    checked: dict[str, bool] = {}
    for mail in messages:
        sender = mail.sender
        if sender is None or not sender.email or is_internal(sender.email, own) or sender.name == sender.email:
            continue
        name = normalise(sender.name)
        if name not in checked:
            try:
                people = await graph_people.find_colleagues(session.graph, session.user, sender.name, limit=5)
            except SignInRequired:
                raise
            except GraphError as error:
                log.warning("Sender check skipped: Graph %s", error.status)
                people = []
            checked[name] = any(is_internal(p.email, own) and normalise(p.display_name) == name for p in people)
        if checked[name]:
            flagged.add(mail.id)
    return flagged


# -- the model call --------------------------------------------------------------------------------------------------


async def _summaries(
    session: ToolSession,
    router: LLMRouter,
    data: DataClass,
    refs: dict[str, MailSummary],
    language: Language,
    deadline: float,
) -> dict[str, tuple[str, str]] | None:
    """One line and a reason for each email, or None when the model isn't available or out of time."""
    left = deadline - time.monotonic()
    if left < MIN_SUMMARY_SECONDS:
        return None
    english = (await session.style()).in_language("en")  # the model reads English attributes, as from the tools
    own = await session.own_domain()
    blocks = []
    for ref, mail in refs.items():
        text = f"Subject: {one_line(mail.subject, 200)}\n{one_line(mail.preview, PREVIEW_CHARS)}"
        attributes = mail_attributes(mail, english, own)
        if mail.importance == "high":
            attributes["importance"] = "high"
        blocks.append(session.block(text, source="email", ref=ref, **attributes))
    write_in = "Arabic" if language == "ar" else "English"
    messages = [
        Message("system", f"{load_skill('daily-briefing').body}\n\n{STANDING_INSTRUCTION}"),
        Message("user", f"Language: {write_in}\n\n" + "\n".join(blocks)),
    ]
    try:
        async with asyncio.timeout(left):
            result = await router.generate(
                Task.SUMMARISE, data, messages, schema=BriefingSummary, max_tokens=SUMMARY_MAX_TOKENS, temperature=0.2
            )
    except (LLMError, TimeoutError) as error:
        log.warning("Briefing summaries skipped: %s", type(error).__name__)
        return None
    if not isinstance(result.parsed, BriefingSummary):
        return None
    lines: dict[str, tuple[str, str]] = {}
    for item in result.parsed.top_items:
        if item.ref in refs and item.ref not in lines:  # only references the workflow gave the model, once each
            lines[item.ref] = (safe_line(item.summary, 160), safe_line(item.why, 80))
    return lines


def safe_line(text: str, limit: int) -> str:
    """Model-written text for the reply: one line, no links, addresses or hidden characters (05 §5)."""
    text = HIDDEN.sub("", text)
    text = EMAIL.sub("[address]", LINK.sub("[link]", text))
    return one_line(text, limit)


# -- the reply -------------------------------------------------------------------------------------------------------


def _meeting_item(session: ToolSession, meeting: Meeting, me: str) -> dict[str, Any]:
    ref = session.add("meeting", meeting.id, meeting.subject, meeting.web_link, meeting.start)
    organiser = meeting.organizer
    return {
        "ref": ref,
        "title": one_line(meeting.subject, 100),
        "start": meeting.start.isoformat() if meeting.start else "",
        "end": meeting.end.isoformat() if meeting.end else "",
        "all_day": meeting.is_all_day,
        "zone": meeting.zone,
        "online": bool(meeting.join_url),
        "mine": bool(organiser and organiser.email.lower() == me),
        "organiser": one_line(organiser.name or organiser.email, 60) if organiser else "",
        "response": meeting.my_response,
        "cancelled": meeting.is_cancelled,
        "link": meeting.web_link,
    }


def briefing_text(
    meetings: list[dict[str, Any]],
    emails: list[dict[str, Any]],
    language: Language,
    style: TimeStyle,
    *,
    summarised: bool,
    name: str = "",
) -> str:
    """The briefing as plain text (task 7 turns it into the briefing card)."""
    now = style.local(style.now)
    part = "morning" if now.hour < 12 else "afternoon" if now.hour < 17 else "evening"
    greeting = replies.GREETING[language][part]
    if name:
        greeting += f"{'،' if language == 'ar' else ','} {name}"
    title = f"{greeting} · {style.day(now)}"
    sections = [f"{title}\n{replies.briefing_counts(len(meetings), len(emails), language)}"]

    words = replies.MEETING_WORDS[language]
    overlaps = _overlaps(meetings, style)
    meeting_lines = []
    for item in meetings:
        details = [item["title"] or words["no_subject"]]
        if item["online"]:
            details.append(words["online"])
        details.append(words["yours"] if item["mine"] else item["organiser"])
        if item["cancelled"]:
            details.append(words["cancelled"])
        elif item["response"] == "notResponded":
            details.append(words["not_answered"])
        elif item["response"] == "tentativelyAccepted":
            details.append(words["tentative"])
        elif item["response"] == "declined":
            details.append(words["declined"])
        if item["ref"] in overlaps:
            details.append(words["overlaps"].format(other=overlaps[item["ref"]]))
        line = f"{_meeting_time(item, style, language)} {' · '.join(d for d in details if d)}"
        meeting_lines.append(f"{line}\n   {item['link']}" if item["link"] else line)
    sections.append(f"{replies.MEETINGS[language]}\n" + ("\n".join(meeting_lines) or replies.NO_MEETINGS[language]))

    email_lines = []
    for index, item in enumerate(emails, start=1):
        what = item["summary"] or item["title"] or words["no_subject"]
        sender = f"⚠ {item['from']}" if item.get("lookalike") else item["from"]
        line = f"{index}. {sender}: {what}" if sender else f"{index}. {what}"
        if item["why"]:
            line += f" ({item['why']})"
        when = style.when(datetime.fromisoformat(item["when"])) if item["when"] else ""
        if item.get("lookalike"):
            side = replies.LOOKALIKE[language].format(address=item["lookalike"])
        else:
            side = replies.EXTERNAL[language] if item["external"] else ""
        details = " · ".join(p for p in (when, side) if p)
        if details:
            line += f"\n   {details}"
        email_lines.append(f"{line}\n   {item['link']}" if item["link"] else line)
    mail_section = "\n".join(email_lines) or replies.NOTHING_URGENT[language]
    if emails and not summarised:
        mail_section = f"{replies.NO_SUMMARIES[language]}\n{mail_section}"
    sections.append(f"{replies.NEEDS_YOU[language]}\n{mail_section}")
    return "\n\n".join(sections)


def _meeting_time(item: dict[str, Any], style: TimeStyle, language: Language) -> str:
    if item["all_day"]:
        return replies.MEETING_WORDS[language]["all_day"]
    if not item["start"] or not item["end"]:
        return "–"
    return f"{style.clock(datetime.fromisoformat(item['start']))}–{style.clock(datetime.fromisoformat(item['end']))}"


def _overlaps(meetings: list[dict[str, Any]], style: TimeStyle) -> dict[str, str]:
    """For each timed meeting the user will attend, the subject and start of a later one it runs into."""
    timed = [
        m
        for m in meetings
        if m["start"] and m["end"] and not m["all_day"] and not m["cancelled"] and m["response"] != "declined"
    ]
    timed.sort(key=lambda m: m["start"])
    found: dict[str, str] = {}
    for index, first in enumerate(timed):
        for second in timed[index + 1 :]:
            if datetime.fromisoformat(second["start"]) < datetime.fromisoformat(first["end"]):
                found.setdefault(first["ref"], _label(second, style))
                found.setdefault(second["ref"], _label(first, style))
    return found


def _label(meeting: dict[str, Any], style: TimeStyle) -> str:
    return f"{meeting['title'] or '…'} {style.clock(datetime.fromisoformat(meeting['start']))}"
