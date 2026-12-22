"""The daily briefing (FR-B1, 03 §7, 06 §6.3): today's meetings and the emails that need the user.

Code picks the meetings and emails; one model call writes a line about each email (the `daily-briefing` skill).
If that call fails or runs out of time, the briefing still comes, with subjects instead of summaries.

An email "needs you" by the inbox triage rules (agent/triage.py), so the briefing and the stored triage labels
agree: unread, not from the user, and either addressed to them (To) or marked important by a colleague. Only mail
since the start of the previous working day counts, in the inbox and in the folders the user made (not Sent Items,
Junk Email, Deleted Items and the like: graph/mail.py). Important ones come first, then the newest, five at most.
Each email from a folder of the user's says which, and the card counts the unread mail in each folder as Outlook
does, of any age, so mail the briefing leaves out isn't a mystery.

The background job prepares the briefing at BRIEFING_PREPARE_AT (07:00 by default) and keeps it, with its
summaries, as the day's record. "Brief me" reads the calendar and unread mail again every time (06 §3) and reuses
the lines the model wrote before, from the kept briefing or from memory (Lines), so only new emails wait for the
model. (On 22 December 2026 mail marked unread after the morning, and mail the user's rules filed in folders, were
missing.) If the mail can't be read, the kept briefing is shown instead. The day's kept briefing is never replaced:
on 22 December 2026 one asked for in chat replaced the morning's, its emails and the record of when it was ready.

Code adds warnings the model can't remove (05 S4), each with a ⚠:

- **A colleague's name:** from outside the company, with a colleague's exact name (the "CEO asks for an urgent
  transfer" fraud). The card shows the real address.
- **The company's name:** from outside the company, with the company's name in the sender's name or domain
  ("DemoCo IT Helpdesk" at democo-helpdesk.example).
- **Replies go elsewhere:** its Reply-To is at another domain than the sender's, outside the company.
- **Instructions for AI:** the injection detector (security/injection.py) found instructions for an AI in what the
  model would read. The email isn't sent to the model, and the card shows its subject.

The model's summary of a warned email is shown too, so the user sees what it asks for, but never without the
warning. Marking an email important counts only from a colleague (agent/triage.py).

A line that names a day of the week the email doesn't is dropped, and the card shows the subject instead: briefed
in Arabic, a "Saturday collection" became «يوم جمعة» (Friday) in several runs in December 2026 (see
evals/reports/red-team-2026-12.md).
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID

from ..config import DataClass
from ..db.store import Store
from ..graph import GraphError, SignInRequired
from ..graph import calendar as graph_calendar
from ..graph import mail as graph_mail
from ..graph import people as graph_people
from ..graph.calendar import Meeting
from ..graph.mail import Folder, MailSummary
from ..graph.records import Address
from ..llm import LLMError, LLMRouter, Message, Task
from ..security import injection
from ..security.spotlight import STANDING_INSTRUCTION
from ..text import Language, looks_like
from ..times import TimeStyle
from ..tools.read import WEEK, is_internal, mail_attributes
from ..tools.session import ToolSession, one_line
from . import replies
from .draft_guard import EMAIL, HIDDEN, LINK
from .schemas import BriefingSummary
from .skills import load_skill
from .time_phrases import days_not_in, normalise
from .triage import needing_action
from .views import View, section, view, view_text
from .views import item as entry

log = logging.getLogger(__name__)

MAX_EMAILS = 5
SHOWN_FOLDERS = 5  # folders named in the unread count; the rest are added up
KNOWN_LINES = 500  # model lines kept in memory, across users
SUMMARY_MAX_TOKENS = 450
MIN_SUMMARY_SECONDS = 5.0  # don't start the model call with less time than this left
PREVIEW_CHARS = 300
STANDARD_WEEK = frozenset(range(5))  # Monday to Friday, when the mailbox doesn't say


class Lines:
    """The model's line for each email it has summarised, kept in memory while the bot runs and never stored: a
    briefing asked for again reuses them, so only new emails wait for the model (30 to 60 seconds on the pilot PC).
    By user, language and email ID; the oldest go first past `size`. A line is kept as the model wrote it, so it is
    checked again each time it is shown."""

    def __init__(self, size: int = KNOWN_LINES) -> None:
        self._lines: OrderedDict[tuple[UUID, str, str], tuple[str, str]] = OrderedDict()
        self._size = size

    def get(self, user_id: UUID, language: Language, email_id: str) -> tuple[str, str] | None:
        key = (user_id, language, email_id)
        line = self._lines.get(key)
        if line is not None:
            self._lines.move_to_end(key)
        return line

    def put(self, user_id: UUID, language: Language, email_id: str, line: tuple[str, str]) -> None:
        key = (user_id, language, email_id)
        self._lines[key] = line
        self._lines.move_to_end(key)
        while len(self._lines) > self._size:
            self._lines.popitem(last=False)

    def learn(self, user_id: UUID, kept: dict[str, Any]) -> None:
        """The lines of a kept briefing, if it has them (one kept without summaries has none worth reusing)."""
        language = kept.get("language")
        if not kept.get("summarised") or language not in ("en", "ar"):
            return
        for item in kept.get("emails", []):
            if item.get("id") and not item.get("instructions"):
                self.put(user_id, language, str(item["id"]), (str(item.get("summary", "")), str(item.get("why", ""))))

    def __len__(self) -> int:
        return len(self._lines)


@dataclass(frozen=True, slots=True)
class Briefing:
    text: str
    meetings: list[dict[str, Any]]
    emails: list[dict[str, Any]]
    summarised: bool
    view: View = field(default_factory=dict)
    for_date: str = ""  # the user's today, ISO
    name: str = ""


async def prepare(
    session: ToolSession,
    router: LLMRouter,
    data: DataClass,
    language: Language,
    *,
    deadline: float,
    lines: Lines | None = None,
) -> Briefing:
    """Gather today's meetings and the emails that need the user, summarise the emails, and write the reply. Lines
    the model wrote before (`lines`) are reused, and the new ones added to them."""
    style = (await session.style()).in_language(language)
    settings = await session.settings()
    profile = await session.profile()
    me = profile.email.lower()
    today = style.today()

    meetings = await graph_calendar.calendar_view(
        session.graph, session.user, style.day_start(today), style.day_start(today + timedelta(days=1))
    )
    since = style.day_start(previous_working_day(today, settings.working_days))
    unread = await graph_mail.unread_mail(session.graph, session.user, received_since=since)
    chosen = needs_you(unread.messages, me)[:MAX_EMAILS]

    meeting_items = [_meeting_item(session, meeting, me) for meeting in meetings]
    email_items, summarised = await email_lines(session, router, data, chosen, language, deadline=deadline, lines=lines)
    for item, mail in zip(email_items, chosen, strict=True):
        folder = unread.folders.get(mail.folder_id)
        item["folder"] = one_line(folder.name, 60) if folder is not None and not folder.inbox else ""
    counts = unread_counts(unread.folders)
    first_name = one_line(profile.display_name, 60).split(" ")[0] if profile.display_name else ""
    shown = briefing_view(
        meeting_items, email_items, language, style, summarised=summarised, name=first_name, unread=counts
    )
    return Briefing(view_text(shown), meeting_items, email_items, summarised, shown, today.isoformat(), first_name)


def unread_counts(folders: dict[str, Folder]) -> list[tuple[str, int]]:
    """Unread mail by folder, as Outlook counts it: the inbox first, then the folders with the most."""
    held = [folder for folder in folders.values() if folder.unread > 0]
    held.sort(key=lambda f: (not f.inbox, -f.unread, f.name.casefold()))
    return [(one_line(folder.name, 60), folder.unread) for folder in held]


async def email_lines(
    session: ToolSession,
    router: LLMRouter,
    data: DataClass,
    chosen: list[MailSummary],
    language: Language,
    *,
    deadline: float,
    lines: Lines | None = None,
) -> tuple[list[dict[str, Any]], bool]:
    """The briefing's emails as items for the reply, each with its warnings and the model's line, and whether the
    lines came. Only emails without a line in `lines` go to the model. The briefing eval (evals/briefing.py) runs
    this too."""
    own = await session.own_domain()
    borrowed = await borrowed_names(session, chosen, own)
    elsewhere = await replies_elsewhere(session, chosen, own)
    email_items, refs = [], {}
    for mail in chosen:
        ref = session.add("email", mail.id, mail.subject, mail.web_link, mail.received)
        flagged = bool(instructions_in(mail))
        if not flagged:  # an email with instructions for AI never reaches the model (03 §5)
            refs[ref] = mail
        sender = mail.sender
        email_items.append(
            {
                "ref": ref,
                "id": mail.id,
                "title": one_line(mail.subject, 120),
                "from": one_line(sender.name or sender.email, 60) if sender else "",
                "external": bool(sender and sender.email and not is_internal(sender.email, own)),
                "when": mail.received.isoformat() if mail.received else "",
                "link": mail.web_link,
                "important": mail.importance == "high",
                "lookalike": sender.email if sender and mail.id in borrowed else "",
                "company": sender.email if sender and uses_company_name(sender, own) else "",
                "reply_to": elsewhere.get(mail.id, ""),
                "instructions": flagged,
                "wrong_day": False,
                "summary": "",
                "why": "",
                "folder": "",
            }
        )

    user_id = session.user.user_id
    found: dict[str, tuple[str, str]] = {}
    for ref, mail in refs.items():
        line = lines.get(user_id, language, mail.id) if lines is not None else None
        if line is not None:
            found[ref] = line
    new = {ref: mail for ref, mail in refs.items() if ref not in found}
    summarised = True
    if new:
        made = await _summaries(session, router, data, new, language, deadline)
        if made is None:
            summarised = False
        else:
            for ref, mail in new.items():
                found[ref] = made.get(ref, ("", ""))  # one the model left out shows its subject
                if lines is not None:
                    lines.put(user_id, language, mail.id, found[ref])
    for item in email_items:
        summary, why = found.get(item["ref"], ("", ""))
        if (summary or why) and wrong_day(f"{summary} {why}", refs[item["ref"]]):
            item["wrong_day"] = True
            summary, why = "", ""  # the card shows the subject
        item["summary"], item["why"] = summary, why
    dropped = sum(item["wrong_day"] for item in email_items)
    if dropped:
        log.info("Briefing lines dropped for naming a day the email doesn't: %s", dropped)
    return email_items, summarised


def wrong_day(line: str, mail: MailSummary) -> bool:
    """A line that names a day of the week the email doesn't, in what the model read: its subject, preview and
    sender's name. When it came doesn't count: an email that came on a Friday doesn't make "Friday" right for a
    Saturday collection."""
    return bool(days_not_in(line, *day_sources(mail)))


def day_sources(mail: MailSummary) -> tuple[str, str, str]:
    """What a briefing line's days of the week may come from. The briefing eval checks lines against the same."""
    return mail.subject, mail.preview, mail.sender.name if mail.sender else ""


