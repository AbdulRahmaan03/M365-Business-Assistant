"""One turn of the assistant (03 §3, §12): answer a waiting question or start the graph, within the turn's time
limit, and turn failures into the short messages in 03 §12.

- **Conversations** are LangGraph threads keyed `{user_id}:{conversation_id}` (03 §3), so two people in one group
  chat never share state.
- **A waiting question** ("Which Ahmed?") is answered only by a message that picks one of its options, within
  15 minutes. Anything else is a new request.
- **Checkpoints** hold plain data only, and the serializer refuses anything else: by default LangGraph would import
  and run any Python callable named in a checkpoint when loading it.
- **Logs** say what happened, never what was said: the outcome, the reply kind and the time taken.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.types import Command

from ..config import DataClass, Settings
from ..db.store import MemoryStore, Store
from ..graph import GraphError, SignInRequired, UserContext
from ..graph.client import TokenSource
from ..jobs import Jobs
from ..llm import LLMError, LLMRouter, SchemaError, build_registry
from ..text import Language, language_of
from ..tools.session import ToolSession, sources_from_state
from . import find as find_workflow
from . import replies
from .briefing import Lines
from .find import option_lines
from .graph import AgentContext, build_graph

log = logging.getLogger(__name__)

QUESTION_TTL = timedelta(minutes=15)
DEMO_USER = "omar.haddad"  # DemoCo's pilot user (synthetic/people.py), whose mailbox the demo bot reads
POOL_SIZE = 4


@dataclass(frozen=True, slots=True)
class Reply:
    kind: str  # text, results, briefing, question, help or sign_in
    language: Language
    text: str = ""
    data: dict[str, Any] = field(default_factory=dict)


def strict_serializer() -> JsonPlusSerializer:
    """Checkpoints load plain data and LangGraph's own safe types only, never a stored callable."""
    return JsonPlusSerializer(pickle_fallback=False, allowed_json_modules=None, allowed_msgpack_modules=None)


