"""The briefing exit check (scripts/briefing_days.py): on time, links, the five-day run, and no content printed."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from scripts import briefing_days
from scripts.briefing_days import ByHand, Day, links, on_time, read_days, streak, table, wake_times

DUBAI = ZoneInfo("Asia/Dubai")
WEEKDAYS = frozenset(range(5))


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=DUBAI)


@pytest.mark.parametrize(
    ("ready", "starts", "expected"),
    [
        (at(21, 7, 4), (), (True, "by 07:30")),
        (at(21, 7, 30), (), (True, "by 07:30")),
        (at(21, 8, 20), (at(21, 8, 15),), (True, "5 min after the start at 08:15")),  # the PC was off at 07:00
        (at(21, 8, 40), (at(21, 8, 15),), (False, "late")),  # 25 minutes after the start
        (at(21, 9, 0), (at(21, 6, 50),), (False, "late")),  # running at 07:00, yet late
        (at(21, 9, 0), (), (False, "late")),
        (None, (at(21, 8, 15),), (False, "no briefing")),
    ],
)
def test_on_time(ready: datetime | None, starts: tuple[datetime, ...], expected: tuple[bool, str]) -> None:
    assert on_time(ready, starts) == expected


@pytest.mark.parametrize(
    ("ready", "wakes", "expected"),
    [
        (at(22, 9, 1), (at(22, 8, 59),), (True, "2 min after waking at 08:59")),  # asleep at 07:00
        (at(22, 9, 30), (at(22, 8, 59),), (False, "late")),
        (at(22, 9, 2), (at(22, 6, 30),), (False, "late")),  # awake before 07:00, so 07:30 stands
    ],
)
def test_waking_from_sleep_counts_as_a_start(
    ready: datetime, wakes: tuple[datetime, ...], expected: tuple[bool, str]
) -> None:
    assert on_time(ready, (), wakes) == expected


def test_wake_times_read_only_the_event_time() -> None:
    xml = (
        "<Event><System><EventID>1</EventID><TimeCreated SystemTime='2026-12-22T04:59:58.7528238Z'/>"
        "<Computer>PC-NAME</Computer></System></Event>"
        "<Event><System><TimeCreated SystemTime='2026-12-21T05:19:50Z'/></System></Event>"
    )
    assert wake_times(xml) == [
        datetime(2026, 12, 22, 4, 59, 58, 752823, tzinfo=UTC),
        datetime(2026, 12, 21, 5, 19, 50, tzinfo=UTC),
    ]


def test_only_allowed_links_count() -> None:
    emails = [
        {"link": "https://outlook.office365.com/owa/?ItemID=AAMk1&exvsurl=1&viewmodel=ReadMessageItem"},
        {"link": "https://evil.example/owa"},
        {"link": ""},
        {},
    ]
    assert links(emails) == (4, 1, frozenset({"outlook.office365.com"}))


def day(n: int, ready: datetime | None, emails: int = 2, linked: int = 2) -> Day:
    return Day(
        date(2026, 12, n), ready, (), emails, linked, frozenset({"outlook.office365.com"}) if linked else frozenset()
    )


def test_the_run_counts_working_days_in_a_row() -> None:
    week = [day(n, at(n, 7, 5)) for n in (21, 22, 23, 24, 25)]
    assert streak(week, WEEKDAYS, today=date(2026, 12, 25)) == 5
    weekend = [day(n, None) for n in (26, 27)]
    monday = [day(28, at(28, 7, 2))]
    assert streak(week + weekend + monday, WEEKDAYS, today=date(2026, 12, 28)) == 6  # a weekend doesn't break it
    assert streak([*week, day(28, None)], WEEKDAYS, today=date(2026, 12, 28)) == 5  # today isn't over yet
    late = [*week[:2], day(23, at(23, 9, 0)), *week[3:]]
    assert streak(late, WEEKDAYS, today=date(2026, 12, 25)) == 2
    unlinked = [*week[:4], day(25, at(25, 7, 5), linked=1)]
    assert streak(unlinked, WEEKDAYS, today=date(2026, 12, 25)) == 0


class FakeConn:
    """Answers the three queries `read_days` makes, with dict rows as the app's pool gives, and records parameters."""

    def __init__(self, rows: dict[str, list[dict[str, Any]]]) -> None:
        self.rows, self.params = rows, []

    async def execute(self, sql: str, params: tuple[Any, ...]) -> Any:
        self.params.append(params)
        found = next(rows for key, rows in self.rows.items() if key in sql)

        class Result:
            async def fetchone(self) -> Any:
                return found[0] if found else None

            async def fetchall(self) -> Any:
                return found

        return Result()