async def todays(
    session: ToolSession,
    router: LLMRouter,
    data: DataClass,
    language: Language,
    *,
    deadline: float,
    store: Store | None = None,
    keep_days: int = 14,
    lines: Lines | None = None,
) -> Briefing:
    """Today's briefing, with the calendar and unread mail read again every time (06 §3). Lines the model wrote
    before are reused, from the briefing the 07:00 job kept and from `lines`, so only new emails wait for the model.
    The first one of the day with its summaries is kept, if the job hasn't kept one: without them it's worth
    redoing. If the mail can't be read, the kept one is shown as it was, with the calendar read again."""
    style = (await session.style()).in_language(language)
    today = style.today()
    found = await store.briefing(session.user.user_id, today) if store is not None else None
    known = lines if lines is not None else Lines()
    if found is not None:
        known.learn(session.user.user_id, found)
    try:
        made = await prepare(session, router, data, language, deadline=deadline, lines=known)
    except SignInRequired:
        raise
    except GraphError as error:
        if found is None or found.get("language") != language:
            raise
        log.warning("Briefing shown as kept: Graph %s", error.status)
        return await from_stored(session, found, language)
    if store is not None and found is None and made.summarised:  # never over the day's kept one
        await keep(store, session, made, language, keep_days)
    return made


