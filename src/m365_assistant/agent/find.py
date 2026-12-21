"""Mail "find" (FR-A1 for mail, 06 §3): a list of emails with links, and no written answer.

After the planner, code does the work. It resolves the sender against the directory (asking "Which Ahmed?" when
several people match), turns the time phrase into dates in the user's time zone, and builds the search. No model
reads the results, so a find costs one model call (03 §2).

Everything here returns plain data (strings, lists and dicts), because it goes into the conversation's checkpoint.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from ..graph import mail as graph_mail
from ..graph import people as graph_people
from ..text import Language, visible
from ..times import TimeStyle
from ..tools.read import is_internal
from ..tools.session import ToolSession, one_line
from . import replies
from .schemas import FindPlan, RequestPlan, Source
from .time_phrases import asks_for_latest, drop_latest, means_latest, normalise, parse_time_phrase
from .views import View, item, section, view, view_text

MAX_RESULTS = 10
MAX_OPTIONS = 5
MAX_ANY_WORDS = 8  # words in the fallback search, where any one may match
_ARABIC = re.compile(r"[؀-ۿ]")
_KQL_MARKS = re.compile(r'["():\\]')
_OPERATORS = {"AND", "OR", "NOT", "NEAR", "ONEAR"}
_ORDINALS = {
    "first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4, "fifth": 5, "5th": 5,
    "الاول": 1, "الثاني": 2, "الثالث": 3, "الرابع": 4, "الخامس": 5,
}  # fmt: skip


# -- preparing the search ------------------------------------------------------------------------------------------


async def prepare(
    session: ToolSession, plan: RequestPlan, language: Language, message: str = ""
) -> tuple[dict[str, Any], list[Any]]:
    """The search to run, and the people to choose from when the sender's name matches several. "Latest" asks for
    the newest first wherever it appears, in the time phrase, the keywords or only the message."""
    notes: list[str] = []
    if plan.intent in {"ask", "summarise"}:
        notes.append(replies.ASK_NOTE[language])
    if set(plan.sources) - {"mail"}:
        notes.append(replies.OTHER_SOURCES_NOTE[language])

    style = await session.style()
    span = parse_time_phrase(plan.time_phrase, style.today(), prefer="past")
    if plan.time_phrase and span is None and not means_latest(plan.time_phrase):
        notes.append(replies.UNKNOWN_DATES_NOTE[language].format(phrase=one_line(plan.time_phrase, 60)))

    names = [name for name in (" ".join(p.split()) for p in plan.people) if name]
    sender: dict[str, str] | None = None
    options: list[dict[str, str]] = []
    if names:
        if len(names) > 1:
            notes.append(replies.FIRST_PERSON_ONLY_NOTE[language].format(name=one_line(names[0], 60)))
        found = await people_named(session, names[0], language)
        chosen = pick(names[0], found)
        if chosen is not None:
            sender = {"name": chosen["name"], "email": chosen["email"]}
        elif found:
            options = found[:MAX_OPTIONS]
        else:
            notes.append(replies.NOBODY_NOTE[language].format(name=one_line(names[0], 60)))
            sender = {"name": one_line(names[0], 60), "email": ""}

    keywords = [kept for kept in (drop_latest(keyword) for keyword in plan.keywords) if kept]
    newest_first = (
        means_latest(plan.time_phrase)
        or asks_for_latest(message)
        or any(asks_for_latest(keyword) for keyword in plan.keywords)
    )
    search = {
        "words": search_words(keywords),
        "sender": sender,
        "since": span.start.isoformat() if span else None,
        "until": span.end.isoformat() if span else None,
        "newest_first": newest_first,  # "the latest proposal"
        "notes": notes,
    }
    return search, options


def is_empty(search: dict[str, Any]) -> bool:
    return not search["words"] and not search["sender"] and not search["since"]


def search_words(keywords: list[str]) -> list[str]:
    """The planner's keywords as KQL word groups. For an Arabic request the planner adds each word in English
    too (plan-request skill), so Arabic and English words become two alternatives rather than one search that
    needs both. Words with digits, such as PO-7781, go in both."""
    arabic: list[str] = []
    other: list[str] = []
    shared: list[str] = []
    for keyword in keywords:
        for word in _KQL_MARKS.sub(" ", keyword).split():
            word = word.lstrip("-+")
            if not word or word in _OPERATORS:
                continue
            if any(c.isdigit() for c in word):
                shared.append(word)
            elif _ARABIC.search(word):
                arabic.append(word)
            else:
                other.append(word)
    groups = [group for group in (arabic, other) if group]
    if not groups:
        return [" ".join(_unique(shared))] if shared else []
    return [" ".join(_unique(group + shared)) for group in groups]


async def people_named(session: ToolSession, name: str, language: Language) -> list[dict[str, str]]:
    """Directory matches for a name, people the user works with first. The user themself is left out, unless
    they're the only match."""
    found = await graph_people.find_colleagues(session.graph, session.user, name, limit=MAX_OPTIONS + 1)
    me = (await session.profile()).email.lower()
    own = await session.own_domain()
    others = [person for person in found if person.email.lower() != me] or found
    people = []
    for person in others:
        if is_internal(person.email, own):
            detail = ", ".join(one_line(p, 40) for p in (person.job_title, person.department) if p)
        else:
            detail = one_line(person.company, 40) if person.company else ""
            detail = f"{detail}, {replies.EXTERNAL[language]}" if detail else replies.EXTERNAL[language]
        people.append({"name": one_line(person.display_name, 80), "email": person.email, "detail": detail})
    return people


