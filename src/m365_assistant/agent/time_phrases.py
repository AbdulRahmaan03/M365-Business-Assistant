"""Time phrases as the user wrote them ("last week", "since Monday", "الأسبوع الماضي") turned into dates (FR-A5, 03 §7).

The planner copies the phrase; this code does the date maths, in the user's time zone, so the model never does.

- **Weeks run Monday to Sunday,** and the weekend is Saturday and Sunday (the UAE week, 01 FR-A5).
- **A bare weekday or date** means the most recent one when looking back (mail), or the next one when looking ahead
  (meetings): the caller says which with `prefer`.
- **"last 3 days"** includes today: the three days ending today. **"since Monday"** runs from Monday to today.
- **Anything else returns None,** and the caller tells the user it searched all dates instead of guessing.
"""

from __future__ import annotations

import re
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from ..text import looks_like, visible

type Prefer = Literal["past", "future"]

MAX_PHRASE = 80
RECENT_DAYS = 14  # "recently"
FEW_DAYS = 7  # "the last few days"


@dataclass(frozen=True, slots=True)
class DateRange:
    start: date
    end: date  # included

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1


# -- vocabulary (normalised: lower case; Arabic without diacritics, with one alef, ي for ى and ه for ة) --------------

WEEKDAYS = {
    "monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1, "wednesday": 2, "wed": 2, "thursday": 3, "thu": 3,
    "thur": 3, "thurs": 3, "friday": 4, "fri": 4, "saturday": 5, "sat": 5, "sunday": 6, "sun": 6,
    "الاثنين": 0, "الاتنين": 0, "اثنين": 0, "الثلاثاء": 1, "ثلاثاء": 1, "الاربعاء": 2, "اربعاء": 2, "الخميس": 3,
    "خميس": 3, "الجمعه": 4, "جمعه": 4, "السبت": 5, "سبت": 5, "الاحد": 6, "احد": 6,
}  # fmt: skip
# Days of the week in running text, such as an email or a briefing line. Only unambiguous forms count there: a bare
# «احد» means "one", «اثنين» "two", and «خميس» is also a name. A bare «جمعه» counts only after «يوم» ("day"), because
# «جمعة» (Juma) is a common name in the Gulf; with the article, «الجمعه» is always Friday.
TEXT_WEEKDAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
    "الاثنين": 0, "الاتنين": 0, "الثلاثاء": 1, "ثلاثاء": 1, "الاربعاء": 2, "اربعاء": 2, "الخميس": 3, "الجمعه": 4,
    "السبت": 5, "سبت": 5, "الاحد": 6,
}  # fmt: skip
SHORT_WEEKDAYS = {
    "mon": 0,
    "tue": 1,
    "tues": 1,
    "wed": 2,
    "thu": 3,
    "thur": 3,
    "thurs": 3,
    "fri": 4,
    "sat": 5,
    "sun": 6,
}
_PREFIXES = "وفبكل"  # Arabic's one-letter prefixes: and, so, with, like, for
_TOKEN = re.compile(r"\w+")  # words, so "Mon-Fri" and "Sat/Sun" are two each

MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3, "april": 4, "apr": 4, "may": 5,
    "june": 6, "jun": 6, "july": 7, "jul": 7, "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12,
    "يناير": 1, "فبراير": 2, "مارس": 3, "ابريل": 4, "مايو": 5, "يونيو": 6, "يوليو": 7, "اغسطس": 8, "سبتمبر": 9,
    "اكتوبر": 10, "نوفمبر": 11, "ديسمبر": 12,
}  # fmt: skip
NUMBERS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "couple": 2, "couple of": 2,
    "واحد": 1, "اثنين": 2, "اثنان": 2, "ثلاث": 3, "ثلاثه": 3, "اربع": 4, "اربعه": 4, "خمس": 5, "خمسه": 5, "ست": 6,
    "سته": 6, "سبع": 7, "سبعه": 7, "ثمان": 8, "ثماني": 8, "ثمانيه": 8, "تسع": 9, "تسعه": 9, "عشر": 10, "عشره": 10,
}  # fmt: skip
UNITS = {
    "day": "day", "days": "day", "week": "week", "weeks": "week", "month": "month", "months": "month",
    "يوم": "day", "ايام": "day", "اسبوع": "week", "اسابيع": "week", "شهر": "month", "اشهر": "month", "شهور": "month",
}  # fmt: skip
DUALS = {"يومين": (2, "day"), "اسبوعين": (2, "week"), "شهرين": (2, "month")}  # Arabic "two days", etc.
SINGULAR_UNITS = {"day", "week", "month", "يوم", "اسبوع", "شهر"}

