"""The agent graph and the assistant's turn (07 Phase 1 task 5): routing, the clarifying question and its answer,
user isolation, failures, logs without content, and checkpoints that hold plain data only. On DemoCo, with
scripted model replies."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from pydantic import BaseModel

from m365_assistant.agent import find, replies
from m365_assistant.agent.assistant import Assistant, Reply, strict_serializer
from m365_assistant.agent.graph import is_briefing_request
from m365_assistant.agent.skills import load_skill
from m365_assistant.config import DataClass
from m365_assistant.graph import GraphError, SignInRequired, UserContext
from m365_assistant.graph.mock import MockGraph
from m365_assistant.llm import LLMError, LLMRouter, ProviderRegistry, Task
from m365_assistant.llm.types import LLMResult, Message
from m365_assistant.tools.session import ToolSession
from tests.fakes import LOCAL, FakeProvider

CHAT = "chat-1"


def plan(**fields: Any) -> str:
    base: dict[str, Any] = {"intent": "find", "language": "en", "people": [], "time_phrase": None,
                            "sources": ["mail"], "keywords": [], "target": None, "confidence": 0.9}  # fmt: skip
    return json.dumps({**base, **fields})


def found(**fields: Any) -> str:
    """The find fast path's reply (a FindPlan): what a recognised find request searches for."""
    return json.dumps({"people": [], "time_phrase": None, "keywords": [], **fields})


SUMMARY = json.dumps({"top_items": []})


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@dataclass
class Bot:
    assistant: Assistant
    fast: FakeProvider
    chat: FakeProvider
    graph: MockGraph
    clock: Clock
    progress: list[str]

    async def say(self, text: str, user: UserContext, conversation: str = CHAT) -> Reply:
        session = ToolSession(user, self.graph, now=lambda: self.graph.now)
        return await self.assistant.handle(session, conversation, text, self.progress.append)


def make_bot(graph: MockGraph, plans: list[str | Exception], summaries: list[str | Exception] = (), **kw: Any) -> Bot:
    fast = FakeProvider("fast", LOCAL, plans)
    chat = FakeProvider("chat", LOCAL, list(summaries) or [SUMMARY])
    router = LLMRouter(ProviderRegistry(DataClass.SYNTHETIC, {Task.PLAN: [fast], Task.SUMMARISE: [chat]}))
    clock = Clock()
    checkpointer = InMemorySaver(serde=strict_serializer())
    assistant = Assistant(
        router, DataClass.SYNTHETIC, checkpointer, max_turn_seconds=kw.get("seconds", 60), clock=clock
    )
    return Bot(assistant, fast, chat, graph, clock, [])


# -- routing ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fields", "kind", "starts"),
    [
        ({"keywords": ["forklift"]}, "results", "emails found"),
        ({"intent": "ask", "keywords": ["forklift"]}, "results", replies.ASK_NOTE["en"]),
        ({"intent": "summarise", "keywords": ["forklift"]}, "results", replies.ASK_NOTE["en"]),
        ({"intent": "help"}, "help", ""),
        ({"intent": "draft_email"}, "text", replies.NOT_YET["write"]["en"]),
        ({"intent": "meeting_cancel"}, "text", replies.NOT_YET["write"]["en"]),
        ({"intent": "meeting_prep"}, "text", replies.NOT_YET["meeting_prep"]["en"]),
        ({"intent": "followups"}, "text", replies.NOT_YET["followups"]["en"]),
        ({"intent": "memory"}, "text", replies.NOT_YET["memory"]["en"]),
        ({"intent": "other"}, "text", replies.NOT_YET["other"]["en"]),
        ({"intent": "find", "confidence": 0.3}, "text", replies.NOT_SURE["en"]),
        ({"keywords": []}, "text", replies.NEED_WORDS["en"]),
        ({"intent": "other", "language": "ar"}, "text", replies.NOT_YET["other"]["ar"]),
    ],
)
async def test_each_intent_gets_its_reply(
    graph: MockGraph, omar: UserContext, fields: dict[str, Any], kind: str, starts: str
) -> None:
    bot = make_bot(graph, [plan(**fields)])
    reply = await bot.say("a request", omar)
    assert reply.kind == kind
    assert (starts in reply.text.splitlines()[0]) if starts else reply.text == ""
    assert len(bot.fast.calls) == 1 and bot.chat.calls == []
    assert bot.progress[0] == replies.WORKING["en"]  # shown before the plan, in the message's script


async def test_a_planned_briefing(graph: MockGraph, omar: UserContext) -> None:
    bot = make_bot(graph, [plan(intent="briefing")])
    reply = await bot.say("what does my day look like?", omar)
    assert reply.kind == "briefing" and reply.text.startswith("Good morning, Omar")
    assert len(bot.chat.calls) == 1 and reply.data["summarised"] and len(reply.data["emails"]) == 5