class Assistant:
    def __init__(
        self,
        router: LLMRouter,
        data: DataClass,
        checkpointer: BaseCheckpointSaver[Any],
        *,
        max_turn_seconds: float,
        question_ttl: timedelta = QUESTION_TTL,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        store: Store | None = None,
        keep_days: int = 14,
    ) -> None:
        self.router = router
        self.data = data
        self.max_turn_seconds = max_turn_seconds
        self.question_ttl = question_ttl
        self.clock = clock
        self.store = store
        self.keep_days = keep_days
        self.lines = Lines()  # in memory only: forgotten on restart
        self.graph = build_graph(checkpointer)

    async def handle(
        self, session: ToolSession, conversation_id: str, text: str, progress: Callable[[str], None] | None = None
    ) -> Reply:
        """The reply to one message. Never raises: failures become short messages."""
        language = language_of(text)
        return await self._run(
            session, conversation_id, language, progress, lambda c, x: self._turn(c, x, text, language)
        )

    async def choose(self, session: ToolSession, conversation_id: str, choice: int, language: Language) -> Reply:
        """A click on one of a question's buttons. It answers the question if it's still open, and never starts a
        new request: a stale button gets "ask me again"."""

        async def work(config: dict[str, Any], context: AgentContext) -> Reply:
            snapshot = await self.graph.aget_state(config)
            pending = snapshot.interrupts[0].value if snapshot.interrupts else None
            options = pending.get("options") or [] if isinstance(pending, dict) else []
            if not isinstance(pending, dict) or not self._fresh(pending) or not 0 <= choice < len(options):
                return Reply("text", language, replies.STALE_CHOICE[language])
            context.session.sources.update(sources_from_state((snapshot.values or {}).get("sources")))
            result = await self.graph.ainvoke(Command(resume=choice), config, context=context)
            answered = {"heading": pending.get("heading", ""), "labels": option_lines(options), "choice": choice}
            found = _reply(result, pending.get("language", language))
            return replace(found, data={**found.data, "answered": answered})

        return await self._run(session, conversation_id, language, None, work)

    async def _run(
        self,
        session: ToolSession,
        conversation_id: str,
        language: Language,
        progress: Callable[[str], None] | None,
        work: Callable[[dict[str, Any], AgentContext], Awaitable[Reply]],
    ) -> Reply:
        started = time.monotonic()
        config: dict[str, Any] = {"configurable": {"thread_id": f"{session.user.user_id}:{conversation_id}"}}
        deadline = started + self.max_turn_seconds
        context = AgentContext(
            session,
            self.router,
            self.data,
            deadline,
            progress or _quiet,
            self.clock,
            self.store,
            self.keep_days,
            self.lines,
        )
        outcome = "ok"
        try:
            async with asyncio.timeout(self.max_turn_seconds):
                reply = await work(config, context)
        except TimeoutError:
            reply, outcome = Reply("text", language, replies.TIMEOUT[language]), "timeout"
        except SignInRequired:
            reply, outcome = Reply("sign_in", language), "sign_in"
        except SchemaError:
            reply, outcome = Reply("text", language, replies.RETRY[language]), "schema_failed"
        except LLMError:
            reply, outcome = Reply("text", language, replies.MODEL_DOWN[language]), "model_unavailable"
        except GraphError as error:
            reply, outcome = Reply("text", language, graph_message(error, language)), f"graph_{error.status}"
        except Exception as error:  # the user gets a short message, the log the error type only
            log.error("Turn failed: %s at %s", type(error).__name__, _where(error))
            reply, outcome = Reply("text", language, replies.ERROR[language]), "error"
        log.info("Turn: %s, reply %s, %s ms", outcome, reply.kind, round((time.monotonic() - started) * 1000))
        return reply

    async def _turn(self, config: dict[str, Any], context: AgentContext, text: str, language: Language) -> Reply:
        snapshot = await self.graph.aget_state(config)
        context.session.sources.update(sources_from_state((snapshot.values or {}).get("sources")))
        pending = snapshot.interrupts[0].value if snapshot.interrupts else None
        note = ""
        if isinstance(pending, dict):
            choice = find_workflow.match_answer(text, pending.get("options") or [])
            if choice is not None and self._fresh(pending):
                result = await self.graph.ainvoke(Command(resume=choice), config, context=context)
                return _reply(result, pending.get("language", language))
            if choice is not None:
                note = replies.EXPIRED_QUESTION_NOTE[language]
        new_turn = {"message": text, "language": language, "plan": None, "find": None, "pending": None, "reply": None}
        reply = _reply(await self.graph.ainvoke(new_turn, config, context=context), language)
        if note and reply.text:
            reply = replace(reply, text=f"{note}\n\n{reply.text}")
        return reply

    def _fresh(self, pending: dict[str, Any]) -> bool:
        try:
            asked = datetime.fromisoformat(str(pending.get("asked_at")))
        except ValueError:
            return False
        return asked.tzinfo is not None and self.clock() - asked <= self.question_ttl


def _reply(result: dict[str, Any], language: Language) -> Reply:
    if interrupts := result.get("__interrupt__"):
        pending = interrupts[0].value or {}
        options = pending.get("options", [])
        data = {"options": options, "labels": option_lines(options), "heading": pending.get("heading", "")}
        return Reply("question", pending.get("language", language), pending.get("question", ""), data)
    reply = result.get("reply") or {}
    language = result.get("language") or language
    if not reply.get("text") and reply.get("kind") not in {"help", "sign_in"}:
        return Reply("text", language, replies.ERROR[language])
    return Reply(reply["kind"], language, reply.get("text", ""), reply.get("data", {}))


def graph_message(error: GraphError, language: Language) -> str:
    if error.status in {429, 503, 504}:
        return replies.BUSY[language]
    if error.status == 403:
        return replies.NO_ACCESS[language]
    return replies.ERROR[language]


def _quiet(_message: str) -> None:
    return None


def _where(error: BaseException) -> str:
    """The innermost frame's file and line: enough to find a bug, with nothing from the message."""
    trace = error.__traceback__
    while trace is not None and trace.tb_next is not None:
        trace = trace.tb_next
    if trace is None:
        return "unknown"
    return f"{Path(trace.tb_frame.f_code.co_filename).name}:{trace.tb_lineno}"


# -- wiring --------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Agent:
    """The assistant and how to open a user's tools for a turn."""

    assistant: Assistant
    session_for: Callable[[UserContext | None], ToolSession]
    store: Store | None = None
    jobs: Jobs | None = None