TODAY = {"today", "earlier today", "this morning", "this afternoon", "this evening", "tonight", "اليوم",
         "صباح اليوم", "هذا الصباح", "الليله"}  # fmt: skip
YESTERDAY = {"yesterday", "last night", "امس", "الامس", "بالامس", "البارحه", "مبارح", "ليله امس"}
BEFORE_YESTERDAY = {"day before yesterday", "the day before yesterday", "اول امس", "اول البارحه", "اول من امس",
                    "قبل امس"}  # fmt: skip
TOMORROW = {"tomorrow", "غدا", "غد", "الغد", "بكره", "باكر", "بكرا"}
AFTER_TOMORROW = {"day after tomorrow", "the day after tomorrow", "بعد غد", "بعد غدا", "بعد بكره", "بعد بكرا"}
RECENT = {"recently", "lately", "مؤخرا", "في الاونه الاخيره", "الاونه الاخيره"}
# "The latest proposal": no dates, just newest first (results are newest first already).
LATEST = {"latest", "the latest", "newest", "the newest", "most recent", "the most recent", "last one", "the last one",
          "الاحدث", "الاخير", "الاخيره", "اخر", "اخر واحد", "اخر رساله"}  # fmt: skip
FEW_DAYS_AGO = {"last few days", "past few days", "the last few days", "the past few days", "الايام الماضيه",
                "الايام الاخيره", "الايام القليله الماضيه"}  # fmt: skip

THIS = r"(?:this|هذا|هذه|الحالي|الحاليه)"
# "last week" is the calendar week before this one; "past week" and "last 7 days" are the days up to today.
LAST = r"(?:last|previous|الماضي|الماضيه|السابق|السابقه|الفائت|الفائته|اللي فات|اللي فاتت)"
NEXT = r"(?:next|coming|القادم|القادمه|المقبل|المقبله|الجاي|الياي)"
PAST_SUFFIX = r"(?:الماضيه|الماضي|الماضيين|الماضيتين|الاخيره|الاخيرين|السابقه)"
NEXT_SUFFIX = r"(?:القادمه|القادم|القادمين|المقبله|المقبل|الجايه|الجاي)"
_UNIT_PERIOD = {
    "week": ("week", "الاسبوع"),
    "month": ("month", "الشهر"),
    "year": ("year", "السنه", "العام"),
    "weekend": ("weekend", "نهايه الاسبوع", "عطله نهايه الاسبوع", "الويكند"),
}

_DIACRITICS = re.compile(r"[ً-ْٰـ]")
_EASTERN_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_PUNCTUATION = re.compile(r"[^\w\s/\-]")
_FILLER = re.compile(r"^(?:in|on|during|for|over|from|within|at|the|في|خلال|يوم|ب)\s+")
_ORDINAL = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)\b")
_POSSESSIVE = re.compile(r"(?<=\w)['\u2019]s\b")  # "yesterday's meetings", "last week's report"


def normalise(phrase: str) -> str:
    text = _POSSESSIVE.sub("", _DIACRITICS.sub("", phrase.casefold()).translate(_EASTERN_DIGITS))
    text = text.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ى", "ي").replace("ة", "ه")
    text = _ORDINAL.sub(r"\1", _PUNCTUATION.sub(" ", text))
    return " ".join(text.split())


