"""The Phase 0 bot handlers, with a fake Teams context (no SDK server)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from microsoft_teams.api import AdaptiveCardActionCardResponse, AdaptiveCardActionErrorResponse, MessageActivityInput
from microsoft_teams.cards import AdaptiveCard

from m365_assistant.agent.assistant import Agent, Reply
from m365_assistant.cards import builders
from m365_assistant.identity import SignIn, TokenStore
from m365_assistant.teams import handlers
from tests.fakes import FakeAuth, FakeIdentityStore
from tests.unit.test_identity import TENANT, Clock, real_settings


class FakeStream:
    def __init__(self) -> None:
        self.events: list[tuple[str, str]] = []

    def update(self, text: str) -> None:
        self.events.append(("update", text))

    def emit(self, piece: str) -> None:
        self.events.append(("emit", piece))


class FakeContext:
    def __init__(self, text: str | None = None, verb: str | None = None, data: dict[str, Any] | None = None) -> None:
        action = SimpleNamespace(verb=verb, data=data)
        self.activity = SimpleNamespace(text=text, value=SimpleNamespace(action=action))
        self.sent: list[Any] = []
        self.stream = FakeStream()

    async def send(self, message: Any) -> None:
        self.sent.append(message)


def dump(card: AdaptiveCard) -> dict[str, Any]:
    return card.model_dump(by_alias=True, exclude_none=True)


async def say(text: str | None) -> FakeContext:
    ctx = FakeContext(text=text)
    await handlers.on_message(ctx)  # type: ignore[arg-type]
    return ctx


async def click(verb: str | None, data: dict[str, Any] | None) -> Any:
    return await handlers.on_card_action(FakeContext(verb=verb, data=data))  # type: ignore[arg-type]


@pytest.mark.parametrize(("text", "language"), [("help", "en"), ("  HELP ", "en"), ("مساعدة", "ar"), ("?", "en")])
async def test_help(text: str, language: str) -> None:
    (sent,) = (await say(text)).sent
    assert dump(sent) == builders.help_card(language)


async def test_test_card_command() -> None:
    (sent,) = (await say("Test   Card")).sent
    assert dump(sent) == builders.test_card()


async def test_echo_is_plain_text() -> None:
    (sent,) = (await say("hi [x](https://evil.example)")).sent
    assert isinstance(sent, MessageActivityInput)
    assert sent.text_format == "plain"
    assert sent.text.startswith("You said: hi [x](https://evil.example)\n\n")


async def test_echo_in_arabic_trimmed_and_empty() -> None:
    (arabic,) = (await say("مرحبا")).sent
    assert arabic.text.startswith("قلت: مرحبا")
    (long,) = (await say("a" * 5000)).sent
    assert ("a" * handlers.MAX_ECHO_CHARS + "\n") in long.text and "a" * (handlers.MAX_ECHO_CHARS + 1) not in long.text
    (empty,) = (await say(None)).sent
    assert "(no text)" in empty.text


@pytest.mark.parametrize(
    ("command", "language"), [("test streaming", "en"), ("test stream", "en"), ("اختبار البث", "ar")]
)
async def test_streaming(monkeypatch: pytest.MonkeyPatch, command: str, language: str) -> None:
    monkeypatch.setattr(handlers, "STREAM_DELAY_S", 0)
    ctx = await say(command)
    status, pieces = handlers.STREAM[language]
    assert ctx.stream.events == [("update", status), *(("emit", piece) for piece in pieces)]
    assert ctx.sent == []


async def test_language_button_swaps_the_help_card() -> None:
    response = await click("help", {"language": "ar"})
    assert isinstance(response, AdaptiveCardActionCardResponse)
    assert dump(response.value) == builders.help_card("ar")


async def test_test_card_updates_then_finishes() -> None:
    updated = await click("testCard.update", {"updates": 0, "typed": "hello"})
    assert dump(updated.value) == builders.test_card("hello", 1)
    done = await click("testCard.finish", {"updates": 1, "typed": "hello"})
    assert dump(done.value) == builders.test_card_done(1)


@pytest.mark.parametrize(
    ("verb", "data"),
    [
        ("help", {"language": "fr"}),
        ("help", None),
        ("testCard.update", {"updates": "1"}),
        ("testCard.update", {"updates": True}),
        ("testCard.update", {"updates": -1}),
        ("testCard.update", {"updates": handlers.MAX_UPDATES}),
        ("testCard.update", {"updates": 0, "typed": 5}),
        ("sendEmail", {"to": "x@evil.example"}),
        (None, {}),
    ],
)
async def test_bad_clicks_are_refused(verb: str | None, data: dict[str, Any] | None) -> None:
    response = await click(verb, data)
    assert isinstance(response, AdaptiveCardActionErrorResponse)
    assert response.status_code == 400


# -- sign-in (Phase 1, DATA_MODE=real) --------------------------------------------------------------------------


class SignedInContext(FakeContext):
    """A context from a Teams user, as the Playground sends it."""

    def __init__(self, user_id: str | None = "playground-user-1", aad: str | None = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.activity.from_ = SimpleNamespace(id=user_id, aad_object_id=aad)


@pytest.fixture
def real(tmp_path: Path) -> SimpleNamespace:
    clock = Clock()
    store, auth, tokens = FakeIdentityStore(clock), FakeAuth(TENANT), TokenStore(tmp_path)
    sign_in = SignIn(real_settings(), store, auth, tokens, now=clock)
    return SimpleNamespace(handlers=handlers.Handlers(sign_in), sign_in=sign_in, store=store)


async def sign_in_playground_user(real: SimpleNamespace) -> None:
    code = parse_qs(urlsplit(await real.sign_in.link_url("playground-user-1")).query)["link"][0]
    auth_uri, key = await real.sign_in.begin(code)
    state = parse_qs(urlsplit(auth_uri).query)["state"][0]
    await real.sign_in.complete({"code": "c", "state": state}, key)


def sign_in_link(card: AdaptiveCard) -> str:
    (open_url,) = [a for a in dump(card)["actions"] if a["type"] == "Action.OpenUrl"]
    return open_url["url"]


async def test_strangers_get_the_sign_in_card(real: SimpleNamespace) -> None:
    ctx = SignedInContext(text="brief me")
    await real.handlers.on_message(ctx)
    (sent,) = ctx.sent
    assert builders.is_sign_in_url(sign_in_link(sent))
    assert dump(sent)["body"][0]["text"] == "Sign in to Microsoft 365"
    (code,) = real.store.codes.values()
    assert code["teams_id"] == "playground-user-1"


async def test_the_sign_in_card_in_arabic(real: SimpleNamespace) -> None:
    ctx = SignedInContext(text="تسجيل الدخول")
    await real.handlers.on_message(ctx)
    (sent,) = ctx.sent
    assert dump(sent)["rtl"] is True


async def test_help_works_before_sign_in(real: SimpleNamespace) -> None:
    ctx = SignedInContext(text="help")
    await real.handlers.on_message(ctx)
    (sent,) = ctx.sent
    assert dump(sent) == builders.help_card("en")


async def test_signed_in_users_are_answered(real: SimpleNamespace) -> None:
    await sign_in_playground_user(real)
    ctx = SignedInContext(text="hello")
    await real.handlers.on_message(ctx)
    (sent,) = ctx.sent
    assert sent.text.startswith("You said: hello")

    ctx = SignedInContext(text="sign in")
    await real.handlers.on_message(ctx)
    (card,) = ctx.sent
    assert dump(card) == builders.signed_in_card("en", "Pilot User")


async def test_the_check_button(real: SimpleNamespace) -> None:
    ctx = SignedInContext(verb="signIn.check", data={"language": "en"})
    not_yet = await real.handlers.on_card_action(ctx)
    assert builders.SIGN_IN_RETRY["en"] in json.dumps(dump(not_yet.value))
    await sign_in_playground_user(real)
    done = await real.handlers.on_card_action(SignedInContext(verb="signIn.check", data={"language": "en"}))
    assert dump(done.value) == builders.signed_in_card("en", "Pilot User")


async def test_sign_out(real: SimpleNamespace) -> None:
    await sign_in_playground_user(real)
    ctx = SignedInContext(text="Sign out")
    await real.handlers.on_message(ctx)
    assert ctx.sent[0].text == handlers.SIGNED_OUT["en"]
    ctx = SignedInContext(text="sign out")
    await real.handlers.on_message(ctx)
    assert ctx.sent[0].text == handlers.NOT_SIGNED_IN["en"]
    ctx = SignedInContext(text="hello")
    await real.handlers.on_message(ctx)
    assert builders.is_sign_in_url(sign_in_link(ctx.sent[0]))


async def test_a_message_without_a_user_gets_no_link(real: SimpleNamespace) -> None:
    ctx = SignedInContext(user_id=None, text="hello")
    await real.handlers.on_message(ctx)
    assert ctx.sent[0].text == handlers.NO_USER["en"]
    assert real.store.codes == {}


async def test_aad_object_id_comes_first(real: SimpleNamespace) -> None:
    ctx = SignedInContext(aad="aad-object-id", text="hello")
    await real.handlers.on_message(ctx)
    (code,) = real.store.codes.values()
    assert code["teams_id"] == "aad-object-id"


async def test_synthetic_data_has_no_sign_in() -> None:
    (sent,) = (await say("sign in")).sent
    assert sent.text == handlers.NO_SIGN_IN["en"]
    response = await click("signIn.check", {"language": "en"})
    assert isinstance(response, AdaptiveCardActionErrorResponse)


# -- the agent (07 Phase 1 task 5) ----------------------------------------------------------------------------------


class StubAssistant:
    """Answers with a set reply, optionally after a progress update, and records what it was asked."""

    def __init__(self, reply: Reply, progress: str | None = None) -> None:
        self.reply = reply
        self.progress = progress
        self.calls: list[tuple[str, str]] = []

    async def handle(self, session: Any, conversation_id: str, text: str, progress: Any) -> Reply:
        self.calls.append((conversation_id, text))
        if self.progress:
            progress(self.progress)
        return self.reply


def agent_with(reply: Reply, progress: str | None = None) -> tuple[handlers.Handlers, StubAssistant]:
    stub = StubAssistant(reply, progress)
    return handlers.Handlers(agent=Agent(stub, lambda _user: None)), stub  # type: ignore[arg-type]


async def test_progress_then_the_reply_finishes_the_stream() -> None:
    bot, stub = agent_with(Reply("results", "en", "3 emails found"), progress="Searching your mail…")
    ctx = FakeContext(text="find the proposal")
    ctx.activity.conversation = SimpleNamespace(id="conv-9")
    await bot.on_message(ctx)  # type: ignore[arg-type]
    assert stub.calls == [("conv-9", "find the proposal")] and ctx.sent == []
    (update, (kind, final)) = ctx.stream.events
    assert update == ("update", "Searching your mail…") and kind == "emit"
    assert final.text == "3 emails found" and final.text_format == "plain"


async def test_a_reply_without_progress_is_sent() -> None:
    bot, _ = agent_with(Reply("text", "ar", "لا أستطيع"))
    ctx = FakeContext(text="مرحبا")
    await bot.on_message(ctx)  # type: ignore[arg-type]
    (sent,) = ctx.sent
    assert sent.text == "لا أستطيع" and sent.text_format == "plain" and ctx.stream.events == []


async def test_help_and_sign_in_replies_are_cards() -> None:
    bot, _ = agent_with(Reply("help", "ar"), progress="…")
    ctx = FakeContext(text="what can you do")
    await bot.on_message(ctx)  # type: ignore[arg-type]
    (_, (_, final)) = ctx.stream.events
    assert final.attachments[0].content.model_dump(by_alias=True, exclude_none=True) == builders.help_card("ar")
    synthetic, _ = agent_with(Reply("sign_in", "en"))
    ctx = FakeContext(text="find x")
    await synthetic.on_message(ctx)  # type: ignore[arg-type]
    assert ctx.sent[0].text == handlers.NO_USER["en"]  # no sign-in with synthetic data


async def test_commands_and_empty_messages_skip_the_agent() -> None:
    bot, stub = agent_with(Reply("text", "en", "agent"))
    for text in ("help", "test card", ""):
        await bot.on_message(FakeContext(text=text))  # type: ignore[arg-type]
    assert stub.calls == []


# -- cards for results, the briefing and questions (07 Phase 1 task 7) -----------------------------------------------


def card_of(message: Any) -> dict[str, Any]:
    return message.attachments[0].content.model_dump(by_alias=True, exclude_none=True)


def run_texts(card: Any) -> list[str]:
    from tests.unit.test_view_cards import texts

    return texts(card)


async def test_results_and_briefing_replies_are_cards() -> None:
    from m365_assistant.agent.views import item, section, view

    shown = view(sections=[section([item("1.", "Proposal [x](https://evil.example)", link="https://evil.example")],
                                   inline=True)])  # fmt: skip
    bot, _ = agent_with(Reply("results", "en", "1 email found", {"view": shown}))
    ctx = FakeContext(text="find the proposal")
    await bot.on_message(ctx)  # type: ignore[arg-type]
    card = card_of(ctx.sent[0])
    assert "Proposal [x](https://evil.example)" in run_texts(card) and "selectAction" not in json.dumps(card)
    assert card["actions"][0]["data"]["target"].startswith("results:")

    bot, _ = agent_with(Reply("briefing", "ar", "صباح الخير", {"view": view("صباح الخير"), "date": "2027-01-21"}))
    ctx = FakeContext(text="لخص يومي")
    await bot.on_message(ctx)  # type: ignore[arg-type]
    card = card_of(ctx.sent[0])
    assert card["rtl"] is True and card["actions"][0]["data"]["target"] == "briefing:2027-01-21"


async def test_a_card_too_big_falls_back_to_plain_text(caplog: pytest.LogCaptureFixture) -> None:
    from m365_assistant.agent.views import item, section, view

    shown = view(sections=[section([item(f"{i}.", "x" * 400) for i in range(100)])])
    bot, _ = agent_with(Reply("results", "en", "100 emails found", {"view": shown}))
    ctx = FakeContext(text="find everything")
    await bot.on_message(ctx)  # type: ignore[arg-type]
    assert ctx.sent[0].text == "100 emails found" and ctx.sent[0].text_format == "plain"
    assert "Card not sent: CardError" in caplog.text


class Demo:
    """The real assistant on DemoCo, as the synthetic bot runs it."""

    def __init__(self, graph: Any, omar: Any) -> None:
        from m365_assistant.db.store import MemoryStore
        from m365_assistant.tools.session import ToolSession
        from tests.unit.test_agent import found, make_bot

        self.bot = make_bot(graph, [found(people=["Ahmed"], keywords=["proposal"])])
        self.store = MemoryStore([omar])
        self.omar = omar
        session_for = lambda _user: ToolSession(omar, graph, now=lambda: graph.now)  # noqa: E731
        self.handlers = handlers.Handlers(agent=Agent(self.bot.assistant, session_for, self.store))

    async def say(self, text: str) -> FakeContext:
        ctx = FakeContext(text=text)
        ctx.activity.conversation = SimpleNamespace(id="chat-1")
        await self.handlers.on_message(ctx)  # type: ignore[arg-type]
        return ctx

    async def click(self, verb: str, data: dict[str, Any]) -> tuple[Any, FakeContext]:
        ctx = FakeContext(verb=verb, data=data)
        ctx.activity.conversation = SimpleNamespace(id="chat-1")
        return await self.handlers.on_card_action(ctx), ctx  # type: ignore[arg-type]


async def test_a_question_card_and_its_buttons(graph: Any, omar: Any) -> None:
    demo = Demo(graph, omar)
    asked = await demo.say("find the proposal from Ahmed")
    (_, (_, final)) = asked.stream.events
    question = card_of(final)
    (buttons,) = [node for node in question["body"] if node["type"] == "ActionSet"]
    assert [a["data"] for a in buttons["actions"]] == [{"choice": 0, "language": "en"}, {"choice": 1, "language": "en"}]

    response, ctx = await demo.click("find.choose", buttons["actions"][0]["data"])
    assert isinstance(response, AdaptiveCardActionCardResponse)
    answered = dump(response.value)
    assert "ActionSet" not in json.dumps(answered) and run_texts(answered)[-1] == "You chose 1."
    (results,) = ctx.sent
    shown = run_texts(card_of(results))
    assert any("Final proposal v3 for Gulf Retail" in text for text in shown)
    assert any("from Ahmed Al Mansoori" in text for text in shown)

    response, ctx = await demo.click("find.choose", {"choice": 1, "language": "en"})  # clicked again
    assert run_texts(dump(response.value)) == [replies_stale("en")] and ctx.sent == []


def replies_stale(language: str) -> str:
    from m365_assistant.agent import replies

    return replies.STALE_CHOICE[language]


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"choice": "1", "language": "en"},
        {"choice": True, "language": "en"},
        {"choice": -1, "language": "en"},
        {"choice": 99, "language": "en"},
        {"choice": 0, "language": "fr"},
    ],
)
async def test_bad_choice_data_is_refused(graph: Any, omar: Any, data: dict[str, Any]) -> None:
    response, _ = await Demo(graph, omar).click("find.choose", data)
    assert isinstance(response, AdaptiveCardActionErrorResponse)


async def test_feedback_is_stored_without_content(graph: Any, omar: Any) -> None:
    from microsoft_teams.api import AdaptiveCardActionMessageResponse

    demo = Demo(graph, omar)
    response, _ = await demo.click("feedback", {"target": "briefing:2027-01-21", "rating": -1, "language": "ar"})
    assert isinstance(response, AdaptiveCardActionMessageResponse) and response.value == handlers.THANKS["ar"]
    assert demo.store.feedback == [(omar.user_id, "briefing", "2027-01-21", -1)]
    for bad in ({"target": "briefing:x", "rating": 2}, {"target": "briefing:x", "rating": True},
                {"target": "a b", "rating": 1}, {"target": 5, "rating": 1}, {}):  # fmt: skip
        response, _ = await demo.click("feedback", bad)
        assert isinstance(response, AdaptiveCardActionErrorResponse)
    assert len(demo.store.feedback) == 1
    no_agent = await click("feedback", {"target": "results:abc", "rating": 1})
    assert isinstance(no_agent, AdaptiveCardActionErrorResponse)


class ChoiceStub:
    """An assistant whose answer to a question's button is a set reply."""

    def __init__(self, reply: Reply) -> None:
        self.reply = reply

    async def choose(self, session: Any, conversation_id: str, choice: int, language: str) -> Reply:
        return self.reply


async def test_a_click_after_the_sign_in_stops_working_gets_the_sign_in_card(real: SimpleNamespace) -> None:
    """The question was asked while signed in, but the token was revoked before the click."""
    await sign_in_playground_user(real)
    agent = Agent(ChoiceStub(Reply("sign_in", "en")), lambda user: SimpleNamespace(user=user))  # type: ignore[arg-type]
    bot = handlers.Handlers(real.sign_in, agent)
    ctx = SignedInContext(verb="find.choose", data={"choice": 0, "language": "en"})
    ctx.activity.conversation = SimpleNamespace(id="chat-1")
    response = await bot.on_card_action(ctx)  # type: ignore[arg-type]
    assert isinstance(response, AdaptiveCardActionCardResponse) and ctx.sent == []
    assert builders.is_sign_in_url(sign_in_link(response.value))
