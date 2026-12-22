"""The Phase 1 exit check for the daily briefing (07 §3): was it ready by 07:30, or soon after the PC was back (the
assistant started, or Windows woke from sleep), on five working days in a row?
`python scripts/briefing_days.py [--since 2026-12-21] [--working-days mon,tue,...]`.

It reads the local database, one user at a time: when each day's briefing was kept, how many emails it holds and
whether each has a link the allow-list accepts, and when the assistant started (the audit log's `startup` rows). The
assistant keeps running while the PC sleeps, so it also reads when Windows woke, from the System log's wake events
(only their times). It prints dates, times, counts and link hosts: never a subject, a name or a summary. Meetings
aren't stored: they are read again from Graph when the briefing is shown, with the links checked in 04 §11 (I5).

A day whose record was lost to a bug is counted by hand (BY_HAND), from evidence kept elsewhere, and the table says
so. The pilot has one user, and only then are those days used.
"""

from __future__ import annotations

import argparse
import asyncio
import re
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from m365_assistant.security.links import is_allowed_link

READY_BY = time(7, 30)
PREPARE_FROM = time(7, 0)  # the job's BRIEFING_PREPARE_AT
AFTER_START = timedelta(minutes=15)  # a PC that starts (or wakes) at 08:15 counts if its briefing is kept by 08:30
WAKE_QUERY = "*[System[Provider[@Name='Microsoft-Windows-Power-Troubleshooter'] and (EventID=1)]]"
_SYSTEM_TIME = re.compile(r"<TimeCreated SystemTime='(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d+))?Z'")
DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
GOAL = 5


@dataclass(frozen=True)
class ByHand:
    """A day counted by hand: its record in the database was lost, and the evidence is kept elsewhere."""

    ready: time  # local
    emails: int
    linked: int
    hosts: tuple[str, ...]
    why: str


BY_HAND = {
    date(2026, 12, 22): ByHand(
        time(9, 2),
        2,
        2,
        ("outlook.office365.com",),
        'kept at 09:02 (the log: "Briefing ready: 2 meetings, 2 emails"), with 2 of 2 emails linked at the 11:55 '
        "check. A briefing asked for in chat at 15:42 replaced its record: a bug, fixed that day (07 §3)",
    ),
}


@dataclass(frozen=True)
class Day:
    day: date
    ready: datetime | None  # local time
    starts: tuple[datetime, ...]  # the assistant's starts that day, local time
    emails: int = 0
    linked: int = 0
    hosts: frozenset[str] = frozenset()
    wakes: tuple[datetime, ...] = ()  # when Windows woke from sleep that day, local time
    by_hand: str = ""  # why the day is counted by hand (BY_HAND), or empty


def on_time(ready: datetime | None, starts: tuple[datetime, ...], wakes: tuple[datetime, ...] = ()) -> tuple[bool, str]:
    """Ready by 07:30, or within 15 minutes of the PC being back after 07:00: the assistant started (the catch-up on
    start, 02 D14), or Windows woke from sleep with the assistant still running."""
    if ready is None:
        return False, "no briefing"
    if ready.time() <= READY_BY:
        return True, "by 07:30"
    before = [(at, "the start") for at in starts if at <= ready] + [(at, "waking") for at in wakes if at <= ready]
    if before:
        at, what = max(before)
        if at.time() >= PREPARE_FROM and ready - at <= AFTER_START:
            when = "after the start" if what == "the start" else "after waking"
            return True, f"{(ready - at).seconds // 60} min {when} at {at:%H:%M}"
    return False, "late"


def wake_times(xml: str) -> list[datetime]:
    """When Windows woke from sleep, in UTC, from `wevtutil` XML: only each event's time is read."""
    return [
        datetime.fromisoformat(f"{stamp}.{(fraction or '0')[:6]:0<6}+00:00")
        for stamp, fraction in _SYSTEM_TIME.findall(xml)
    ]


def read_wakes(since: datetime) -> list[datetime]:
    """Windows' wake events since `since` (the System log, readable without admin rights). None off Windows."""
    if sys.platform != "win32":
        return []
    command = ["wevtutil", "qe", "System", f"/q:{WAKE_QUERY}", "/f:xml", "/c:500", "/rd:true"]
    try:
        # A fixed command with no outside input; wevtutil ships with Windows.
        found = subprocess.run(command, capture_output=True, text=True, timeout=30, check=True)  # noqa: S603
    except (OSError, subprocess.SubprocessError):
        print("Couldn't read Windows' wake times, so only the assistant's starts count.", file=sys.stderr)
        return []
    return [at for at in wake_times(found.stdout) if at >= since]


def links(emails: list[dict[str, Any]]) -> tuple[int, int, frozenset[str]]:
    """How many emails a stored briefing holds, how many link to their source through the allow-list, and the hosts."""
    allowed = [str(email.get("link") or "") for email in emails if is_allowed_link(str(email.get("link") or ""))]
    return len(emails), len(allowed), frozenset(urlsplit(link).hostname or "?" for link in allowed)


