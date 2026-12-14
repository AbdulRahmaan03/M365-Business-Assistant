"""The Phase 0 bot handlers, with a fake Teams context (no SDK server)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from microsoft_teams.api import AdaptiveCardActionCardResponse, AdaptiveCardActionErrorResponse, MessageActivityInput
from microsoft_teams.cards import AdaptiveCard

from m365_assistant.cards import builders
from m365_assistant.teams import handlers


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