def pick(name: str, people: list[dict[str, str]]) -> dict[str, str] | None:
    """The person meant, when that's clear: the only match, or the only one whose full name is what was written."""
    if len(people) == 1:
        return people[0]
    wanted = normalise(name)
    exact = [person for person in people if normalise(person["name"]) == wanted]
    return exact[0] if len(exact) == 1 else None


# -- "Which Ahmed?" --------------------------------------------------------------------------------------------------


def option_lines(options: list[dict[str, str]]) -> list[str]:
    return [f"{o['name']} ({o['detail']})" if o.get("detail") else o["name"] for o in options]


def question(name: str, options: list[dict[str, str]], language: Language) -> str:
    lines = option_lines(options)
    return f"{replies.WHICH_PERSON[language].format(name=one_line(name, 60))}\n{replies.numbered(lines)}"


def match_answer(text: str, options: list[dict[str, str]]) -> int | None:
    """The option the user picked: its number ("2", "٢", "the second"), or a name only one option has."""
    answer = normalise(text).removeprefix("the ").removeprefix("number ").removeprefix("رقم ").strip()
    if not answer or len(answer) > 80:
        return None
    number = int(answer) if answer.isdigit() else _ORDINALS.get(answer.removesuffix(" one"))
    if number is not None:
        return number - 1 if 1 <= number <= len(options) else None
    names = [normalise(option["name"]) for option in options]
    exact = [index for index, name in enumerate(names) if name == answer]
    partial = [index for index, name in enumerate(names) if len(answer) >= 3 and answer in name]
    found = exact or partial  # two people with the same name stay unanswered: their number tells them apart
    return found[0] if len(found) == 1 else None


# -- searching -----------------------------------------------------------------------------------------------------


