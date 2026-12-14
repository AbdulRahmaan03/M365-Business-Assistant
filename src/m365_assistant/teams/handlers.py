"""The bot's handlers: commands (help, sign in and out, and the Phase 0 checks), then the agent (Phase 1).

- **Commands** are handled here without a model call (03 §3): help, sign in, sign out, test card, test streaming.
- **Anything else goes to the agent** (agent/assistant.py), with progress shown within 2 seconds (06 §4). Replies
  are plain text, so content from Microsoft 365 can't add links or formatting; the cards come with task 7.
- **With `DATA_MODE=real`** the bot works for signed-in users only: anyone else gets the sign-in card (04 §3). The
  agent isn't wired to real data until the IT security review (07 Phase 1), so signed-in users still get the echo.
- **Without an agent** (tests, and real data for now) the bot repeats what it's told, as in Phase 0.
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

from m365_assistant.agent.assistant import Agent, Reply
from m365_assistant.cards import builders
from m365_assistant.graph import UserContext
from m365_assistant.identity import LinkedUser, SignIn
from m365_assistant.text import Language, language_of

MAX_ECHO_CHARS = 2000
MAX_UPDATES = 1000
STREAM_DELAY_S = 0.4  # between streamed pieces, so the Playground shows them arriving

HELP = frozenset({"help", "?", "مساعدة", "ساعدني"})
TEST_CARD = frozenset({"test card"})
TEST_STREAMING = frozenset({"test streaming", "test stream", "اختبار البث"})
SIGN_IN = frozenset({"sign in", "signin", "log in", "login", "تسجيل الدخول"})
SIGN_OUT = frozenset({"sign out", "signout", "log out", "logout", "تسجيل الخروج"})

ECHO = {
    "en": "You said: {text}\n\nSay help to see what I can do.",
    "ar": "قلت: {text}\n\nاكتب مساعدة لترى ما يمكنني فعله.",
}
NO_TEXT = {"en": "(no text)", "ar": "(بدون نص)"}
SIGNED_OUT = {
    "en": "You're signed out. Your Microsoft 365 sign-in was removed from this PC.",
    "ar": "تم تسجيل خروجك. أُزيل تسجيل دخولك إلى Microsoft 365 من هذا الجهاز.",
}
NOT_SIGNED_IN = {"en": "You weren't signed in.", "ar": "لم تكن مسجّل الدخول."}
NO_SIGN_IN = {
    "en": "Sign-in is used only with your real Microsoft 365 data (DATA_MODE=real). This bot runs on the demo company.",
    "ar": "يُستخدم تسجيل الدخول مع بياناتك الحقيقية في Microsoft 365 فقط (DATA_MODE=real). يعمل هذا البوت على الشركة "
    "التجريبية.",
}
NO_USER = {
    "en": "I can't tell who you are from this chat, so I can't sign you in.",
    "ar": "لا أستطيع معرفة هويتك من هذه المحادثة، لذلك لا أستطيع تسجيل دخولك.",
}
STREAM = {
    "en": (
        "Searching your mail, files and chats…",
        ("This reply ", "arrives ", "in pieces, ", "the way long answers will."),
    ),
    "ar": ("أبحث في بريدك وملفاتك ومحادثاتك…", ("هذا الرد ", "يصل ", "على أجزاء، ", "كما ستصل الإجابات الطويلة.")),
}


class Handlers:
    """The bot's message and card-action handlers. `sign_in` is None with synthetic data; `agent` is None when
    the bot should only repeat what it's told."""

    def __init__(self, sign_in: SignIn | None = None, agent: Agent | None = None) -> None:
        self.sign_in = sign_in
        self.agent = agent

    async def on_message(self, ctx: ActivityContext[MessageActivity]) -> None:
        text = (ctx.activity.text or "").strip()
        command = " ".join(text.casefold().split())
        language = language_of(text)
        if command in SIGN_IN | SIGN_OUT:
            await self._sign_in_command(ctx, command in SIGN_OUT, language)
        elif command in HELP:
            await ctx.send(sdk_card(builders.help_card(language)))
        elif command in TEST_CARD:
            await ctx.send(sdk_card(builders.test_card()))
        elif command in TEST_STREAMING:
            await stream_test(ctx, language)
        else:
            user = await self._signed_in_user(ctx) if self.sign_in is not None else None
            if self.sign_in is not None and user is None:
                await self._send_sign_in_card(ctx, language)
            elif self.agent is not None and text:
                await self._agent_turn(ctx, self.agent, text, user)
            else:
                await ctx.send(echo(text, language))

    # -- the agent ---------------------------------------------------------------------------------------------

    async def _agent_turn(
        self, ctx: ActivityContext[MessageActivity], agent: Agent, text: str, user: LinkedUser | None
    ) -> None:
        """One request to the agent. Progress shows as an informative update, so the reply must finish that
        stream: a stream closes only with text or a card in it."""
        streamed = False

        def progress(message: str) -> None:
            nonlocal streamed
            streamed = True
            ctx.stream.update(message)

        context = UserContext(user.id, user.entra_oid, user.tenant_id) if user else None
        session = agent.session_for(context)
        reply = await agent.assistant.handle(session, conversation_id(ctx), text, progress)
        outgoing = await self._reply_activity(ctx, reply)
        if streamed:
            ctx.stream.emit(outgoing)
        else:
            await ctx.send(outgoing)

    async def _reply_activity(self, ctx: ActivityContext[Any], reply: Reply) -> MessageActivityInput:
        if reply.kind == "help":
            return MessageActivityInput().add_card(sdk_card(builders.help_card(reply.language)))
        if reply.kind == "sign_in":
            teams_id = self._teams_id(ctx) if self.sign_in is not None else None
            if self.sign_in is None or teams_id is None:
                return plain(NO_USER[reply.language])
            url = await self.sign_in.link_url(teams_id)
            return MessageActivityInput().add_card(sdk_card(builders.sign_in_card(reply.language, url)))
        return plain(reply.text)

    async def on_card_action(self, ctx: ActivityContext[AdaptiveCardInvokeActivity]) -> AdaptiveCardInvokeResponse:
        """An `Action.Execute` click: the reply replaces the card in place (06 §4)."""
        action = ctx.activity.value.action
        data: dict[str, Any] = action.data or {}
        if action.verb in {"help", "signIn.check"}:
            language = data.get("language")
            if language not in ("en", "ar"):
                return bad_request("Unknown language.")
            if action.verb == "help":
                return card_response(builders.help_card(language))
            return await self._check_sign_in(ctx, language)
        if action.verb in {"testCard.update", "testCard.finish"}:
            updates, typed = data.get("updates"), data.get("typed", "")
            if type(updates) is not int or not 0 <= updates < MAX_UPDATES or not isinstance(typed, str):
                return bad_request("This card's data isn't valid.")
            if action.verb == "testCard.finish":
                return card_response(builders.test_card_done(updates))
            return card_response(builders.test_card(typed, updates + 1))
        return bad_request("This button isn't supported.")

    # -- sign-in -----------------------------------------------------------------------------------------------

    async def _sign_in_command(self, ctx: ActivityContext[Any], sign_out: bool, language: Language) -> None:
        if self.sign_in is None:
            await ctx.send(plain(NO_SIGN_IN[language]))
            return
        teams_id = self._teams_id(ctx)
        if teams_id is None:
            await ctx.send(plain(NO_USER[language]))
        elif sign_out:
            removed = await self.sign_in.sign_out(teams_id)
            await ctx.send(plain((SIGNED_OUT if removed else NOT_SIGNED_IN)[language]))
        elif (user := await self.sign_in.status(teams_id)) is not None:
            await ctx.send(sdk_card(builders.signed_in_card(language, user.display_name)))
        else:
            await self._send_sign_in_card(ctx, language)

    async def _send_sign_in_card(self, ctx: ActivityContext[Any], language: Language) -> None:
        teams_id = self._teams_id(ctx)
        if self.sign_in is None or teams_id is None:
            await ctx.send(plain(NO_USER[language]))
            return
        url = await self.sign_in.link_url(teams_id)
        await ctx.send(sdk_card(builders.sign_in_card(language, url)))

    async def _check_sign_in(self, ctx: ActivityContext[Any], language: Language) -> AdaptiveCardInvokeResponse:
        if self.sign_in is None:
            return bad_request("Sign-in isn't used with synthetic data.")
        teams_id = self._teams_id(ctx)
        if teams_id is None:
            return bad_request("This chat has no user to sign in.")
        user = await self.sign_in.status(teams_id)
        if user is not None:
            return card_response(builders.signed_in_card(language, user.display_name))
        url = await self.sign_in.link_url(teams_id)
        return card_response(builders.sign_in_card(language, url, retry=True))

    async def _signed_in_user(self, ctx: ActivityContext[Any]) -> LinkedUser | None:
        teams_id = self._teams_id(ctx)
        if self.sign_in is None or teams_id is None:
            return None
        return await self.sign_in.status(teams_id)

    def _teams_id(self, ctx: ActivityContext[Any]) -> str | None:
        """The sender's Entra object ID. The Agents Playground may not send one, so in local mode its user ID
        stands in (04 §3); with real Teams (strict) only `aadObjectId` counts."""
        sender = ctx.activity.from_
        teams_id = getattr(sender, "aad_object_id", None)
        if not teams_id and self.sign_in is not None and not self.sign_in.strict:
            teams_id = getattr(sender, "id", None)
        return str(teams_id) if teams_id else None


_SYNTHETIC = Handlers()
# Module-level handlers for synthetic data (no sign-in), as in Phase 0.
on_message = _SYNTHETIC.on_message
on_card_action = _SYNTHETIC.on_card_action


def conversation_id(ctx: ActivityContext[Any]) -> str:
    """The chat's ID: with the user's ID it keys the conversation's state (03 §3)."""
    conversation = getattr(ctx.activity, "conversation", None)
    return str(getattr(conversation, "id", None) or "default")


def plain(text: str) -> MessageActivityInput:
    return MessageActivityInput(text=text).with_text_format("plain")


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


def sdk_card(card: builders.Card) -> AdaptiveCard:
    return AdaptiveCard.model_validate(card)


def card_response(card: builders.Card) -> AdaptiveCardActionCardResponse:
    return AdaptiveCardActionCardResponse(value=sdk_card(card))


def bad_request(message: str) -> AdaptiveCardActionErrorResponse:
    error = HttpError(code="BadRequest", message=message, inner_http_error=InnerHttpError(status_code=400, body=None))
    return AdaptiveCardActionErrorResponse(status_code=400, value=error)
