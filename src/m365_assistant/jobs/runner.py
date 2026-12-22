"""The background jobs, on one tick every 5 minutes (02 D14: a small built-in loop, no scheduler library).

On each tick, for each signed-in user:
- **Inbox triage.** Inbox changes since the last delta link (G10), labelled by the triage rules (agent/triage.py).
  The first sync, or one after the delta link has expired, starts from the previous working day.
- **The daily briefing.** From `BRIEFING_PREPARE_AT` (07:00) in the user's own time zone, on their working days, if
  today's isn't ready yet. So a PC that starts at 08:15 catches up on the first tick. It's written in the mailbox's
  language and kept only with its summaries: if the model is down, the next tick tries again.

And once a day, the retention purge (05 §11).

A job's failure is logged with its type and line only, and never stops the other jobs or the next tick. A user who
must sign in again is skipped until they do.
"""

from __future__ import annotations

import asyncio
import logging
import time as clock_time
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, time, timedelta
from pathlib import PurePath
from typing import Any

from ..agent import briefing as briefing_workflow
from ..agent import triage
from ..config import DataClass
from ..db.store import Store
from ..graph import GraphError, SignInRequired, UserContext
from ..graph import mail as graph_mail
from ..llm import LLMRouter
from ..text import Language
from ..tools.session import ToolSession

log = logging.getLogger(__name__)

TICK_SECONDS = 300
BRIEFING_SECONDS = 300  # the briefing's summary call on this CPU takes about a minute
INBOX = "inbox"
EXPIRED_DELTA = {"SyncStateNotFound", "SyncStateInvalid", "ResyncRequired", "InvalidSyncState"}
# Our own client's refusals: a bug to fix, never a reason to start again.
OUR_REFUSALS = {"Undocumented", "BadPath", "WrongKind"}


class Jobs:
    def __init__(
        self,
        *,
        store: Store,
        session_for: Callable[[UserContext], ToolSession],
        router: LLMRouter,
        data: DataClass,
        prepare_at: str = "07:00",
        keep_days: int = 14,
        purge: Callable[[], Awaitable[dict[str, int]]] | None = None,
        tick_seconds: float = TICK_SECONDS,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.store = store
        self.session_for = session_for
        self.router = router
        self.data = data
        hours, minutes = prepare_at.split(":")
        self.prepare_at = time(int(hours), int(minutes))
        self.keep_days = keep_days
        self.purge = purge
        self.tick_seconds = tick_seconds
        self.clock = clock
        self.purged_on: date | None = None
        self.ticked_at: float | None = None  # time.monotonic() when the last tick started

    async def run_forever(self) -> None:
        while True:
            await self.tick()
            await asyncio.sleep(self.tick_seconds)

    async def tick(self) -> None:
        self.ticked_at = clock_time.monotonic()
        try:
            users = await self.store.users()
        except Exception as error:  # the database is down: try again next tick
            _failed("users", error)
            return
        for user in users:
            session = self.session_for(user)
            await self._safely("triage", lambda s=session: self.triage(s))
            await self._safely("briefing", lambda s=session: self.brief(s))
        today = self.clock().date()
        if self.purge is not None and self.purged_on != today:
            self.purged_on = today
            await self._safely("purge", self._purge)

    async def healthy(self) -> bool:
        """The loop is running: a tick started within two waits and a slow briefing (a flag on /healthz,
        02 §9)."""
        stale_after = 2 * self.tick_seconds + BRIEFING_SECONDS
        return self.ticked_at is not None and clock_time.monotonic() - self.ticked_at <= stale_after

    # -- the jobs -----------------------------------------------------------------------------------------------

    async def triage(self, session: ToolSession) -> int:
        """Label the inbox's new and changed mail. Returns how many were labelled."""
        user = session.user
        link = await self.store.delta_link(user.user_id, INBOX)
        changes = None
        if link:
            try:
                changes = await graph_mail.inbox_changes(session.graph, user, delta_link=link)
            except GraphError as error:
                if isinstance(error, SignInRequired) or not _expired(error):
                    raise
                log.info("Inbox delta link expired (%s): starting again", error.code)
        if changes is None:
            style, settings = await session.style(), await session.settings()
            start = briefing_workflow.previous_working_day(style.today(), settings.working_days)
            changes = await graph_mail.inbox_changes(session.graph, user, received_since=style.day_start(start))
        me = (await session.profile()).email
        labels = [triage.label(mail, me) for mail in changes.messages if mail.sender is not None]
        until = session.now() + timedelta(days=self.keep_days)
        await self.store.save_labels(user.user_id, labels, until)
        await self.store.forget_labels(user.user_id, changes.removed_ids)
        await self.store.save_delta_link(user.user_id, INBOX, changes.delta_link)
        return len(labels)

    async def brief(self, session: ToolSession) -> bool:
        """Prepare today's briefing if it's due and not ready. Returns whether one was kept."""
        style, settings = await session.style(), await session.settings()
        today = style.today()
        if not briefing_workflow.is_working_day(today, settings.working_days):
            return False
        if style.local(style.now).time() < self.prepare_at:
            return False
        if await self.store.briefing(session.user.user_id, today) is not None:
            return False
        language: Language = "ar" if settings.language.lower().startswith("ar") else "en"
        deadline = clock_time.monotonic() + BRIEFING_SECONDS
        made = await briefing_workflow.prepare(session, self.router, self.data, language, deadline=deadline)
        if not made.summarised:
            log.info("Briefing not kept: no summaries yet, trying again next tick")
            return False
        if not await briefing_workflow.keep(self.store, session, made, language, self.keep_days):
            log.info("Briefing not kept: one was kept meanwhile, asked for in chat")
            return False
        log.info("Briefing ready: %s meetings, %s emails", len(made.meetings), len(made.emails))
        return True

    async def _purge(self) -> None:
        assert self.purge is not None  # noqa: S101 (checked by the caller)
        counts = await self.purge()
        log.info("Purge: %s", ", ".join(f"{name} {count}" for name, count in sorted(counts.items())))

    async def _safely(self, name: str, job: Callable[[], Awaitable[Any]]) -> None:
        try:
            await job()
        except SignInRequired:
            log.info("Job %s skipped: the user must sign in again", name)
        except Exception as error:  # one job's failure never stops the others
            _failed(name, error)


def _expired(error: GraphError) -> bool:
    """A delta link Graph won't take any more. The real tenant answers a token it doesn't know with a plain
    400 BadRequest (04 §11), so any 400 from Graph counts, and a fresh sync from the last working day follows."""
    if error.code in OUR_REFUSALS:
        return False
    return error.status in {400, 410} or error.code in EXPIRED_DELTA


def _failed(name: str, error: BaseException) -> None:
    frame = error.__traceback__
    while frame is not None and frame.tb_next is not None:
        frame = frame.tb_next
    where = f"{PurePath(frame.tb_frame.f_code.co_filename).name}:{frame.tb_lineno}" if frame else "?"
    log.error("Job %s failed: %s at %s", name, type(error).__name__, where)
