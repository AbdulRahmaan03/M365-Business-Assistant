"""Leak test (05 §16, 07 Phase 1): a whole synthetic session leaves no content in the logs.

Marker words are planted where content lives: an email's subject and body, the planner's keywords, the model's
summaries and a Graph error's text. The session then runs as the bot runs it: a find with its "Which Ahmed?"
question and a click on a button, a find that shows the planted email, a find that fails, the briefing, 👍, and a
tick of the background jobs (triage, the briefing, the purge). Every log record, formatted as the app writes it,
must be free of the markers and of the names and subjects in the mailbox. The stored triage labels and feedback
hold no content either.
"""

from __future__ import annotations

import json
import logging
from types import SimpleNamespace
from typing import Any

import pytest

from m365_assistant.agent.assistant import Agent
from m365_assistant.config import DataClass
from m365_assistant.db.store import MemoryStore
from m365_assistant.graph import GraphError, UserContext
from m365_assistant.graph.mock import MockGraph
from m365_assistant.jobs import Jobs
from m365_assistant.logging_setup import JsonFormatter
from m365_assistant.teams import handlers
from m365_assistant.tools.session import ToolSession
from tests.unit.test_agent import found, make_bot
from tests.unit.test_teams_handlers import FakeContext

MARK = "QZLEAK"
MAILBOX_WORDS = ("Sarah Collins", "Ahmed Al Mansoori", "Ahmed Saleh", "Final proposal v3", "Gulf Retail", "pallets")


def summaries() -> str:
    items = [{"ref": f"E{n}", "summary": f"{MARK}SUMMARY {n}", "why": f"{MARK}WHY"} for n in range(1, 6)]
    return json.dumps({"top_items": items})


def cards(activity: Any) -> str:
    return json.dumps([a.content.model_dump(by_alias=True, exclude_none=True) for a in activity.attachments or []])


class Session:
    def __init__(self, graph: MockGraph, omar: UserContext) -> None:
        plans = [  # each "find ..." takes the find fast path
            found(people=["Ahmed"], keywords=["proposal"]),
            found(keywords=[f"{MARK}SUBJECT"]),
            found(keywords=[f"{MARK}AGAIN"]),
        ]
        self.bot = make_bot(graph, plans, [summaries(), summaries()])
        self.store = MemoryStore([omar], clock=lambda: graph.now)

        def session_for(_user: UserContext | None) -> ToolSession:
            return ToolSession(omar, graph, now=lambda: graph.now)

        self.handlers = handlers.Handlers(agent=Agent(self.bot.assistant, session_for, self.store))
        self.jobs = Jobs(
            store=self.store,
            session_for=session_for,
            router=self.bot.assistant.router,
            data=DataClass.SYNTHETIC,
            purge=self.store.purge,
            clock=lambda: graph.now,
        )
        self.shown: list[str] = []

    def _context(self, **kwargs: Any) -> FakeContext:
        ctx = FakeContext(**kwargs)
        ctx.activity.conversation = SimpleNamespace(id="chat-1")
        return ctx

    async def say(self, text: str) -> None:
        ctx = self._context(text=text)
        await self.handlers.on_message(ctx)  # type: ignore[arg-type]
        replies = [event for kind, event in ctx.stream.events if kind == "emit"] + ctx.sent
        self.shown += [cards(r) + str(getattr(r, "text", "")) for r in replies]

    async def click(self, verb: str, data: dict[str, Any]) -> None:
        ctx = self._context(verb=verb, data=data)
        await self.handlers.on_card_action(ctx)  # type: ignore[arg-type]
        self.shown += [cards(r) for r in ctx.sent]


async def test_a_session_leaves_no_content_in_the_logs(
    graph: MockGraph, omar: UserContext, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    graph.deliver(
        "sarah.collins", ["omar.haddad"], f"{MARK}SUBJECT pallets for Dubai", f"{MARK}BODY please confirm the pallets"
    )
    session = Session(graph, omar)

    await session.say("find the proposal from Ahmed")  # the "Which Ahmed?" question
    await session.click("find.choose", {"choice": 0, "language": "en"})
    await session.say(f"find {MARK}SUBJECT")  # finds the planted email
    graph.inject_failure("/search/query", GraphError(500, "InternalServerError", f"{MARK}GRAPHERROR detail"))
    await session.say(f"find {MARK}AGAIN")  # Graph fails
    await session.say("brief me")
    await session.click("feedback", {"target": "briefing:2027-01-21", "rating": 1, "language": "en"})
    await session.jobs.tick()

    shown = "\n".join(session.shown)
    assert f"{MARK}SUBJECT" in shown and f"{MARK}SUMMARY" in shown  # the content reached the user...
    logged = "\n".join(JsonFormatter().format(record) for record in caplog.records)
    assert "Turn: ok, reply question" in logged and "Turn: graph_500" in logged
    assert "Briefing ready" in logged and "Purge:" in logged
    assert MARK not in logged  # ...and never the logs
    for words in MAILBOX_WORDS:
        assert words not in logged
    assert MARK not in repr(session.store.triage) and MARK not in repr(session.store.feedback)
