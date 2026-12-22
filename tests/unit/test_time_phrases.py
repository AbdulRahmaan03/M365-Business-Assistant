"""Time phrases (FR-A5, 07 Phase 1 testing): English and Arabic, weeks from Monday, weekends on Saturday and Sunday."""

from __future__ import annotations

from datetime import date

import pytest

from m365_assistant.agent.time_phrases import (
    DateRange,
    asks_for_latest,
    days_asked,
    days_named,
    days_not_in,
    drop_latest,
    normalise,
    parse_time_phrase,
)

MONDAY = date(2026, 12, 14)
WEDNESDAY = date(2026, 12, 16)


def d(day: int, month: int = 12, year: int = 2026) -> date:
    return date(year, month, day)


@pytest.mark.parametrize(
    ("phrase", "start", "end"),
    [
        ("today", d(14), d(14)),
        ("this morning", d(14), d(14)),
        ("yesterday", d(13), d(13)),
        ("yesterday's", d(13), d(13)),  # "Show yesterday's meetings" (22 December 2026)
        ("Yesterday\u2019s", d(13), d(13)),
        ("today's", d(14), d(14)),
        ("last week's", d(7), d(13)),
        ("the day before yesterday", d(12), d(12)),
        ("tomorrow", d(15), d(15)),
        ("this week", d(14), d(20)),
        ("last week", d(7), d(13)),
        ("previous week", d(7), d(13)),
        ("in the last week", d(7), d(13)),
        ("next week", d(21), d(27)),
        ("past week", d(8), d(14)),
        ("last 3 days", d(12), d(14)),
        ("the past two weeks", d(1), d(14)),
        ("in the last 2 weeks", d(1), d(14)),
        ("last 3 months", d(15, 9), d(14)),
        ("next 3 days", d(14), d(16)),
        ("this month", d(1), d(31)),
        ("last month", d(1, 11), d(30, 11)),
        ("next month", d(1, 1, 2027), d(31, 1, 2027)),
        ("last year", d(1, 1, 2025), d(31, 12, 2025)),
        ("2 days ago", d(12), d(12)),
        ("a week ago", d(7), d(13)),
        ("since last week", d(7), d(14)),
        ("this weekend", d(19), d(20)),
        ("last weekend", d(12), d(13)),
        ("the weekend", d(12), d(13)),
        ("recently", d(1), d(14)),
        ("the last few days", d(8), d(14)),
        ("10 Dec", d(10), d(10)),
        ("December 10th", d(10), d(10)),
        ("10/12", d(10), d(10)),
        ("10/12/26", d(10), d(10)),
        ("2026-12-10", d(10), d(10)),
        ("20 Dec", d(20, 12, 2025), d(20, 12, 2025)),  # looking back: last year's
        ("10 December 2025", d(10, 12, 2025), d(10, 12, 2025)),
        ("in December", d(1), d(31)),
        ("January", d(1, 1), d(31, 1)),
        ("between 1 Dec and 10 Dec", d(1), d(10)),
    ],
)
def test_english_phrases(phrase: str, start: date, end: date) -> None:
    assert parse_time_phrase(phrase, MONDAY) == DateRange(start, end)


@pytest.mark.parametrize(
    ("phrase", "start", "end"),
    [
        ("since Monday", d(14), d(16)),
        ("Monday", d(14), d(14)),
        ("on Friday", d(11), d(11)),
        ("last Friday", d(11), d(11)),
        ("Wednesday", d(16), d(16)),  # today
        ("last Wednesday", d(9), d(9)),
        ("this Friday", d(18), d(18)),
        ("next Monday", d(21), d(21)),
        ("from Monday to Wednesday", d(14), d(16)),
        ("earlier this week", d(14), d(16)),
    ],
)
def test_weekdays_looking_back(phrase: str, start: date, end: date) -> None:
    assert parse_time_phrase(phrase, WEDNESDAY) == DateRange(start, end)