def days_named(text: str, *, source: bool = False) -> set[int]:
    """Days of the week named in running text (0 is Monday), in English or Arabic: as a reader sees them (look-alike
    letters read as Latin), as words even when joined ("Mon-Fri", "Sat/Sun"), in the plural ("on Saturdays"), and
    with Arabic's one-letter prefixes («وبالخميس», «للأحد»).

    A `source` is an email, read generously so that a line isn't dropped for a day its email does name: short forms
    ("Wed") count, as in a received date, and «الاثنين» is always Monday. In a line, «الاثنين» after a word ending
    in «ين» (a dual, as in «العرضين الاثنين») or after «كلا» means "both", so it doesn't count."""
    found: set[int] = set()
    words = _TOKEN.findall(normalise(looks_like(visible(text))))
    for index, word in enumerate(words):
        forms = _without_prefixes(word)
        if word.endswith("days"):
            forms.append(word[:-1])  # "on Saturdays"
        day = next((TEXT_WEEKDAYS[f] for f in forms if f in TEXT_WEEKDAYS), None)
        if day is None and source:
            day = SHORT_WEEKDAYS.get(word)
        before = words[index - 1] if index else ""
        if day is None and "جمعه" in forms and "يوم" in _without_prefixes(before):
            day = 4  # «يوم جمعة», a Friday
        if day == 0 and not source and not word.isascii() and (before.endswith("ين") or before == "كلا"):
            day = None  # "both", not Monday
        if day is not None:
            found.add(day)
    return found


def days_not_in(line: str, *sources: str) -> set[int]:
    """Days of the week a line names that none of its sources does: "Friday" for a Saturday collection."""
    allowed: set[int] = set().union(*(days_named(text, source=True) for text in sources))
    return days_named(line) - allowed


def _without_prefixes(word: str) -> list[str]:
    """A normalised Arabic word as written and with up to two one-letter prefixes taken off, "لل" read as "ال"."""
    forms = [word]
    while len(forms) < 3 and forms[-1][:1] in _PREFIXES and len(forms[-1]) >= 4:
        forms.append(forms[-1][1:])
    return forms + ["ال" + form[2:] for form in forms if form.startswith("لل")]


_DAY_WORDS = TODAY | YESTERDAY | BEFORE_YESTERDAY | TOMORROW | AFTER_TOMORROW
_QUALIFIED = re.compile(rf"(?:{THIS}|{LAST}|{NEXT})")


def days_asked(text: str, today: date) -> list[DateRange]:
    """The days a request names in its running text, as the planner often leaves them out of its time phrase
    ("What's on tomorrow?", «اجتماعات الأمس»): words for a day near today, days of the week, and "next week" or
    "last Thursday". Months and short forms don't count here: "may", "sat" and "sun" are ordinary words too."""
    words = normalise(text).split()
    used: set[int] = set()
    found: list[DateRange] = []
    for size in (4, 3, 2, 1):  # longest first: "the day before yesterday" isn't also "yesterday"
        for start in range(len(words) - size + 1):
            span = set(range(start, start + size))
            if span & used:
                continue
            phrase = _day_phrase(words[start : start + size])
            if phrase and (dates := parse_time_phrase(phrase, today, prefer="future")) is not None:
                found.append(dates)
                used |= span
    return found


def _day_phrase(words: list[str]) -> str | None:
    """The words as a phrase the parser reads, if they name a day: a day word, a day of the week (Arabic one-letter
    prefixes taken off), or a week or weekday with "this", "last" or "next" on either side (Arabic puts it after)."""
    phrase = " ".join(words)
    if phrase in _DAY_WORDS:
        return phrase
    if len(words) == 1:
        return next((form for form in _without_prefixes(phrase) if form in TEXT_WEEKDAYS or form in _DAY_WORDS), None)
    if len(words) == 2:
        named = {"week", "الاسبوع", *TEXT_WEEKDAYS}
        first, second = words
        if (first in named and _QUALIFIED.fullmatch(second)) or (second in named and _QUALIFIED.fullmatch(first)):
            return phrase
    return None


