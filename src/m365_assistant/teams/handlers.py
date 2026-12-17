"""The bot's handlers: commands (help, sign in and out, and the Phase 0 checks), then the agent (Phase 1).

- **Commands** are handled here without a model call (03 §3): help, sign in, sign out, test card, test streaming.
- **Anything else goes to the agent** (agent/assistant.py), with progress shown within 2 seconds (06 §4). Results,
  the briefing and questions come back as cards (06 §5), where content from Microsoft 365 is plain text only. Other
  replies are plain text.
- **Card clicks:** a question's number buttons (`find.choose`) and 👍/👎 (`feedback`), besides the Phase 0 ones.
- **With `DATA_MODE=real`** the bot works for signed-in users only: anyone else gets the sign-in card (04 §3), and
  so does a user whose sign-in stops working, even in the middle of a question.
- **Without an agent** (some tests) the bot repeats what it's told, as in Phase 0.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from microsoft_teams.api import (
    AdaptiveCardActionCardResponse,
    AdaptiveCardActionErrorResponse,
    AdaptiveCardActionMessageResponse,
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
from m365_assistant.tools.session import ToolSession

log = logging.getLogger(__name__)

MAX_ECHO_CHARS = 2000
MAX_UPDATES = 1000
MAX_CHOICES = 20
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
THANKS = {"en": "Thanks: your feedback helps me improve.", "ar": "شكرًا: ملاحظاتك تساعدني على التحسن."}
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
            again = await self._sign_in_again(ctx, reply.language)
            return MessageActivityInput().add_card(sdk_card(again)) if again else plain(NO_USER[reply.language])
        try:
            card = reply_card(reply)
        except builders.CardError as error:  # too big, say: the same reply as text is still safe
            log.warning("Card not sent: %s", type(error).__name__)
            card = None
        return MessageActivityInput().add_card(sdk_card(card)) if card is not None else plain(reply.text)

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
        if action.verb == "find.choose":
            return await self._choose(ctx, data)
        if action.verb == "feedback":
            return await self._feedback(ctx, data)
        return bad_request("This button isn't supported.")

    async def _choose(self, ctx: ActivityContext[Any], data: dict[str, Any]) -> AdaptiveCardInvokeResponse:
        """A question's number button: the results arrive as a new message, and the question shows what was
        chosen. A stale button (an old question, or one already answered) only says so."""
        choice, language = data.get("choice"), data.get("language")
        if type(choice) is not int or not 0 <= choice < MAX_CHOICES or language not in ("en", "ar"):
            return bad_request("This card's data isn't valid.")
        if self.agent is None:
            return bad_request("This button isn't supported.")
        session = await self._card_session(ctx)
        if session is None:
            return await self._check_sign_in(ctx, language)
        reply = await self.agent.assistant.choose(session, conversation_id(ctx), choice, language)
        if reply.kind == "sign_in":  # the sign-in stopped working while the question was open
            again = await self._sign_in_again(ctx, language)
            return card_response(again) if again else bad_request("This chat has no user to sign in.")
        answered = reply.data.get("answered")
        if not answered:
            return card_response(builders.view_card({"notes": [reply.text]}, language))
        await ctx.send(await self._reply_activity(ctx, reply))
        return card_response(builders.question_card(answered["heading"], answered["labels"], language, chosen=choice))

    async def _feedback(self, ctx: ActivityContext[Any], data: dict[str, Any]) -> AdaptiveCardInvokeResponse:
        """👍 or 👎 on a card (FR-X2): the rating and what it was for, never the content. The card stays."""
        target, rating = data.get("target"), data.get("rating")
        if not isinstance(target, str) or not builders.FEEDBACK_TARGET.fullmatch(target) or rating not in (1, -1):
            return bad_request("This card's data isn't valid.")
        if type(rating) is not int or self.agent is None or self.agent.store is None:
            return bad_request("This button isn't supported.")
        session = await self._card_session(ctx)
        if session is None:
            return bad_request("Sign in first.")
        kind, ref = target.split(":", 1)
        await self.agent.store.add_feedback(session.user.user_id, kind, ref, rating)
        language = "ar" if data.get("language") == "ar" else "en"
        return AdaptiveCardActionMessageResponse(value=THANKS[language])

    async def _card_session(self, ctx: ActivityContext[Any]) -> ToolSession | None:
        """The clicking user's session: the signed-in user with real data, the demo user with synthetic data."""
        assert self.agent is not None  # noqa: S101 (checked by the callers)
        if self.sign_in is None:
            return self.agent.session_for(None)
        user = await self._signed_in_user(ctx)
        if user is None:
            return None
        return self.agent.session_for(UserContext(user.id, user.entra_oid, user.tenant_id))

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

    async def _sign_in_again(self, ctx: ActivityContext[Any], language: Language) -> builders.Card | None:
        """A sign-in card with a new link, for a user whose sign-in no longer works. None without a user."""
        teams_id = self._teams_id(ctx) if self.sign_in is not None else None
        if self.sign_in is None or teams_id is None:
            return None
        return builders.sign_in_card(language, await self.sign_in.link_url(teams_id))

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


def reply_card(reply: Reply) -> builders.Card | None:
    """The card for an agent reply, or None when it's plain text."""
    if reply.kind in {"results", "briefing"} and reply.data.get("view"):
        ref = reply.data.get("date") if reply.kind == "briefing" else None
        target = builders.feedback_target(reply.kind, ref or None)
        return builders.view_card(reply.data["view"], reply.language, feedback=target)
    if reply.kind == "question" and reply.data.get("labels"):
        heading = reply.data.get("heading") or reply.text.split("\n", 1)[0]
        return builders.question_card(heading, reply.data["labels"], reply.language)
    return None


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
