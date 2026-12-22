"""Background jobs (07 Phase 1 task 6): the triage rules, the store, and the jobs on DemoCo's mock Graph."""

from __future__ import annotations

import json
import logging
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest

from m365_assistant.agent import briefing, triage
from m365_assistant.config import DataClass
from m365_assistant.db.store import Label, MemoryStore
from m365_assistant.graph import GraphError, SignInRequired, UserContext
from m365_assistant.graph.mock import MockGraph
from m365_assistant.jobs import Jobs
from m365_assistant.jobs.runner import INBOX
from m365_assistant.llm import LLMError
from m365_assistant.tools.session import ToolSession
from tests.fakes import LOCAL, FakeProvider
from tests.unit.test_agent_briefing import ME, mail, router_with

# -- the triage rules -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("message", "needs", "priority", "reason"),
    [
        (mail("mine", sender=ME), False, 0, "from_you"),
        (mail("read", read=True, high=True), False, 0, "read"),
        (mail("urgent", to="team@democo.example", high=True), True, 3, "important"),
        (mail("outside urgent", sender="x@mail.example", high=True), True, 2, "to_you"),  # outsiders can set it too
        (mail("outside list", sender="x@mail.example", to="team@democo.example", high=True), False, 0, "not_addressed"),
        (mail("to me", to=ME.upper()), True, 2, "to_you"),
        (mail("list", to="team@democo.example"), False, 0, "not_addressed"),
    ],
)
def test_triage_rules(message: Any, needs: bool, priority: int, reason: str) -> None:
    found = triage.label(message, ME)
    assert (found.needs_action, found.priority, found.reason) == (needs, priority, reason)
    assert found.message_id == message.id and found.received == message.received


def test_cc_only() -> None:
    from dataclasses import replace

    from m365_assistant.graph.records import Address

    copied = replace(mail("cc"), to=(Address("t", "team@democo.example"),), cc=(Address("me", ME),))
    assert triage.label(copied, ME).reason == "cc_only" and not triage.label(copied, ME).needs_action


def test_needing_action_order_matches_the_briefing() -> None:
    messages = [mail("old"), mail("newer", hours=2), mail("urgent cc", to="x@democo.example", high=True)]
    assert [m.subject for m in triage.needing_action(messages, ME)] == ["urgent cc", "newer", "old"]
    assert briefing.needs_you(messages, ME) == triage.needing_action(messages, ME)


@pytest.mark.parametrize(
    ("day", "days", "working"),
    [
        (date(2027, 1, 21), (), True),  # Thursday
        (date(2027, 1, 23), (), False),  # Saturday
        (date(2027, 1, 24), ("sunday", "monday", "tuesday", "wednesday", "thursday"), True),
        (date(2027, 1, 22), ("sunday", "monday", "tuesday", "wednesday", "thursday"), False),
    ],
)
def test_working_days(day: date, days: tuple[str, ...], working: bool) -> None:
    assert briefing.is_working_day(day, days) is working


# -- the store ------------------------------------------------------------------------------------------------

T0 = datetime(2027, 1, 21, 5, tzinfo=UTC)


class Clock:
    def __init__(self, now: datetime = T0) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


async def test_memory_store_keeps_users_apart_and_expires() -> None:
    clock = Clock()
    store = MemoryStore(clock=clock)
    alice, bob = uuid4(), uuid4()
    day = date(2027, 1, 21)
    await store.save_briefing(alice, day, {"emails": [{"id": "E1"}]}, T0 + timedelta(days=14))
    assert await store.briefing(alice, day) == {"emails": [{"id": "E1"}]}
    assert await store.briefing(bob, day) is None
    (await store.briefing(alice, day) or {})["emails"].clear()  # a copy: changing it changes nothing stored
    assert await store.briefing(alice, day) == {"emails": [{"id": "E1"}]}

    label = Label("m1", True, 2, "to_you", T0)
    await store.save_labels(alice, [label], T0 + timedelta(days=1))
    assert await store.labels(alice) == {"m1": label} and await store.labels(bob) == {}
    await store.forget_labels(bob, ["m1"])
    assert await store.labels(alice) == {"m1": label}

    clock.now = T0 + timedelta(days=2)
    assert await store.labels(alice) == {}
    assert await store.purge() == {"briefings": 0, "mail_triage": 1}
    clock.now = T0 + timedelta(days=15)
    assert await store.briefing(alice, day) is None
    assert await store.purge() == {"briefings": 1, "mail_triage": 0}

    await store.add_feedback(alice, "results", "abc", -1)
    assert store.feedback == [(alice, "results", "abc", -1)]


# -- the jobs on DemoCo -----------------------------------------------------------------------------------------