def streak(days: list[Day], working_days: frozenset[int], today: date) -> int:
    """Working days in a row, up to today, whose briefing was on time and linked every email. A working day that
    hasn't reached 07:30 yet doesn't break the run."""
    count = 0
    for day in sorted(days, key=lambda d: d.day, reverse=True):
        if day.day.weekday() not in working_days:
            continue
        good, _ = on_time(day.ready, day.starts, day.wakes)
        if good and day.linked == day.emails:
            count += 1
        elif day.day == today and day.ready is None:
            continue
        else:
            break
    return count


def table(days: list[Day], working_days: frozenset[int]) -> str:
    rows = ["| Day | Kept | On time | Emails with a link | Link hosts |", "|---|---|---|---|---|"]
    for day in days:
        if day.day.weekday() not in working_days and day.ready is None:
            continue
        good, why = on_time(day.ready, day.starts, day.wakes)
        kept = f"{day.ready:%H:%M}{' (by hand)' if day.by_hand else ''}" if day.ready else "–"
        mark = "yes" if good else "**no**"
        linked = f"{day.linked} of {day.emails}" if day.ready else "–"
        hosts = ", ".join(sorted(day.hosts)) or "–"
        rows.append(f"| {day.day:%a %d %b} | {kept} | {mark}: {why} | {linked} | {hosts} |")
    notes = [f"- {day.day:%a %d %b}: {day.by_hand}" for day in days if day.by_hand]
    return "\n".join(rows + (["", "Counted by hand:", *notes] if notes else []))


def all_days(since: date, today: date) -> list[date]:
    return [since + timedelta(days=n) for n in range((today - since).days + 1)]


async def read_days(
    conn: Any, user_id: Any, since: date, wakes: Sequence[datetime] = (), by_hand: dict[date, ByHand] | None = None
) -> tuple[list[Day], date]:
    """One user's days, from the database (rows as dicts), with Windows' wake times and the days counted by hand:
    every query here filters by that user, except the start rows, which belong to no user."""
    zone_row = await (await conn.execute("SELECT time_zone FROM users WHERE id = %s", (user_id,))).fetchone()
    zone = ZoneInfo(zone_row["time_zone"] if zone_row else "Asia/Dubai")
    today = datetime.now(zone).date()
    kept = await (
        await conn.execute(
            "SELECT for_date, generated_at, card FROM briefings "
            "WHERE user_id = %s AND kind = 'daily' AND for_date >= %s ORDER BY for_date",
            (user_id, since),
        )
    ).fetchall()
    first = datetime.combine(since, time(0), zone)
    started = await (
        await conn.execute(
            "SELECT at FROM audit_log WHERE event = 'startup' AND detail->>'data_mode' = 'real' AND at >= %s",
            (first,),
        )
    ).fetchall()
    starts = [row["at"].astimezone(zone) for row in started]
    woke = [at.astimezone(zone) for at in wakes]
    by_day = {row["for_date"]: row for row in kept}
    days = []
    for day in all_days(since, today):
        that_day = tuple(sorted(s for s in starts if s.date() == day))
        woke_that_day = tuple(sorted(w for w in woke if w.date() == day))
        if fixed := (by_hand or {}).get(day):
            ready = datetime.combine(day, fixed.ready, zone)
            hosts = frozenset(fixed.hosts)
            days.append(Day(day, ready, that_day, fixed.emails, fixed.linked, hosts, woke_that_day, fixed.why))
            continue
        row = by_day.get(day)
        if row is None:
            days.append(Day(day, None, that_day, wakes=woke_that_day))
            continue
        emails = list((row["card"] or {}).get("emails") or [])
        count, linked, hosts = links(emails)
        ready = row["generated_at"].astimezone(zone)
        days.append(Day(day, ready, that_day, count, linked, hosts, woke_that_day))
    return days, today


async def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--since", type=date.fromisoformat, default=date(2026, 12, 21), help="first day (YYYY-MM-DD)")
    parser.add_argument("--working-days", default="mon,tue,wed,thu,fri", help="the user's working days")
    args = parser.parse_args(argv)
    try:
        working = frozenset(DAY_NAMES.index(name.strip().lower()[:3]) for name in args.working_days.split(","))
    except ValueError:
        parser.error("--working-days takes day names such as mon,tue,wed,thu,fri")

    from m365_assistant.agent.assistant import postgres_pool
    from m365_assistant.config import load_settings
    from m365_assistant.db.store import PostgresStore

    settings = load_settings()
    wakes = read_wakes(datetime.combine(args.since, time(0), ZoneInfo("UTC")) - timedelta(days=1))
    async with postgres_pool(settings.database_url.get_secret_value()) as pool:
        users = await PostgresStore(pool).users()
        if not users:
            print("No signed-in users in the database.", file=sys.stderr)
            return 2
        by_hand = BY_HAND if len(users) == 1 else {}  # the pilot's user's days
        for number, user in enumerate(users, 1):
            async with pool.connection() as conn:
                days, today = await read_days(conn, user.user_id, args.since, wakes, by_hand)
            print(f"User {number} of {len(users)}, today {today:%a %d %b}:\n")
            print(table(days, working))
            done = streak(days, working, today)
            print(f"\nWorking days in a row on time with every email linked: {done} of {GOAL}.")
    return 0


if __name__ == "__main__":
    loop: dict[str, Any] = {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    raise SystemExit(asyncio.run(main(sys.argv[1:]), **loop))