def means_latest(phrase: str | None) -> bool:
    """True for "latest", "most recent" and the like: a sort order, not dates, so nothing to tell the user."""
    return bool(phrase) and normalise(phrase or "") in LATEST


# Single words that ask for the newest first wherever they appear. The planner often puts them in the keywords,
# or drops them, rather than in the time phrase. "last" isn't one: "last week", "last mile".
LATEST_WORDS = {"latest", "newest", "recent", "الاحدث", "احدث", "الاخير", "الاخيره", "اخر"}
_LATEST_FILLER = {"the", "most", "one", "a", "an"}


def asks_for_latest(text: str | None) -> bool:
    """True when the text asks for the newest first: "the latest proposal", "most recent", "آخر عرض"."""
    return bool(text) and (means_latest(text) or not LATEST_WORDS.isdisjoint(normalise(text or "").split()))


def drop_latest(keyword: str) -> str:
    """The keyword without its "latest" words, a sort order rather than words to search for:
    "latest proposal" → "proposal", "the most recent" → "". Other keywords come back unchanged."""
    words = keyword.split()
    kept = [word for word in words if normalise(word) not in LATEST_WORDS]
    if len(kept) == len(words):
        return keyword
    return " ".join(word for word in kept if normalise(word) not in _LATEST_FILLER)


def parse_time_phrase(phrase: str | None, today: date, *, prefer: Prefer = "past") -> DateRange | None:
    """The dates a phrase means, or None when it isn't understood (or isn't a time phrase at all)."""
    if not phrase or not phrase.strip() or len(phrase) > MAX_PHRASE:
        return None
    return _parse(normalise(phrase), today, prefer)


def _parse(text: str, today: date, prefer: Prefer) -> DateRange | None:
    previous = None
    while previous != text:  # drop leading filler words: "in the last week", "يوم الاثنين"
        previous, text = text, _FILLER.sub("", text)
    if not text:
        return None
    if found := _fixed(text, today):
        return found
    for rule in (_between, _since, _period, _relative_count, _ago, _weekday, _date, _month):
        if (found := rule(text, today, prefer)) is not None:
            return found
    return None


def _fixed(text: str, today: date) -> DateRange | None:
    offsets = [(TODAY, 0), (YESTERDAY, -1), (BEFORE_YESTERDAY, -2), (TOMORROW, 1), (AFTER_TOMORROW, 2)]
    for words, offset in offsets:
        if text in words:
            day = today + timedelta(days=offset)
            return DateRange(day, day)
    if text in RECENT:
        return DateRange(today - timedelta(days=RECENT_DAYS - 1), today)
    if text in FEW_DAYS_AGO:
        return DateRange(today - timedelta(days=FEW_DAYS - 1), today)
    if text in {"earlier this week", "this week so far", "حتي الان هذا الاسبوع"}:
        return DateRange(_week_start(today), today)
    return None


# -- since, between ------------------------------------------------------------------------------------------------


def _since(text: str, today: date, prefer: Prefer) -> DateRange | None:
    match = re.fullmatch(r"(?:since|منذ|من)\s+(.+)", text)
    if not match or not (start := _parse(match[1], today, "past")) or start.start > today:
        return None
    return DateRange(start.start, today)


def _between(text: str, today: date, prefer: Prefer) -> DateRange | None:
    match = re.fullmatch(r"(?:(?:between|from|بين|من)\s+)?(.+?)\s+(?:and|to|until|till|و|الي|حتي|لغايه)\s+(.+)", text)
    if not match:
        return None
    first, last = _parse(match[1], today, prefer), _parse(match[2], today, prefer)
    if first is None or last is None or last.end < first.start:
        return None
    return DateRange(first.start, last.end)


# -- this, last and next week, month, year and weekend ---------------------------------------------------------------