SUMMARY = json.dumps({"top_items": [{"ref": "E1", "summary": "Sami asks you to welcome the new hire", "why": ""}]})


class ExpiringGraph:
    """The mock Graph, but a delta link that starts with `expired` gets Graph's 410 for an expired sync state."""

    def __init__(self, inner: MockGraph, status: int = 410, code: str = "SyncStateNotFound") -> None:
        self.inner, self.status, self.code = inner, status, code
        self.now = inner.now

    async def get(self, user: UserContext, path: str, **kwargs: Any) -> Any:
        if path.startswith("expired"):
            raise GraphError(self.status, self.code, "The sync state has expired.")
        return await self.inner.get(user, path, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)


def jobs_for(
    graph: Any,
    omar: UserContext,
    *replies: str | Exception,
    prepare_at: str = "07:00",
    chat: FakeProvider | None = None,
) -> Jobs:
    store = MemoryStore([omar], clock=lambda: graph.now)
    router = router_with(chat or FakeProvider("chat", LOCAL, list(replies)))
    return Jobs(
        store=store,
        session_for=lambda user: ToolSession(user, graph, now=lambda: graph.now),
        router=router,
        data=DataClass.SYNTHETIC,
        prepare_at=prepare_at,
        purge=store.purge,
        clock=lambda: graph.now,
    )


async def test_triage_labels_the_inbox_then_follows_the_delta_link(graph: MockGraph, omar: UserContext) -> None:
    jobs = jobs_for(graph, omar)
    store: Any = jobs.store
    session = jobs.session_for(omar)
    labelled = await jobs.triage(session)
    labels = await store.labels(omar.user_id)
    assert labelled == len(labels) > 0
    assert any(label.needs_action for label in labels.values())
    assert {label.reason for label in labels.values()} <= {"from_you", "read", "important", "to_you", "cc_only",
                                                           "not_addressed"}  # fmt: skip
    link = await store.delta_link(omar.user_id, INBOX)
    assert link
    assert await jobs.triage(session) == 0  # nothing new since
    assert await store.labels(omar.user_id) == labels


@pytest.mark.parametrize(
    ("status", "code"), [(410, "SyncStateNotFound"), (400, "SyncStateInvalid"), (410, "Gone"), (400, "BadRequest")]
)
async def test_an_expired_delta_link_starts_again(graph: MockGraph, omar: UserContext, status: int, code: str) -> None:
    expiring = ExpiringGraph(graph, status, code)
    jobs = jobs_for(expiring, omar)
    await jobs.store.save_delta_link(omar.user_id, INBOX, "expired-link")
    assert await jobs.triage(jobs.session_for(omar)) > 0
    assert await jobs.store.delta_link(omar.user_id, INBOX) != "expired-link"


@pytest.mark.parametrize(("status", "code"), [(403, "ErrorAccessDenied"), (400, "Undocumented"), (503, "x")])
async def test_other_delta_errors_are_not_hidden(graph: MockGraph, omar: UserContext, status: int, code: str) -> None:
    jobs = jobs_for(ExpiringGraph(graph, status, code), omar)
    await jobs.store.save_delta_link(omar.user_id, INBOX, "expired-link")
    with pytest.raises(GraphError):
        await jobs.triage(jobs.session_for(omar))


async def test_the_briefing_is_prepared_once_and_reused(graph: MockGraph, omar: UserContext) -> None:
    jobs = jobs_for(graph, omar, SUMMARY)
    session = jobs.session_for(omar)
    assert await jobs.brief(session) is True  # 09:00 in Dubai: after 07:00, so it catches up
    today = date(2027, 1, 21)
    kept = await jobs.store.briefing(omar.user_id, today)
    assert kept is not None and kept["language"] == "en" and kept["summarised"]
    assert kept["emails"][0]["summary"] == "Sami asks you to welcome the new hire"
    assert "meetings" not in kept  # read again when shown
    assert await jobs.brief(session) is False  # already ready

    # "Brief me" uses it: no second model call, and the meetings are read again.
    fresh = ToolSession(omar, graph, now=lambda: graph.now)
    shown = await briefing.todays(fresh, jobs.router, DataClass.SYNTHETIC, "en", deadline=1e12, store=jobs.store)
    assert shown.summarised and [m["title"] for m in shown.meetings] == ["Fleet planning"]
    assert shown.emails[0]["summary"] == "Sami asks you to welcome the new hire"
    assert shown.emails[0]["ref"] == "E1" and fresh.sources["E1"].graph_id == kept["emails"][0]["id"]
    assert shown.text.startswith("Good morning, Omar")