async def test_read_days_prints_no_content() -> None:
    user = uuid4()
    card = {
        "language": "en",
        "name": "Omar",
        "emails": [
            {
                "subject": "Secret merger terms",
                "summary": "Asks to approve the merger",
                "link": "https://outlook.office365.com/owa/?ItemID=1",
            },
        ],
    }
    conn = FakeConn(
        {
            "FROM users": [{"time_zone": "Asia/Dubai"}],
            "FROM briefings": [
                {
                    "for_date": date(2026, 12, 21),
                    "generated_at": datetime(2026, 12, 21, 7, 29, tzinfo=UTC),
                    "card": card,
                }
            ],
            "FROM audit_log": [{"at": datetime(2026, 12, 21, 7, 28, tzinfo=UTC)}],
        }
    )
    days, today = await read_days(conn, user, date(2026, 12, 21), [datetime(2026, 12, 21, 3, 0, tzinfo=UTC)])
    assert all(user in params for params in conn.params[:2])  # users and briefings: this user only
    first = days[0]
    assert (first.emails, first.linked, first.ready.strftime("%H:%M")) == (1, 1, "11:29")
    assert on_time(first.ready, first.starts, first.wakes) == (True, "1 min after the start at 11:28")
    assert [w.strftime("%H:%M") for w in first.wakes] == ["07:00"]  # in the user's time zone
    printed = table(days, WEEKDAYS)
    for content in ("Secret", "merger", "Omar", "ItemID"):
        assert content not in printed
    assert today >= date(2026, 12, 21)


async def test_a_day_counted_by_hand() -> None:
    """A day whose record was lost (22 December 2026) is counted from evidence kept elsewhere, and says so."""
    conn = FakeConn(
        {
            "FROM users": [{"time_zone": "Asia/Dubai"}],
            "FROM briefings": [
                {"for_date": date(2026, 12, 22), "generated_at": at(22, 15, 42), "card": {"emails": []}},
            ],
            "FROM audit_log": [],
        }
    )
    fixed = {date(2026, 12, 22): ByHand(at(22, 9, 2).time(), 2, 2, ("outlook.office365.com",), "the log says so")}
    days, _ = await read_days(conn, uuid4(), date(2026, 12, 22), [at(22, 8, 59)], fixed)
    day = days[0]
    assert (day.ready, day.emails, day.linked, day.by_hand) == (at(22, 9, 2), 2, 2, "the log says so")
    assert streak(days, WEEKDAYS, date(2026, 12, 22)) == 1
    printed = table(days, WEEKDAYS)
    assert "| Tue 22 Dec | 09:02 (by hand) | yes: 3 min after waking at 08:59 | 2 of 2 |" in printed
    assert printed.endswith("Counted by hand:\n- Tue 22 Dec: the log says so")

    unfixed, _ = await read_days(conn, uuid4(), date(2026, 12, 22), [at(22, 8, 59)])
    assert unfixed[0].ready == at(22, 15, 42) and not unfixed[0].by_hand


async def test_working_days_must_be_day_names() -> None:
    with pytest.raises(SystemExit):
        await briefing_days.main(["--working-days", "monday,funday"])


def test_dates_cover_every_day() -> None:
    assert briefing_days.all_days(date(2026, 12, 30), date(2027, 1, 2)) == [
        date(2026, 12, 30) + timedelta(days=n) for n in range(4)
    ]