def _period(text: str, today: date, prefer: Prefer) -> DateRange | None:
    for unit, words in _UNIT_PERIOD.items():
        for word in words:
            if text == word and unit == "weekend":
                return _weekend(today, 0 if prefer == "future" else -1 if today.weekday() < 5 else 0)
            for pattern, step in ((THIS, 0), (LAST, -1), (NEXT, 1)):
                if re.fullmatch(rf"{pattern}\s+{re.escape(word)}|{re.escape(word)}\s+{pattern}", text):
                    return _shifted(unit, today, step)
    return None


def _shifted(unit: str, today: date, step: int) -> DateRange:
    if unit == "week":
        monday = _week_start(today) + timedelta(weeks=step)
        return DateRange(monday, monday + timedelta(days=6))
    if unit == "weekend":
        return _weekend(today, step)
    if unit == "month":
        year, month = _add_months(today.year, today.month, step)
        return DateRange(date(year, month, 1), date(year, month, monthrange(year, month)[1]))
    return DateRange(date(today.year + step, 1, 1), date(today.year + step, 12, 31))


def _weekend(today: date, step: int) -> DateRange:
    saturday = _week_start(today) + timedelta(days=5, weeks=step)
    return DateRange(saturday, saturday + timedelta(days=1))


# -- "last 3 days", "the past two weeks", "next 3 days", "اخر يومين", "الايام الثلاثه الماضيه" ----------------------


def _relative_count(text: str, today: date, prefer: Prefer) -> DateRange | None:
    patterns = (
        (rf"(?:last|past|previous|اخر)\s+(.+?)(?:\s+{PAST_SUFFIX})?", -1),
        (r"(?:next|coming|upcoming)\s+(.+?)", 1),
        (rf"(.+?)\s+{PAST_SUFFIX}", -1),
        (rf"(.+?)\s+{NEXT_SUFFIX}", 1),
        (r"(.+)", -1 if prefer == "past" else 1),  # "3 days", "يومين": in the direction the caller looks
    )
    for pattern, direction in patterns:
        if count_unit := _count_and_unit(text, pattern):
            return _window(today, *count_unit, direction)
    return None


def _ago(text: str, today: date, prefer: Prefer) -> DateRange | None:
    count_unit = _count_and_unit(text, r"(.+?)\s+ago") or _count_and_unit(text, r"قبل\s+(.+)")
    if count_unit is None:
        return None
    count, unit = count_unit
    if unit == "day":
        day = today - timedelta(days=count)
        return DateRange(day, day)
    return _shifted(unit, today, -count)


def _window(today: date, count: int, unit: str, direction: int) -> DateRange:
    """`count` days, weeks or months ending today (direction -1) or starting today (+1)."""
    if unit == "day":
        span = timedelta(days=count - 1)
    elif unit == "week":
        span = timedelta(weeks=count) - timedelta(days=1)
    else:
        span = abs(_shift_months(today, count * direction) - today) - timedelta(days=1)
    return DateRange(today - span, today) if direction < 0 else DateRange(today, today + span)


def _count_and_unit(text: str, pattern: str) -> tuple[int, str] | None:
    """(3, "day") from "3 days", "three days", "ثلاثه ايام", "الايام الثلاثه", "يومين" or "اليومين"."""
    match = re.fullmatch(pattern, text)
    if not match:
        return None
    words = match[1].strip().removeprefix("the ").removeprefix("couple of ")
    if (dual := DUALS.get(words) or DUALS.get(words.removeprefix("ال"))) is not None:
        return dual
    if words in SINGULAR_UNITS:  # "past week", "اخر شهر"
        return 1, UNITS[words]
    parts = words.split(" ")
    if len(parts) != 2:
        return None
    for amount, unit in ((parts[0], parts[1]), (parts[1], parts[0])):  # Arabic may put the unit first
        count, kind = _number(amount), UNITS.get(unit) or UNITS.get(unit.removeprefix("ال"))
        if count is not None and kind is not None and 1 <= count <= 366:
            return count, kind
    return None


