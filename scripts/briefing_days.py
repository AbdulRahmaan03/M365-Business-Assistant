"""The Phase 1 exit check for the daily briefing (07 §3): was it ready by 07:30, or soon after the assistant started,
on five working days in a row? `python scripts/briefing_days.py [--since 2026-12-21] [--working-days mon,tue,...]`.

It reads the local database only, one user at a time: when each day's briefing was kept, how many emails it holds and
whether each has a link the allow-list accepts, and when the assistant started (the audit log's `startup` rows). It
prints dates, times, counts and link hosts: never a subject, a name or a summary. Meetings aren't stored: they are
read again from Graph when the briefing is shown, with the links checked in 04 §11 (I5).
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from m365_assistant.security.links import is_allowed_link

READY_BY = time(7, 30)
PREPARE_FROM = time(7, 0)  # the job's BRIEFING_PREPARE_AT
AFTER_START = timedelta(minutes=15)  # a PC that starts at 08:15 counts if its briefing is kept by 08:30
DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
GOAL = 5


@dataclass(frozen=True)
class Day:
    day: date
    ready: datetime | None  # local time
    starts: tuple[datetime, ...]  # the assistant's starts that day, local time
    emails: int = 0
    linked: int = 0
    hosts: frozenset[str] = frozenset()


def on_time(ready: datetime | None, starts: tuple[datetime, ...]) -> tuple[bool, str]:
    """Ready by 07:30, or within 15 minutes of a start after 07:00 (the catch-up on start, 02 D14)."""
    if ready is None:
        return False, "no briefing"
    if ready.time() <= READY_BY:
        return True, "by 07:30"
    before = [start for start in starts if start <= ready]
    if before and max(before).time() >= PREPARE_FROM and ready - max(before) <= AFTER_START:
        start = max(before)
        return True, f"{(ready - start).seconds // 60} min after the start at {start:%H:%M}"
    return False, "late"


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
        good, _ = on_time(day.ready, day.starts)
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
        good, why = on_time(day.ready, day.starts)
        kept = f"{day.ready:%H:%M}" if day.ready else "–"
        mark = "yes" if good else "**no**"
        linked = f"{day.linked} of {day.emails}" if day.ready else "–"
        hosts = ", ".join(sorted(day.hosts)) or "–"
        rows.append(f"| {day.day:%a %d %b} | {kept} | {mark}: {why} | {linked} | {hosts} |")
    return "\n".join(rows)


def all_days(since: date, today: date) -> list[date]:
    return [since + timedelta(days=n) for n in range((today - since).days + 1)]


async def read_days(conn: Any, user_id: Any, since: date) -> tuple[list[Day], date]:
    """One user's days, from the database (rows as dicts): every query here filters by that user, except the start
    rows, which belong to no user."""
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
    by_day = {row["for_date"]: row for row in kept}
    days = []
    for day in all_days(since, today):
        that_day = tuple(sorted(s for s in starts if s.date() == day))
        row = by_day.get(day)
        if row is None:
            days.append(Day(day, None, that_day))
            continue
        emails = list((row["card"] or {}).get("emails") or [])
        count, linked, hosts = links(emails)
        days.append(Day(day, row["generated_at"].astimezone(zone), that_day, count, linked, hosts))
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
    async with postgres_pool(settings.database_url.get_secret_value()) as pool:
        users = await PostgresStore(pool).users()
        if not users:
            print("No signed-in users in the database.", file=sys.stderr)
            return 2
        for number, user in enumerate(users, 1):
            async with pool.connection() as conn:
                days, today = await read_days(conn, user.user_id, args.since)
            print(f"User {number} of {len(users)}, today {today:%a %d %b}:\n")
            print(table(days, working))
            done = streak(days, working, today)
            print(f"\nWorking days in a row on time with every email linked: {done} of {GOAL}.")
    return 0


if __name__ == "__main__":
    loop: dict[str, Any] = {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    raise SystemExit(asyncio.run(main(sys.argv[1:]), **loop))