async def test_brief_me_reads_mail_again_and_reuses_the_lines(graph: MockGraph, omar: UserContext) -> None:
    """22 December 2026: "brief me" showed the kept briefing, so mail marked unread since the morning, and mail the
    user's rules filed in folders, were missing. Now the mail is read each time, and only new emails go to the
    model: lines it wrote before come from the kept briefing or from memory."""
    new_line = {"top_items": [{"ref": f"E{n}", "summary": "Ahmed asks for the fleet figures", "why": ""}
                              for n in range(1, 7)]}  # fmt: skip
    chat = FakeProvider("chat", LOCAL, [SUMMARY, json.dumps(new_line)])
    jobs = jobs_for(graph, omar, chat=chat)
    assert await jobs.brief(jobs.session_for(omar)) is True
    today = date(2027, 1, 21)
    kept = await jobs.store.briefing(omar.user_id, today)
    assert kept is not None
    box = graph.mailboxes["omar.haddad"]
    box[kept["emails"][0]["id"]].is_read = True  # read since the morning
    (arrived,) = graph.deliver("ahmed.almansoori", ["omar.haddad"], "Fleet figures", "Can you send them?").values()
    box[arrived].folder = "Suppliers"  # filed by a rule of the user's
    lines = briefing.Lines()

    fresh = ToolSession(omar, graph, now=lambda: graph.now)
    shown = await briefing.todays(
        fresh, jobs.router, DataClass.SYNTHETIC, "en", deadline=1e12, store=jobs.store, lines=lines
    )
    ids = [email["id"] for email in shown.emails]
    assert kept["emails"][0]["id"] not in ids and arrived in ids
    filed = shown.emails[ids.index(arrived)]
    assert filed["summary"] == "Ahmed asks for the fleet figures" and filed["folder"] == "Suppliers"
    assert "in Suppliers" in shown.text and "Unread mail: " in shown.text and "· 1 in Suppliers." in shown.text
    assert len(chat.calls) == 2 and chat.calls[1][1].content.count("<<untrusted") == 1  # the new email only
    assert await jobs.store.briefing(omar.user_id, today) == kept  # the morning's record stays

    again = await briefing.todays(
        ToolSession(omar, graph, now=lambda: graph.now),
        jobs.router,
        DataClass.SYNTHETIC,
        "en",
        deadline=1e12,
        store=jobs.store,
        lines=lines,
    )
    assert len(chat.calls) == 2 and again.emails[ids.index(arrived)]["summary"] == filed["summary"]


async def test_brief_me_shows_the_kept_briefing_when_mail_cant_be_read(
    graph: MockGraph, omar: UserContext, caplog: pytest.LogCaptureFixture
) -> None:
    jobs = jobs_for(graph, omar, SUMMARY)
    assert await jobs.brief(jobs.session_for(omar)) is True
    kept = await jobs.store.briefing(omar.user_id, date(2027, 1, 21))
    assert kept is not None
    graph.inject_failure("/me/messages", GraphError(503, "ServiceUnavailable", "Try again later."))
    fresh = ToolSession(omar, graph, now=lambda: graph.now)
    with caplog.at_level(logging.WARNING):
        shown = await briefing.todays(fresh, jobs.router, DataClass.SYNTHETIC, "en", deadline=1e12, store=jobs.store)
    assert [e["id"] for e in shown.emails] == [e["id"] for e in kept["emails"]]
    assert shown.emails[0]["summary"] == "Sami asks you to welcome the new hire"
    assert "Briefing shown as kept: Graph 503" in caplog.text

    graph.inject_failure("/me/messages", GraphError(503, "ServiceUnavailable", "Try again later."))
    with pytest.raises(GraphError):  # none kept in Arabic, so nothing to show instead
        await briefing.todays(fresh, jobs.router, DataClass.SYNTHETIC, "ar", deadline=1e12, store=jobs.store)


async def test_a_briefing_in_another_language_is_made_fresh(graph: MockGraph, omar: UserContext) -> None:
    jobs = jobs_for(graph, omar, SUMMARY, SUMMARY)
    await jobs.brief(jobs.session_for(omar))
    kept = await jobs.store.briefing(omar.user_id, date(2027, 1, 21))
    fresh = ToolSession(omar, graph, now=lambda: graph.now)
    shown = await briefing.todays(fresh, jobs.router, DataClass.SYNTHETIC, "ar", deadline=1e12, store=jobs.store)
    assert shown.text.startswith("صباح الخير")
    # The morning's stays kept (22 December 2026: an Arabic request had replaced it, and its time with it).
    assert await jobs.store.briefing(omar.user_id, date(2027, 1, 21)) == kept