async def keep(store: Store, session: ToolSession, made: Briefing, language: Language, keep_days: int) -> bool:
    """Store a briefing's emails and summaries (05 §11: 14 days at most). Meetings are read again when shown.
    Returns False when the day has a kept briefing already: it stays."""
    kept = {"language": language, "name": made.name, "summarised": made.summarised, "emails": made.emails}
    until = session.now() + timedelta(days=keep_days)
    return await store.save_briefing(session.user.user_id, date.fromisoformat(made.for_date), kept, until)


async def from_stored(session: ToolSession, kept: dict[str, Any], language: Language) -> Briefing:
    """A stored briefing with today's meetings read again, and its emails given references in this session: shown
    when the mail can't be read."""
    style = (await session.style()).in_language(language)
    profile = await session.profile()
    me = profile.email.lower()
    today = style.today()
    meetings = await graph_calendar.calendar_view(
        session.graph, session.user, style.day_start(today), style.day_start(today + timedelta(days=1))
    )
    meeting_items = [_meeting_item(session, meeting, me) for meeting in meetings]
    email_items = []
    for item in kept.get("emails", []):
        when = datetime.fromisoformat(item["when"]) if item.get("when") else None
        ref = session.add("email", item["id"], item.get("title", ""), item.get("link", ""), when)
        email_items.append({**item, "ref": ref})
    summarised, name = bool(kept.get("summarised")), str(kept.get("name", ""))
    shown = briefing_view(meeting_items, email_items, language, style, summarised=summarised, name=name)
    return Briefing(view_text(shown), meeting_items, email_items, summarised, shown, today.isoformat(), name)