@pytest.mark.parametrize(
    ("phrase", "start", "end"),
    [
        ("Friday", d(18), d(18)),
        ("Monday", d(21), d(21)),
        ("20 Dec", d(20), d(20)),
        ("January", d(1, 1, 2027), d(31, 1, 2027)),
    ],
)
def test_looking_ahead_for_meetings(phrase: str, start: date, end: date) -> None:
    assert parse_time_phrase(phrase, WEDNESDAY, prefer="future") == DateRange(start, end)


@pytest.mark.parametrize(
    ("phrase", "start", "end"),
    [
        ("اليوم", d(14), d(14)),
        ("أمس", d(13), d(13)),
        ("البارحة", d(13), d(13)),
        ("أول أمس", d(12), d(12)),
        ("غداً", d(15), d(15)),
        ("بعد غد", d(16), d(16)),
        ("الأسبوع الماضي", d(7), d(13)),
        ("خلال الأسبوع الماضي", d(7), d(13)),
        ("هذا الأسبوع", d(14), d(20)),
        ("الأسبوع القادم", d(21), d(27)),
        ("الأسبوع المقبل", d(21), d(27)),
        ("الشهر الماضي", d(1, 11), d(30, 11)),
        ("هذا الشهر", d(1), d(31)),
        ("العام الماضي", d(1, 1, 2025), d(31, 12, 2025)),
        ("آخر 3 أيام", d(12), d(14)),
        ("آخر ثلاثة أيام", d(12), d(14)),
        ("آخر يومين", d(13), d(14)),
        ("الأيام الثلاثة الماضية", d(12), d(14)),
        ("اليومين الماضيين", d(13), d(14)),
        ("آخر أسبوعين", d(1), d(14)),
        ("قبل يومين", d(12), d(12)),
        ("قبل ٣ أيام", d(11), d(11)),
        ("قبل أسبوع", d(7), d(13)),
        ("مؤخراً", d(1), d(14)),
        ("١٠ ديسمبر", d(10), d(10)),
        ("في ديسمبر", d(1), d(31)),
        ("نهاية الأسبوع الماضي", d(12), d(13)),
    ],
)
def test_arabic_phrases(phrase: str, start: date, end: date) -> None:
    assert parse_time_phrase(phrase, MONDAY) == DateRange(start, end)


@pytest.mark.parametrize(
    ("phrase", "start", "end"),
    [
        ("منذ الاثنين", d(14), d(16)),
        ("من الاثنين", d(14), d(16)),
        ("يوم الأحد", d(13), d(13)),
        ("الأحد الماضي", d(13), d(13)),
        ("الخميس القادم", d(17), d(17)),
        ("من الأحد إلى الثلاثاء", d(13), d(15)),
    ],
)
def test_arabic_weekdays(phrase: str, start: date, end: date) -> None:
    assert parse_time_phrase(phrase, WEDNESDAY) == DateRange(start, end)


@pytest.mark.parametrize(
    "phrase",
    [None, "", "   ", "soon", "whenever", "the proposal", "Q3", "32/13", "since tomorrow", "x" * 81, "الأيام القادمة"],
)
def test_phrases_it_doesnt_understand(phrase: str | None) -> None:
    assert parse_time_phrase(phrase, MONDAY) is None


@pytest.mark.parametrize(
    ("text", "days"),
    [
        ("What's on tomorrow?", [(d(15), d(15))]),
        ("Show yesterday's meetings", [(d(13), d(13))]),
        ("Brief me for the day before yesterday", [(d(12), d(12))]),  # not also "yesterday"
        ("What's on my calendar today?", [(d(14), d(14))]),
        ("meetings next week", [(d(21), d(27))]),
        ("last Thursday", [(d(10), d(10))]),
        ("on Thursday", [(d(17), d(17))]),  # looking ahead: meetings
        ("ما هي اجتماعات الأمس؟", [(d(13), d(13))]),
        ("وش عندي بكرة", [(d(15), d(15))]),
        ("وبكرة", [(d(15), d(15))]),  # with a one-letter prefix
        ("يوم الخميس", [(d(17), d(17))]),
        ("الخميس الجاي", [(d(17), d(17))]),
        ("اجتماعات الأسبوع القادم", [(d(21), d(27))]),
        # Months and short forms are ordinary words too.
        ("May I see my day?", []),
        ("Sat down, brief me", []),
        ("Brief me on the March numbers", []),
        ("what does my day look like?", []),
    ],
)
def test_days_a_request_names(text: str, days: list[tuple[date, date]]) -> None:
    """22 December 2026: the planner left "tomorrow" out of its time phrase for "What's on tomorrow?"."""
    assert days_asked(text, MONDAY) == [DateRange(start, end) for start, end in days]