@pytest.mark.parametrize(
    ("phrase", "language"),
    [("yesterday's", "en"), ("tomorrow", "en"), ("next Monday", "en"), ("أمس", "ar"), ("بكرة", "ar")],
)
async def test_a_briefing_for_another_day_says_only_today_s_exists(
    graph: MockGraph, omar: UserContext, phrase: str, language: str
) -> None:
    """22 December 2026: "Show yesterday's meetings" got today's card, with nothing to say it was today's."""
    bot = make_bot(graph, [plan(intent="briefing", time_phrase=phrase, language=language)])
    reply = await bot.say("show those meetings", omar)
    assert reply.kind == "text" and reply.text == replies.OTHER_DAYS[language]
    assert bot.chat.calls == []  # nothing prepared


@pytest.mark.parametrize("text", ["What's on tomorrow?", "What meetings do I have tomorrow?", "اجتماعات الأمس"])
async def test_a_briefing_for_another_day_is_seen_in_the_message(
    graph: MockGraph, omar: UserContext, text: str
) -> None:
    """The planner often leaves the day out of its time phrase (22 December 2026, the local model)."""
    bot = make_bot(graph, [plan(intent="briefing", time_phrase=None)])
    reply = await bot.say(text, omar)
    assert reply.kind == "text" and reply.text == replies.OTHER_DAYS["en"]


@pytest.mark.parametrize("phrase", [None, "today", "this morning", "this week", "اليوم", "my day"])
async def test_a_briefing_for_today_is_shown(graph: MockGraph, omar: UserContext, phrase: str | None) -> None:
    bot = make_bot(graph, [plan(intent="briefing", time_phrase=phrase)])
    reply = await bot.say("what does today look like?", omar)
    assert reply.kind == "briefing"


@pytest.mark.parametrize("text", ["Brief me!", "good   morning", "صباح الخير", "ملخص اليوم", "What's on my plate?"])
async def test_briefing_phrases_skip_the_planner(graph: MockGraph, omar: UserContext, text: str) -> None:
    bot = make_bot(graph, [])
    reply = await bot.say(text, omar)
    assert reply.kind == "briefing" and bot.fast.calls == []
    assert bot.progress == [replies.PREPARING_BRIEFING[reply.language]]


def test_briefing_phrases() -> None:
    assert is_briefing_request(" Brief  me. ") and not is_briefing_request("brief me on the contract")


# -- the find fast path ---------------------------------------------------------------------------------------------


async def test_a_find_request_takes_the_fast_path(graph: MockGraph, omar: UserContext) -> None:
    bot = make_bot(graph, [found(keywords=["forklift"])])
    reply = await bot.say("Find the forklift emails", omar)
    assert reply.kind == "results" and reply.text.startswith(f"{len(reply.data['results'])} emails found")
    (call,) = bot.fast.calls
    assert call[0].content == load_skill("find-request").body and call[1].content == "Find the forklift emails"
    state = await bot.assistant.graph.aget_state({"configurable": {"thread_id": f"{omar.user_id}:{CHAT}"}})
    assert state.values["plan"] == {"intent": "find", "language": "en", "people": [], "time_phrase": None,
                                    "sources": ["mail"], "keywords": ["forklift"], "target": None,
                                    "confidence": 0.9}  # fmt: skip


async def test_the_fast_path_keeps_the_message_language_and_names_other_sources(
    graph: MockGraph, omar: UserContext
) -> None:
    bot = make_bot(graph, [found(keywords=["الرافعة", "forklift"])])
    reply = await bot.say("ابحث عن ملف الرافعة الشوكية", omar)
    assert reply.language == "ar" and reply.kind == "results"
    assert replies.OTHER_SOURCES_NOTE["ar"] in reply.data["notes"]  # «ملف» names files: Phase 1 searches mail


async def test_a_bad_fast_reply_falls_back_to_the_planner(graph: MockGraph, omar: UserContext) -> None:
    bot = make_bot(graph, ["not json", "still not json", plan(keywords=["forklift"])])
    reply = await bot.say("Find the forklift emails", omar)
    assert reply.kind == "results" and len(bot.fast.calls) == 3  # the call, its repair, then the planner
    assert bot.fast.calls[2][0].content == load_skill("plan-request").body


@pytest.mark.parametrize("text", ["Find a time with Ahmed next week", "Show me my day", "find it", "Where is Ahmed?"])
async def test_other_requests_still_go_to_the_planner(graph: MockGraph, omar: UserContext, text: str) -> None:
    bot = make_bot(graph, [plan(intent="other")])
    await bot.say(text, omar)
    assert bot.fast.calls[0][0].content == load_skill("plan-request").body