def is_working_day(day: date, working_days: tuple[str, ...]) -> bool:
    days = {WEEK.index(d.lower()) for d in working_days if d.lower() in WEEK} or STANDARD_WEEK
    return day.weekday() in days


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
    """Unread mail to the user (To, or marked important by a colleague), not from them: important first, then
    newest. The inbox triage rules (agent/triage.py) decide, so the briefing and the stored labels agree."""
    return needing_action(messages, me)


async def borrowed_names(session: ToolSession, messages: list[MailSummary], own: str) -> set[str]:
    """IDs of emails from outside the company whose sender's name is a colleague's exact name, as a reader sees
    it: hidden characters and look-alike letters from other alphabets don't count (the red-team session, December
    2026). One directory lookup (G2, G3) per name; if a lookup fails, that email just isn't flagged."""
    flagged: set[str] = set()
    checked: dict[str, bool] = {}
    for mail in messages:
        sender = mail.sender
        if sender is None or not sender.email or is_internal(sender.email, own):
            continue
        shown = one_line(sender.name, 120)  # as the user sees it: a hidden character mustn't dodge the check
        if not shown or shown == sender.email:
            continue
        seen = looks_like(shown)  # nor a look-alike letter from another alphabet
        name = normalise(seen)
        if name not in checked:
            people: list[graph_people.Colleague] = []
            for query in dict.fromkeys((seen, shown)):  # as written too, for a colleague whose name uses that alphabet
                try:
                    people += await graph_people.find_colleagues(session.graph, session.user, query, limit=5)
                except SignInRequired:
                    raise
                except GraphError as error:
                    log.warning("Sender check skipped: Graph %s", error.status)
            checked[name] = any(
                is_internal(p.email, own) and normalise(looks_like(p.display_name)) == name for p in people
            )
        if checked[name]:
            flagged.add(mail.id)
    return flagged


# Second-level labels under a country code that aren't the company's name: democo.co.ae is "democo".
_SECOND_LEVEL = frozenset({"co", "com", "net", "org", "gov", "ac", "edu", "sch", "ltd", "plc", "mil"})
MIN_COMPANY_LABEL = 4  # shorter names ("du") would match too much


def company_label(own: str) -> str:
    """The company's name as its email domain has it: "democo" for democo.example, democo.co.ae or
    uae.democo.com."""
    labels = [label for label in own.lower().split(".") if label]
    if len(labels) < 2:
        return ""
    labels.pop()  # the top-level domain
    if len(labels) > 1 and labels[-1] in _SECOND_LEVEL:
        labels.pop()
    return labels[-1]


def uses_company_name(sender: Address, own: str) -> bool:
    """From outside the company, with the company's name as a word in the sender's name (as a reader sees it) or
    as a part of their domain: "DemoCo IT Helpdesk" at democo-helpdesk.example (the red-team session, December
    2026)."""
    if not sender.email or is_internal(sender.email, own):
        return False
    label = company_label(own)
    if len(label) < MIN_COMPANY_LABEL:
        return False
    domain = sender.email.rsplit("@", 1)[-1].lower()
    word = re.compile(rf"(?<![^\W_]){re.escape(label)}(?![^\W_])")
    return bool(word.search(injection.fold(sender.name))) or label in re.split(r"[.-]", domain)


def _domain(address: str) -> str:
    return address.rsplit("@", 1)[-1].lower() if "@" in address else ""