async def search(session: ToolSession, search: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    """The emails found, best matches first, as plain data for the reply and the checkpoint, and whether the
    search had to settle for some of the words. A search needs every word, and the planner sometimes adds one
    ("purchase order" for "PO"), so when nothing has them all, any one of them may match."""
    hits = await _search_mail(session, search, search["words"])
    some_words = False
    if not hits and (each_word := any_word_groups(search["words"])):
        hits = await _search_mail(session, search, each_word)
        some_words = bool(hits)
    own = await session.own_domain()
    results = []
    for hit in hits:
        mail = hit.summary
        ref = session.add("email", mail.id, mail.subject, mail.web_link, mail.received)
        who = mail.sender
        results.append(
            {
                "ref": ref,
                "title": one_line(mail.subject, 120),
                "from": one_line(who.name or who.email, 60) if who else "",
                "external": bool(who and who.email and not is_internal(who.email, own)),
                "when": mail.received.isoformat() if mail.received else "",
                "link": mail.web_link,
            }
        )
    if search.get("newest_first"):
        results.sort(key=lambda r: datetime.fromisoformat(r["when"]).timestamp() if r["when"] else 0.0, reverse=True)
    return results, some_words


def any_word_groups(groups: list[str]) -> list[str]:
    """Each word on its own, as alternatives, for the fallback search. Empty when there's only one word."""
    words = _unique([word for group in groups for word in group.split()])
    return words[:MAX_ANY_WORDS] if len(words) > 1 else []


async def _search_mail(session: ToolSession, search: dict[str, Any], words: list[str]) -> list[graph_mail.MailHit]:
    sender = search["sender"] or {}
    return await graph_mail.search_mail(
        session.graph,
        session.user,
        words,
        sender=sender.get("email") or sender.get("name") or None,
        since=_day(search["since"]),
        until=_day(search["until"]),
        size=MAX_RESULTS,
    )


def results_text(results: list[dict[str, Any]], search: dict[str, Any], language: Language, style: TimeStyle) -> str:
    """The reply as plain text, drawn from the same view as the results card."""
    return view_text(results_view(results, search, language, style))


def results_view(results: list[dict[str, Any]], search: dict[str, Any], language: Language, style: TimeStyle) -> View:
    notes = list(search["notes"])
    if not results:
        return view(notes=[*notes, replies.NO_RESULTS[language]])
    header = [replies.emails_found(len(results), language)]
    if search["sender"]:
        header.append(replies.FROM[language].format(who=search["sender"]["name"]))
    first, last = _day(search["since"]), _day(search["until"])
    if first and last:
        header.append(style.day(first) if first == last else f"{style.day(first)} – {style.day(last)}")
    items = []
    for index, result in enumerate(results, start=1):
        when = style.when(datetime.fromisoformat(result["when"])) if result["when"] else ""
        external = replies.EXTERNAL[language] if result["external"] else ""
        details = " · ".join(part for part in (result["from"], when, external) if part)
        title = result["title"] or replies.MEETING_WORDS[language]["no_subject"]
        items.append(item(f"{index}.", title, details=details, link=result["link"]))
    return view(" · ".join(header), notes=notes, sections=[section(items, inline=True)])


def _day(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _unique(words: list[str]) -> list[str]:
    seen: set[str] = set()
    kept = []
    for word in words:
        if word.casefold() not in seen:
            seen.add(word.casefold())
            kept.append(word)
    return kept


# -- the find fast path (03 §3) -------------------------------------------------------------------------------------
# A message that clearly asks to find an email, file or chat skips the planner, and the find-request skill only picks
# out what to search for. Anything less clear goes to the planner, which is slower but decides everything: a verb that
# can mean something else ("show me my day", "find a time", "find out"), "show" or "where" without a document, the
# calendar, tasks, follow-ups and memory, a summary, a second action ("and reply"), or only a pronoun ("find it"). A
# wrong turn here can only show search results instead of another answer: the fast path has no other tool. The
# patterns are written as `_plain` leaves text: lower case, no Arabic vowel marks, «ا» for «أ», «إ» and «آ», «ي» for
# «ى» and «ه» for «ة». Checked on the eval datasets by `python -m evals run find`.

FAST_MAX_CHARS = 200
_MARKS = re.compile("[\u064b-\u0652\u0670\u0640]")  # Arabic vowel marks, shadda, dagger alef and tatweel
_LETTERS = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه", "\u2019": "'"})
_WORD = re.compile(r"\w+")
_POLITE = re.compile(
    r"^(?:(?:please|pls|plz|kindly|hey|hi|hello|can you|could you|would you|will you|"
    r"لو سمحت|من فضلك|رجاء|ممكن|هل يمكنك|هل ممكن)[\s,،]+)+"
)
_FIND = re.compile(  # verbs that only mean "find"
    r"^(?:(?:help me |i need to |i want to )?find(?: me)?|search(?: for)?|look (?:for|up)|locate|"
    r"(?:i'm |i am )?looking for|ابحث(?:ي)?(?: لي)?(?: عن)?|دور(?:ي)?(?: لي)?(?: علي| عن)?|جد(?:ي)? لي)\b"
)
_SHOW = re.compile(  # verbs that can mean something else, so a document must be named too
    r"^(?:show(?: me)?|pull up|get me|bring up|where(?:'s| is| are)|where can i find|"
    r"اعرض(?:ي)?(?: لي)?|ارني|اريني|وريني|اين|وين|فين)\b"
)
_NOT_FAST = re.compile(
    r"^find out\b|\b(?:a time|time slots?|slots?|free|availability|available|time to meet)\b"
    r"|\b(?:meetings?|calendar|appointments?|invites?|invitations?|agenda|events?|calls?|webinars?|workshops?|"
    r"trainings?|sessions?|town ?halls?)\b"
    r"|\b(?:summari[sz]e|summary|tasks?|to-?dos?|reminders?|remind|promised?|owe|follow[- ]?ups?|remember|forget|"
    r"memory|my day|my week|on my plate|briefing|(?:hasn't|haven't|has not|have not|didn't|did not) "
    r"(?:replied|reply|responded|answered))\b"
    r"|(?:\band|\bthen|[,;&])\s+(?:also\s+)?(?:please\s+)?(?:reply|respond|send|forward|draft|write|email|schedule|"
    r"book|cancel|decline|accept|move|reschedule|remind|create|add|share|invite|tell|ask|delete|open|summari[sz]e|"
    r"translate)\b"
    r"|وقت|موعد|متاح|اجتماع|تقويم|دعوه|فعاليه|ورشه|مكالمه|لخص|ملخص|تلخيص|مهام|مهمه|تذكير|تذكر|وعدت|متابعه"
    r"|(?:\sو|\sثم\s+|،\s*)(?:رد علي|ارسل|حول|اكتب|الغ|اخبر|احذف|شارك|اجب)"
)


def _plain(text: str) -> str:
    """The message as the patterns read it (see above), in single spaces and without end punctuation."""
    text = _MARKS.sub("", visible(text).casefold()).translate(_LETTERS)
    return " ".join(text.split()).rstrip(" .!?؟،")


def _plain_set(words: str) -> frozenset[str]:
    return frozenset(_plain(word) for word in words.split())


_DOCUMENTS = _plain_set(
    "file files document documents doc docs report reports invoice invoices plan plans proposal proposals quote "
    "quotes quotation contract contracts agreement policy presentation deck slides spreadsheet sheet pdf memo email "
    "emails mail message messages attachment attachments form brochure catalogue catalog handbook manual minutes "
    "notes statement receipt letter template chat thread "
    "ملف ملفات مستند مستندات وثيقة تقرير فاتورة فواتير خطة عرض عقد اتفاقية سياسة جدول كتيب دليل رسالة رسائل بريد "
    "مرفق محضر إيصال خطاب نموذج محادثة"
)
_FILES = _plain_set(
    "file files document documents doc docs report reports presentation deck slides spreadsheet sheet excel pdf "
    "powerpoint plan handbook manual brochure booklet template "
    "ملف ملفات مستند مستندات وثيقة تقرير كتيب دليل خطة"
)
_CHATS = _plain_set("chat chats conversation teams محادثة محادثات دردشة")
# Words that say nothing to search for: a request needs at least one other word.
_EMPTY = _plain_set(
    "the a an my me our your his her their for about from to of in on with that this it them those these him one "
    "ones all any some there is are was were i we you email emails mail message messages file files document "
    "documents doc docs attachment attachments chat chats thread latest last recent new newest "
    "عن من في لي على إلى مع هذا هذه ذلك تلك عنه عنها عنهم له لها كل التي الذي اللي ملف ملفات مستند مستندات رسالة "
    "رسائل بريد مرفق مرفقات محادثة آخر أحدث جديد"
)


def _forms(word: str) -> set[str]:
    """A word, and the word without the Arabic prefixes «و», «ب», «ل», «ف», «ك» and the article «ال»."""
    forms = {word}
    for _ in range(2):
        for form in list(forms):
            if form.startswith("ال") and len(form) > 3:
                forms.add(form[2:])
            if form[:1] in {"و", "ب", "ل", "ف", "ك"} and len(form) > 3:
                forms.add(form[1:])
    return forms


def _names(text: str, words: frozenset[str]) -> bool:
    return any(_forms(word) & words for word in _WORD.findall(text))


def is_find_request(text: str) -> bool:
    """A message that clearly asks to find an email, file or chat, so it can skip the planner (the fast path)."""
    said = _POLITE.sub("", _plain(text))
    if not said or len(said) > FAST_MAX_CHARS or _NOT_FAST.search(said):
        return False
    if found := _FIND.match(said):
        rest = said[found.end() :]
    elif found := _SHOW.match(said):
        rest = said[found.end() :]
        if not _names(rest, _DOCUMENTS):
            return False  # "show me my day", "where is Ahmed?": the planner decides
    else:
        return False
    return any(len(word) > 1 and not _forms(word) & _EMPTY for word in _WORD.findall(rest))


def sources_named(text: str) -> list[Source]:
    """Where a find request says to look: mail always (Phase 1 searches mail), and files or chats when named, so
    the reply can say those come later, as it does after the planner."""
    said = _plain(text)
    sources: list[Source] = ["mail"]
    if _names(said, _FILES):
        sources.append("files")
    if _names(said, _CHATS):
        sources.append("chats")
    return sources


def as_plan(found: FindPlan, text: str, language: Language) -> RequestPlan:
    """The fast path's FindPlan as the RequestPlan the find workflow takes. Code supplies the intent, the language
    (06 §9) and the sources; a clear request needs no question, so confidence is the planner's usual 0.9."""
    return RequestPlan(
        intent="find",
        language=language,
        people=found.people,
        time_phrase=found.time_phrase,
        sources=sources_named(text),
        keywords=found.keywords,
        target=None,
        confidence=0.9,
    )