def test_normalising_arabic_and_digits() -> None:
    assert normalise("  الأحدُ، ١٠ ديسمبر!  ") == "الاحد 10 ديسمبر"
    assert normalise("December 10th, 2026") == "december 10 2026"
    assert DateRange(d(1), d(7)).days == 7


@pytest.mark.parametrize(
    ("text", "latest"),
    [
        ("Find the latest proposal from Ahmed", True),
        ("Show me the most recent email from Hamad", True),
        ("newest first please", True),
        ("ابحث عن آخر عرض من أحمد", True),
        ("أحدث رسالة من حمد", True),
        ("the last one", True),
        ("Find the proposal Ahmed sent last week", False),
        ("the last mile report", False),
        ("", False),
        (None, False),
    ],
)
def test_asking_for_the_latest(text: str | None, latest: bool) -> None:
    assert asks_for_latest(text) is latest


@pytest.mark.parametrize(
    ("keyword", "kept"),
    [
        ("latest", ""),
        ("latest proposal", "proposal"),
        ("the most recent", ""),
        ("most recent invoice", "invoice"),
        ("آخر عرض", "عرض"),
        ("last mile", "last mile"),
        ("proposal", "proposal"),
    ],
)
def test_latest_words_are_not_search_words(keyword: str, kept: str) -> None:
    assert drop_latest(keyword) == kept


# -- days of the week in running text (the briefing's weekday check) ------------------------------------------------


@pytest.mark.parametrize(
    ("text", "days"),
    [
        ("Collection on Saturday, not Friday", {4, 5}),
        ("Received Wed 16 Dec", set()),  # short forms only where asked
        ("الاستلام يوم السبت وليس يوم جمعة", {4, 5}),
        ("للأحد وبالخميس والإثنين", {0, 3, 6}),
        ("يصل يوم الجمعة", {4}),
        ("أرسل جمعة الكعبي الملف", set()),  # Juma, a name
        ("احد العملاء طلب اثنين من خميس", set()),  # "one", "two" and a name
        ("Satur\u200bday", {5}),  # as a reader sees it
        ("Collection on S\u0430turday", {5}),  # a Cyrillic "a" (U+0430)
        ("Open Monday to Friday, closed Saturday/Sunday", {0, 4, 5, 6}),
        ("We work Sunday-Thursday", {3, 6}),
        ("We collect on Saturdays", {5}),
        ("الاجتماع يوم الاثنين", {0}),
        ("يطلب الموافقة على العرضين الاثنين", set()),  # "both quotes"
        ("كلا الاثنين", set()),  # "both"
    ],
)
def test_days_named_in_running_text(text: str, days: set[int]) -> None:
    assert days_named(text) == days


def test_days_a_line_names_that_its_sources_dont() -> None:
    assert days_named("Received Wed 16 Dec", source=True) == {2}
    assert days_named("Office hours Mon-Fri", source=True) == {0, 4}
    assert days_named("العرضين الاثنين", source=True) == {0}  # an email is read generously
    assert days_not_in("Open Monday to Friday", "Office hours Mon-Fri") == set()
    assert days_not_in("Collects on Saturday", "We collect on Saturdays") == set()
    assert days_not_in("Marina Home wants Friday", "Collection on Saturday") == {4}
    assert days_not_in("الاستلام يوم السبت", "Collection on Saturday") == set()
    assert days_not_in("Reply by Wednesday", "Subject: rates", "Wed 16 Dec") == set()
    assert days_not_in("Due Thursday") == {3}
