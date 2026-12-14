"""Phase 0 handlers (07 §2, task 10): echo, the help card, a card that updates in place, and a streaming test.

From Phase 1 the message handler hands requests to the agent; the commands here stay as developer checks.
"""

from __future__ import annotations

import asyncio
from typing import Any

from microsoft_teams.api import (
    AdaptiveCardActionCardResponse,
    AdaptiveCardActionErrorResponse,
    AdaptiveCardInvokeActivity,
    AdaptiveCardInvokeResponse,
    HttpError,
    InnerHttpError,
    MessageActivity,
    MessageActivityInput,
)
from microsoft_teams.apps import ActivityContext
from microsoft_teams.cards import AdaptiveCard

from m365_assistant.cards import builders
from m365_assistant.text import Language, language_of

MAX_ECHO_CHARS = 2000
MAX_UPDATES = 1000
STREAM_DELAY_S = 0.4  # between streamed pieces, so the Playground shows them arriving

HELP = frozenset({"help", "?", "مساعدة", "ساعدني"})
TEST_CARD = frozenset({"test card"})
TEST_STREAMING = frozenset({"test streaming", "test stream", "اختبار البث"})

ECHO = {
    "en": "You said: {text}\n\nSay help to see what I can do.",
    "ar": "قلت: {text}\n\nاكتب مساعدة لترى ما يمكنني فعله.",
}
NO_TEXT = {"en": "(no text)", "ar": "(بدون نص)"}
STREAM = {
    "en": (
        "Searching your mail, files and chats…",
        ("This reply ", "arrives ", "in pieces, ", "the way long answers will."),
    ),
    "ar": ("أبحث في بريدك وملفاتك ومحادثاتك…", ("هذا الرد ", "يصل ", "على أجزاء، ", "كما ستصل الإجابات الطويلة.")),
}


async def on_message(ctx: ActivityContext[MessageActivity]) -> None:
    text = (ctx.activity.text or "").strip()
    command = " ".join(text.casefold().split())
    language = language_of(text)
    if command in HELP:
        await ctx.send(sdk_card(builders.help_card(language)))
    elif command in TEST_CARD:
        await ctx.send(sdk_card(builders.test_card()))
    elif command in TEST_STREAMING:
        await stream_test(ctx, language)
    else:
        await ctx.send(echo(text, language))


def echo(text: str, language: Language) -> MessageActivityInput:
    """The user's words back as plain text, so markdown in them (links, images) isn't rendered."""
    shown = text[:MAX_ECHO_CHARS] or NO_TEXT[language]
    return MessageActivityInput(text=ECHO[language].format(text=shown)).with_text_format("plain")


async def stream_test(ctx: ActivityContext[MessageActivity], language: Language) -> None:
    """An informative update, then the answer in pieces. The SDK closes the stream when the handler returns."""
    status, pieces = STREAM[language]
    ctx.stream.update(status)
    for piece in pieces:
        await asyncio.sleep(STREAM_DELAY_S)
        ctx.stream.emit(piece)


async def on_card_action(ctx: ActivityContext[AdaptiveCardInvokeActivity]) -> AdaptiveCardInvokeResponse:
    """An `Action.Execute` click: the reply replaces the card in place (06 §4)."""
    action = ctx.activity.value.action
    data: dict[str, Any] = action.data or {}
    if action.verb == "help":
        language = data.get("language")
        if language not in ("en", "ar"):
            return bad_request("Unknown language.")
        return card_response(builders.help_card(language))
    if action.verb in {"testCard.update", "testCard.finish"}:
        updates, typed = data.get("updates"), data.get("typed", "")
        if type(updates) is not int or not 0 <= updates < MAX_UPDATES or not isinstance(typed, str):
            return bad_request("This card's data isn't valid.")
        if action.verb == "testCard.finish":
            return card_response(builders.test_card_done(updates))
        return card_response(builders.test_card(typed, updates + 1))
    return bad_request("This button isn't supported.")


def sdk_card(card: builders.Card) -> AdaptiveCard:
    return AdaptiveCard.model_validate(card)


def card_response(card: builders.Card) -> AdaptiveCardActionCardResponse:
    return AdaptiveCardActionCardResponse(value=sdk_card(card))


def bad_request(message: str) -> AdaptiveCardActionErrorResponse:
    error = HttpError(code="BadRequest", message=message, inner_http_error=InnerHttpError(status_code=400, body=None))
    return AdaptiveCardActionErrorResponse(status_code=400, value=error)