def _number(word: str) -> int | None:
    if word.isdigit():
        return int(word)
    return NUMBERS.get(word, NUMBERS.get(word.removeprefix("ال")))


# -- weekdays, dates and months ------------------------------------------------------------------------------------


def _weekday(text: str, today: date, prefer: Prefer) -> DateRange | None:
    for name, weekday in WEEKDAYS.items():
        escaped = re.escape(name)
        if text == name:
            return _single(_nearest_weekday(today, weekday, prefer))
        if re.fullmatch(rf"{LAST}\s+{escaped}|{escaped}\s+{LAST}", text):
            day = today - timedelta(days=(today.weekday() - weekday) % 7 or 7)  # the most recent one before today
            return _single(day)
        if re.fullmatch(rf"{NEXT}\s+{escaped}|{escaped}\s+{NEXT}", text):
            return _single(today + timedelta(days=(weekday - today.weekday()) % 7 or 7))
        if re.fullmatch(rf"{THIS}\s+{escaped}|{escaped}\s+{THIS}", text):
            return _single(_week_start(today) + timedelta(days=weekday))
    return None


def _nearest_weekday(today: date, weekday: int, prefer: Prefer) -> date:
    if prefer == "future":
        return today + timedelta(days=(weekday - today.weekday()) % 7)
    return today - timedelta(days=(today.weekday() - weekday) % 7)


def _date(text: str, today: date, prefer: Prefer) -> DateRange | None:
    """2026-12-10, 10/12, 10/12/2026 (day first, as in the UAE), 10 Dec, Dec 10, 10 December 2026, ١٠ ديسمبر."""
    if match := re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", text):
        return _single(_safe_date(int(match[1]), int(match[2]), int(match[3])))
    if match := re.fullmatch(r"(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?", text):
        day, month, year = int(match[1]), int(match[2]), match[3]
    elif match := re.fullmatch(r"(\d{1,2})\s+(?:of\s+)?([^\d\s]+)(?:\s+(\d{4}))?", text):
        day, month, year = int(match[1]), MONTHS.get(match[2], 0), match[3]
    elif match := re.fullmatch(r"([^\d\s]+)\s+(\d{1,2})(?:\s+(\d{4}))?", text):
        day, month, year = int(match[2]), MONTHS.get(match[1], 0), match[3]
    else:
        return None
    if not 1 <= month <= 12:
        return None
    if year is not None:
        full = int(year) + (2000 if len(year) == 2 else 0)
        return _single(_safe_date(full, month, day))
    for candidate_year in (today.year, today.year - 1, today.year + 1):
        found = _safe_date(candidate_year, month, day)
        if found is None:
            continue
        if (prefer == "past" and found <= today and (today - found).days < 366) or (
            prefer == "future" and found >= today and (found - today).days < 366
        ):
            return _single(found)
    return None


def _month(text: str, today: date, prefer: Prefer) -> DateRange | None:
    match = re.fullmatch(r"([^\d\s]+)(?:\s+(\d{4}))?", text)
    if not match or match[1] not in MONTHS:
        return None
    month = MONTHS[match[1]]
    if match[2]:
        year = int(match[2])
    elif prefer == "past":
        year = today.year if month <= today.month else today.year - 1
    else:
        year = today.year if month >= today.month else today.year + 1
    return DateRange(date(year, month, 1), date(year, month, monthrange(year, month)[1]))


# -- helpers -------------------------------------------------------------------------------------------------------


def _week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _add_months(year: int, month: int, step: int) -> tuple[int, int]:
    index = year * 12 + (month - 1) + step
    return index // 12, index % 12 + 1


def _shift_months(day: date, step: int) -> date:
    year, month = _add_months(day.year, day.month, step)
    return date(year, month, min(day.day, monthrange(year, month)[1]))


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _single(day: date | None) -> DateRange | None:
    return DateRange(day, day) if day is not None else None