async def test_a_kept_briefing_is_never_replaced(graph: MockGraph, omar: UserContext) -> None:
    jobs = jobs_for(graph, omar, SUMMARY)
    session = jobs.session_for(omar)
    assert await jobs.brief(session) is True
    today = date(2027, 1, 21)
    kept = await jobs.store.briefing(omar.user_id, today)
    other = briefing.Briefing("", [], [], True, {}, today.isoformat(), "Omar")
    assert await briefing.keep(jobs.store, session, other, "ar", 14) is False
    assert await jobs.store.briefing(omar.user_id, today) == kept


async def test_the_job_keeps_a_briefing_asked_for_meanwhile(
    graph: MockGraph, omar: UserContext, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A briefing asked for in chat while the job prepares one is kept first: the job's isn't kept over it."""
    jobs = jobs_for(graph, omar, SUMMARY)
    session = jobs.session_for(omar)
    today = date(2027, 1, 21)
    prepare = briefing.prepare

    async def asked_meanwhile(*args: Any, **kwargs: Any) -> briefing.Briefing:
        made = await prepare(*args, **kwargs)
        chat = briefing.Briefing("", [], [], True, {}, today.isoformat(), "Omar")
        assert await briefing.keep(jobs.store, session, chat, "en", 14)
        return made

    monkeypatch.setattr(briefing, "prepare", asked_meanwhile)
    with caplog.at_level(logging.INFO):
        assert await jobs.brief(session) is False
    assert (await jobs.store.briefing(omar.user_id, today) or {})["emails"] == []  # the chat's stays
    assert "one was kept meanwhile" in caplog.text and "Briefing ready" not in caplog.text


async def test_no_briefing_before_the_time_or_without_summaries(graph: MockGraph, omar: UserContext) -> None:
    early = jobs_for(graph, omar, SUMMARY, prepare_at="10:00")  # it's 09:00 in Dubai
    assert await early.brief(early.session_for(omar)) is False
    down = jobs_for(graph, omar, LLMError("Ollama isn't running."))
    assert await down.brief(down.session_for(omar)) is False
    assert await down.store.briefing(omar.user_id, date(2027, 1, 21)) is None  # tried again next tick


async def test_no_briefing_on_a_day_off(graph: MockGraph, omar: UserContext, monkeypatch: pytest.MonkeyPatch) -> None:
    jobs = jobs_for(graph, omar, SUMMARY)
    monkeypatch.setattr(briefing, "is_working_day", lambda _day, _days: False)
    assert await jobs.brief(jobs.session_for(omar)) is False


async def test_a_tick_runs_every_job_and_purges_once_a_day(
    graph: MockGraph, omar: UserContext, caplog: pytest.LogCaptureFixture
) -> None:
    jobs = jobs_for(graph, omar, SUMMARY)
    purges: list[int] = []

    async def purge() -> dict[str, int]:
        purges.append(1)
        return {"briefings": 0}

    jobs.purge = purge
    with caplog.at_level(logging.INFO, logger="m365_assistant.jobs.runner"):
        await jobs.tick()
        await jobs.tick()
    assert purges == [1]
    assert await jobs.store.briefing(omar.user_id, date(2027, 1, 21)) is not None
    assert await jobs.store.delta_link(omar.user_id, INBOX)
    assert "Purge: briefings 0" in caplog.text and "Sami" not in caplog.text


async def test_one_failing_job_never_stops_the_others(
    graph: MockGraph, omar: UserContext, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    jobs = jobs_for(graph, omar, SUMMARY)

    async def broken(_session: Any) -> int:
        raise RuntimeError("secret body text")

    monkeypatch.setattr(jobs, "triage", broken)
    with caplog.at_level(logging.INFO):
        await jobs.tick()
    assert await jobs.store.briefing(omar.user_id, date(2027, 1, 21)) is not None
    assert "Job triage failed: RuntimeError at test_jobs.py:" in caplog.text
    assert "secret body text" not in caplog.text


async def test_signed_out_users_and_a_down_database_are_skipped(
    graph: MockGraph, omar: UserContext, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    jobs = jobs_for(graph, omar)

    async def signed_out(_session: Any) -> int:
        raise SignInRequired()

    monkeypatch.setattr(jobs, "triage", signed_out)
    monkeypatch.setattr(jobs, "brief", signed_out)
    with caplog.at_level(logging.INFO):
        await jobs.tick()
    assert "Job triage skipped: the user must sign in again" in caplog.text

    async def down() -> list[UserContext]:
        raise OSError("connection refused")

    monkeypatch.setattr(jobs.store, "users", down)
    await jobs.tick()
    assert "Job users failed: OSError" in caplog.text