@asynccontextmanager
async def postgres_pool(conninfo: str) -> AsyncIterator[Any]:
    """One pool for conversations and the store, as the app's role. The tables come from the migration
    (`python -m m365_assistant.db migrate`): the app's role can't create tables."""
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        conninfo,
        min_size=1,
        max_size=POOL_SIZE,
        open=False,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )
    await pool.open()
    try:
        yield pool
    finally:
        await pool.close()


@asynccontextmanager
async def postgres_checkpointer(conninfo: str) -> AsyncIterator[BaseCheckpointSaver[Any]]:
    """Conversations in PostgreSQL (02 D5), for real data."""
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    async with postgres_pool(conninfo) as pool:
        yield AsyncPostgresSaver(pool, serde=strict_serializer())


@asynccontextmanager
async def real_agent(settings: Settings, tokens: TokenSource) -> AsyncIterator[Agent]:
    """The agent on the signed-in employee's Microsoft 365 (DATA_MODE=real): their own delegated token for every
    call, conversations and the store in PostgreSQL, and the background jobs for each signed-in user."""
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    from ..db.store import PostgresStore, Purge, Retention
    from ..graph.client import GraphClient
    from ..jobs import Jobs

    if settings.data_mode is not DataClass.REAL:
        raise ValueError("The real agent is for DATA_MODE=real.")
    async with postgres_pool(settings.database_url.get_secret_value()) as pool, httpx.AsyncClient() as http:
        graph = GraphClient(tokens)
        try:
            router = LLMRouter(build_registry(settings, http))
            store = PostgresStore(pool)
            checkpointer = AsyncPostgresSaver(pool, serde=strict_serializer())
            assistant = Assistant(
                router,
                settings.data_mode,
                checkpointer,
                max_turn_seconds=settings.max_turn_seconds,
                store=store,
                keep_days=settings.cache_ttl_days,
            )

            def session_for(user: UserContext | None) -> ToolSession:
                if user is None:
                    raise SignInRequired()
                return ToolSession(user, graph)

            maint = settings.database_maint_url
            retention = Retention(settings.conversation_ttl_days, settings.audit_ttl_days)
            purge = Purge(maint.get_secret_value(), retention).run if maint is not None else None
            jobs = Jobs(
                store=store,
                session_for=session_for,
                router=router,
                data=settings.data_mode,
                prepare_at=settings.briefing_prepare_at,
                keep_days=settings.cache_ttl_days,
                purge=purge,
            )
            yield Agent(assistant, session_for, store, jobs)
        finally:
            await graph.aclose()


@asynccontextmanager
async def demo_agent(settings: Settings) -> AsyncIterator[Agent]:
    """The agent on DemoCo (DATA_MODE=synthetic): every chat is the pilot user, in the mock Graph, at DemoCo's
    time. Conversations, the prepared briefing, triage labels and feedback are kept in memory and forgotten on
    restart, so the demo needs no database and never mixes its rows with real ones."""
    from ..graph.mock import MockGraph  # the mock, and DemoCo with it, load only for the demo

    if settings.data_mode is DataClass.REAL:
        raise ValueError("The demo agent runs on synthetic data only.")
    graph = MockGraph.load()
    user = graph.user_context(DEMO_USER)
    async with httpx.AsyncClient() as http:
        router = LLMRouter(build_registry(settings, http))
        checkpointer = InMemorySaver(serde=strict_serializer())
        store = MemoryStore([user], clock=lambda: graph.now)
        assistant = Assistant(
            router,
            settings.data_mode,
            checkpointer,
            max_turn_seconds=settings.max_turn_seconds,
            store=store,
            keep_days=settings.cache_ttl_days,
        )

        def session_for(_user: UserContext | None) -> ToolSession:
            return ToolSession(user, graph, now=lambda: graph.now)

        jobs = Jobs(
            store=store,
            session_for=session_for,
            router=router,
            data=settings.data_mode,
            prepare_at=settings.briefing_prepare_at,
            keep_days=settings.cache_ttl_days,
            purge=store.purge,
            clock=lambda: graph.now,
        )
        yield Agent(assistant, session_for, store, jobs)