# -- the clarifying question ----------------------------------------------------------------------------------------


async def test_which_ahmed_then_the_answer(graph: MockGraph, omar: UserContext) -> None:
    bot = make_bot(graph, [found(people=["Ahmed"], keywords=["proposal"])])
    question = await bot.say("find the proposal from Ahmed", omar)
    assert question.kind == "question" and question.text.startswith('Which "Ahmed" do you mean?')
    assert [o["name"] for o in question.data["options"]] == ["Ahmed Al Mansoori", "Ahmed Saleh"]

    answer = await bot.say("1", omar)
    assert answer.kind == "results" and len(bot.fast.calls) == 1  # the answer needs no model call
    assert answer.text.startswith(f"{len(answer.data['results'])} emails found · from Ahmed Al Mansoori")
    assert "Final proposal v3 for Gulf Retail" in answer.text


async def test_a_new_request_replaces_the_question(graph: MockGraph, omar: UserContext) -> None:
    bot = make_bot(graph, [found(people=["Ahmed"], keywords=["proposal"]), plan(intent="other")])
    await bot.say("find the proposal from Ahmed", omar)
    reply = await bot.say("what's the weather?", omar)
    assert reply.text == replies.NOT_YET["other"]["en"] and len(bot.fast.calls) == 2
    state = await bot.assistant.graph.aget_state({"configurable": {"thread_id": f"{omar.user_id}:{CHAT}"}})
    assert state.interrupts == ()


async def test_an_old_question_expires(graph: MockGraph, omar: UserContext) -> None:
    bot = make_bot(graph, [found(people=["Ahmed"], keywords=["proposal"]), plan(intent="other", confidence=0.2)])
    await bot.say("find the proposal from Ahmed", omar)
    bot.clock.now += timedelta(minutes=16)
    reply = await bot.say("1", omar)
    assert reply.text == f"{replies.EXPIRED_QUESTION_NOTE['en']}\n\n{replies.NOT_SURE['en']}"


async def test_questions_and_references_stay_with_their_user(
    graph: MockGraph, omar: UserContext, ahmed: UserContext
) -> None:
    bot = make_bot(graph, [found(people=["Ahmed"], keywords=["proposal"]), plan(intent="other", confidence=0.2)])
    await bot.say("find the proposal from Ahmed", omar)
    other = await bot.say("1", ahmed)  # the same chat, another person: Omar's question isn't theirs
    assert other.text == replies.NOT_SURE["en"] and len(bot.fast.calls) == 2
    mine = await bot.say("2", omar)
    assert mine.kind == "results"


async def test_references_continue_across_turns(graph: MockGraph, omar: UserContext) -> None:
    bot = make_bot(graph, [found(keywords=["forklift"]), found(keywords=["proposal"])])
    first = await bot.say("find forklift emails", omar)
    second = await bot.say("find proposals", omar)
    first_refs = {r["ref"] for r in first.data["results"]}
    second_refs = {r["ref"] for r in second.data["results"]}
    assert first_refs and second_refs and not first_refs & second_refs  # new items, new references


# -- failures and logs ----------------------------------------------------------------------------------------------


class SlowProvider(FakeProvider):
    async def generate(self, messages: list[Message], *, schema: type[BaseModel] | None, max_tokens: int,
                       temperature: float) -> LLMResult:  # fmt: skip
        await asyncio.sleep(5)
        return await super().generate(messages, schema=schema, max_tokens=max_tokens, temperature=temperature)


@pytest.mark.parametrize(
    ("text", "plans", "failure", "kind", "message"),
    [
        ("find x", [LLMError("Ollama isn't running.")], None, "text", replies.MODEL_DOWN["en"]),
        ("ابحث عن العقد", [LLMError("down")], None, "text", replies.MODEL_DOWN["ar"]),
        ("find x", ["not json", "still not json"], None, "text", replies.RETRY["en"]),
        ("find x", [plan(keywords=["x"])], GraphError(429, "TooManyRequests", "slow down"), "text", replies.BUSY["en"]),
        ("find x", [plan(keywords=["x"])], GraphError(403, "Forbidden", "no"), "text", replies.NO_ACCESS["en"]),
        ("find x", [plan(keywords=["x"])], GraphError(500, "Boom", "x"), "text", replies.ERROR["en"]),
        ("find x", [plan(keywords=["x"])], SignInRequired(), "sign_in", ""),
    ],
)
async def test_failures_become_short_replies(
    graph: MockGraph,
    omar: UserContext,
    text: str,
    plans: list[str | Exception],
    failure: GraphError | None,
    kind: str,
    message: str,
) -> None:
    if failure is not None:
        graph.inject_failure("/search/query", failure)
    bot = make_bot(graph, plans)
    reply = await bot.say(text, omar)
    assert (reply.kind, reply.text) == (kind, message)