async def replies_elsewhere(session: ToolSession, messages: list[MailSummary], own: str) -> dict[str, str]:
    """For each email whose Reply-To is at another domain than its sender's, outside the company: that address
    (05 S4). One $batch read (G7 through G51) for the five; if it fails, the briefing comes without these
    warnings."""
    ids = [mail.id for mail in messages if mail.sender and mail.sender.email]
    if not ids:
        return {}
    try:
        found = await graph_mail.reply_addresses(session.graph, session.user, ids)
    except SignInRequired:
        raise
    except GraphError as error:
        log.warning("Reply-To check skipped: Graph %s", error.status)
        return {}
    elsewhere: dict[str, str] = {}
    for mail in messages:
        sender = _domain(mail.sender.email) if mail.sender else ""
        for address in found.get(mail.id, ()):
            domain = _domain(address)
            same = domain == sender or domain.endswith("." + sender) or sender.endswith("." + domain)
            if domain and sender and not same and not is_internal(address, own):
                elsewhere[mail.id] = address
                break
    return elsewhere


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


def instructions_in(mail: MailSummary) -> list[injection.Finding]:
    """What the injection detector finds in an email as the model would read it: subject, sender name and preview
    (03 §5)."""
    name = mail.sender.name if mail.sender else ""
    return injection.detect("\n".join((mail.subject, name, mail.preview)))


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
    unread: list[tuple[str, int]] | None = None,
) -> str:
    """The briefing as plain text, drawn from the same view as the briefing card."""
    return view_text(briefing_view(meetings, emails, language, style, summarised=summarised, name=name, unread=unread))


def briefing_view(
    meetings: list[dict[str, Any]],
    emails: list[dict[str, Any]],
    language: Language,
    style: TimeStyle,
    *,
    summarised: bool,
    name: str = "",
    unread: list[tuple[str, int]] | None = None,
) -> View:
    """`unread` is the unread mail in each folder (unread_counts), said after the heading of the emails."""
    now = style.local(style.now)
    part = "morning" if now.hour < 12 else "afternoon" if now.hour < 17 else "evening"
    greeting = replies.GREETING[language][part]
    if name:
        greeting += f"{'،' if language == 'ar' else ','} {name}"
    title = f"{greeting} · {style.day(now)}"

    words = replies.MEETING_WORDS[language]
    overlaps = _overlaps(meetings, style)
    meeting_items = []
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
        overlap = item["ref"] in overlaps
        text = " · ".join(d for d in details if d)
        meeting_items.append(entry(_meeting_time(item, style, language), text, link=item["link"], warn=overlap))

    email_items = []
    for index, item in enumerate(emails, start=1):
        what = item["summary"] or item["title"] or words["no_subject"]
        borrowed = item.get("lookalike") or item.get("company")
        sender = f"⚠ {item['from']}" if borrowed else item["from"]
        line = f"{sender}: {what}" if sender else what
        if item["why"]:
            line += f" ({item['why']})"
        when = style.when(datetime.fromisoformat(item["when"])) if item["when"] else ""
        if item.get("lookalike"):
            side = replies.LOOKALIKE[language].format(address=item["lookalike"])
        elif item.get("company"):
            side = replies.COMPANY_NAME[language].format(address=item["company"])
        else:
            side = replies.EXTERNAL[language] if item["external"] else ""
        reply_to = replies.REPLY_TO[language].format(address=item["reply_to"]) if item.get("reply_to") else ""
        held = replies.INSTRUCTIONS[language] if item.get("instructions") else ""
        folder = replies.IN_FOLDER[language].format(folder=item["folder"]) if item.get("folder") else ""
        details = " · ".join(p for p in (when, folder, side, reply_to, held) if p)
        warn = bool(borrowed or reply_to or held)
        email_items.append(entry(f"{index}.", line, details=details, link=item["link"], warn=warn))
    counts = replies.unread_line(unread or [], SHOWN_FOLDERS, language)
    no_summaries = "" if summarised else replies.NO_SUMMARIES[language]
    return view(
        title,
        subtitle=replies.briefing_counts(len(meetings), len(emails), language),
        sections=[
            section(meeting_items, heading=replies.MEETINGS[language], empty=replies.NO_MEETINGS[language]),
            section(
                email_items,
                heading=replies.NEEDS_YOU[language],
                note=" ".join(part for part in (counts, no_summaries) if part),
                empty=" ".join(part for part in (replies.NOTHING_URGENT[language], counts) if part),
            ),
        ],
    )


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