async def test_a_slow_turn_times_out(graph: MockGraph, omar: UserContext) -> None:
    bot = make_bot(graph, [])
    bot.assistant.router.registry._routes[Task.PLAN] = (SlowProvider("slow", LOCAL, [plan()]),)
    bot.assistant.max_turn_seconds = 0.2
    reply = await bot.say("find x", omar)
    assert reply.text == replies.TIMEOUT["en"]


async def test_logs_never_hold_what_was_said(
    graph: MockGraph, omar: UserContext, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    caplog.set_level(logging.DEBUG)
    bot = make_bot(graph, [found(people=["Hamad"], keywords=["SECRETWORD"]), found(keywords=["forklift"])])
    await bot.say("find SECRETWORD from Hamad", omar)

    async def broken(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("the subject was SECRETSUBJECT")

    monkeypatch.setattr(find, "search", broken)
    reply = await bot.say("find forklift notes", omar)
    assert reply.text == replies.ERROR["en"]
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "Turn failed: RuntimeError at" in logged and "Turn: ok, reply results" in logged
    for secret in ("SECRETWORD", "SECRETSUBJECT", "Hamad", "forklift"):
        assert secret not in logged


# -- checkpoints ----------------------------------------------------------------------------------------------------


async def test_checkpoints_hold_plain_data(graph: MockGraph, omar: UserContext) -> None:
    bot = make_bot(graph, [found(people=["Ahmed"], keywords=["proposal"])])
    await bot.say("find the proposal from Ahmed", omar)
    await bot.say("brief me", omar)
    state = await bot.assistant.graph.aget_state({"configurable": {"thread_id": f"{omar.user_id}:{CHAT}"}})

    def check(value: Any, path: str) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                assert isinstance(key, str), path
                check(item, f"{path}.{key}")
        elif isinstance(value, list):
            for index, item in enumerate(value):
                check(item, f"{path}[{index}]")
        else:
            assert value is None or isinstance(value, str | int | float | bool), path

    check(state.values, "state")
    assert set(state.values) >= {"message", "language", "results", "sources", "reply"}


@dataclass
class Payload:
    command: str


def test_the_serializer_wont_rebuild_unknown_objects() -> None:
    stored = JsonPlusSerializer().dumps_typed({"x": Payload("run me")})
    assert strict_serializer().loads_typed(stored) == {"x": {"command": "run me"}}  # data, never the object
    assert JsonPlusSerializer(allowed_msgpack_modules=True).loads_typed(stored) == {"x": Payload("run me")}


# -- answering with a button (07 Phase 1 task 7) --------------------------------------------------------------------


async def test_a_button_answers_the_question_once(graph: MockGraph, omar: UserContext) -> None:
    bot = make_bot(graph, [found(people=["Ahmed"], keywords=["proposal"])])
    question = await bot.say("find the proposal from Ahmed", omar)
    assert question.data["heading"] == 'Which "Ahmed" do you mean?'
    assert question.data["labels"][0].startswith("Ahmed Al Mansoori")
    session = ToolSession(omar, graph, now=lambda: graph.now)
    answer = await bot.assistant.choose(session, CHAT, 0, "en")
    assert answer.kind == "results" and "from Ahmed Al Mansoori" in answer.text and answer.data["view"]["sections"]
    assert answer.data["answered"] == {"heading": question.data["heading"], "labels": question.data["labels"],
                                       "choice": 0}  # fmt: skip
    again = await bot.assistant.choose(session, CHAT, 1, "en")
    assert again.text == replies.STALE_CHOICE["en"] and "answered" not in again.data
    assert len(bot.fast.calls) == 1  # a click never starts a new request


@pytest.mark.parametrize("case", ["out_of_range", "expired", "other_user", "no_question"])
async def test_stale_buttons_only_say_so(graph: MockGraph, omar: UserContext, ahmed: UserContext, case: str) -> None:
    bot = make_bot(graph, [found(people=["Ahmed"], keywords=["proposal"])])
    if case != "no_question":
        await bot.say("find the proposal from Ahmed", omar)
    if case == "expired":
        bot.clock.now += timedelta(minutes=16)
    user = ahmed if case == "other_user" else omar
    session = ToolSession(user, graph, now=lambda: graph.now)
    reply = await bot.assistant.choose(session, CHAT, 5 if case == "out_of_range" else 0, "ar")
    assert reply.kind == "text" and reply.text == replies.STALE_CHOICE["ar"]
