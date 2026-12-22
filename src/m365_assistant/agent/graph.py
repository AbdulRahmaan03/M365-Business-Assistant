"""The agent graph (03 §3): a pre-router, the planner, then a workflow. Phase 1 has the briefing and mail "find".

    START → understand ─┬→ briefing ──────────────────────────────→ END
                        ├→ find_prepare ─┬→ find_search ──────────→ END
                        │                └→ ask_person → find_search
                        └→ (help, not yet, unclear: a reply) ─────→ END

- **State is plain data** (strings, numbers, lists and dicts), so a checkpoint never holds Python objects, and the
  checkpointer's serializer refuses any it finds (assistant.py).
- **The turn's tools come through the runtime context,** never the state: the user, the Graph client and the
  model router are never checkpointed.
- **`ask_person` is pure.** On resume LangGraph runs an interrupted node again from its start, so the node only
  asks and reads the answer. The answer is the number of the option the user picked, which the assistant matched
  in code, never the user's text.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt

from ..config import DataClass
from ..db.store import Store
from ..llm import LLMRouter, SchemaError
from ..text import Language
from ..tools.session import ToolSession, one_line
from . import briefing as briefing_workflow
from . import find as find_workflow
from . import replies
from .planner import plan_find, plan_request, unclear
from .schemas import RequestPlan
from .time_phrases import days_asked, parse_time_phrase
from .views import view_text

# Said without a model call (06 §8): normalised to lower case, single spaces and no end punctuation.
BRIEFING_PHRASES = frozenset(
    {
        "brief me", "briefing", "my briefing", "daily briefing", "good morning", "morning", "my day",
        "what's on my plate", "whats on my plate", "what is on my plate", "what's my day like", "what's on today",
        "صباح الخير", "صباح النور", "ملخص يومي", "ملخص اليوم", "لخص يومي", "يومي", "ماذا لدي اليوم",
    }
)  # fmt: skip
NOT_YET_GROUPS = {
    "meeting_prep": "meeting_prep",
    "draft_email": "write",
    "meeting_create": "write",
    "meeting_update": "write",
    "meeting_cancel": "write",
    "invite_response": "write",
    "chat_message": "write",
    "task": "write",
    "followups": "followups",
    "memory": "memory",
}
FIND_INTENTS = frozenset({"find", "ask", "summarise"})


class AgentState(TypedDict, total=False):
    message: str  # this turn's message
    language: Language
    plan: dict[str, Any] | None  # RequestPlan as data
    find: dict[str, Any] | None  # the search being prepared (find.prepare)
    pending: dict[str, Any] | None  # the question waiting for an answer
    reply: dict[str, Any] | None  # {"kind", "text", "data"}
    results: list[dict[str, Any]]  # the last result list, so a later turn can say "the second one"
    sources: dict[str, dict[str, str]]  # references (E1, M1) and what they point at


@dataclass(frozen=True, slots=True)
class AgentContext:
    """What one turn's nodes work with. Not checkpointed."""

    session: ToolSession
    router: LLMRouter
    data: DataClass
    deadline: float  # time.monotonic() by which the turn must end
    progress: Callable[[str], None]
    clock: Callable[[], datetime]  # real time, for expiring questions: DemoCo's clock stands still
    store: Store | None = None  # today's briefing, prepared by the 07:00 job
    keep_days: int = 14
    lines: briefing_workflow.Lines | None = None  # the model's briefing lines, reused while the bot runs


def is_briefing_request(text: str) -> bool:
    return " ".join(text.casefold().split()).rstrip(" .!?؟،") in BRIEFING_PHRASES


def another_day(phrase: str | None, message: str, today: date) -> bool:
    """A briefing asked for a day that isn't today ("yesterday's meetings", «بكرة»). Only today's exists until meeting
    prep (Phase 2), and showing it without a word answered another question (22 December 2026). The planner often
    leaves the day out of its time phrase ("What's on tomorrow?"), so the message's own words count too."""
    planned = parse_time_phrase(phrase, today, prefer="future")
    asked = ([planned] if planned is not None else []) + days_asked(message, today)
    return any(not dates.start <= today <= dates.end for dates in asked)


def reply(kind: str, text: str, **data: Any) -> dict[str, Any]:
    return {"kind": kind, "text": text, "data": data}


# -- nodes -----------------------------------------------------------------------------------------------------------


async def understand(
    state: AgentState, runtime: Runtime[AgentContext]
) -> Command[Literal["briefing", "find_prepare", "__end__"]]:
    """The pre-router, then the planner: one structured call on the fast model (03 §3). A clear find request
    takes the fast path instead: a shorter call that only picks out what to search for."""
    context, language = runtime.context, state["language"]
    if is_briefing_request(state["message"]):
        return Command(goto="briefing")
    context.progress(replies.WORKING[language])
    if find_workflow.is_find_request(state["message"]):
        try:
            found = await plan_find(context.router, context.data, state["message"])
        except SchemaError:
            pass  # the full planner tries next
        else:
            fast = find_workflow.as_plan(found, state["message"], language)
            return Command(goto="find_prepare", update={"plan": fast.model_dump(), "language": language})
    plan = await plan_request(context.router, context.data, state["message"])
    language = plan.language
    update: dict[str, Any] = {"plan": plan.model_dump(), "language": language}
    if unclear(plan):
        return Command(goto=END, update={**update, "reply": reply("text", replies.NOT_SURE[language])})
    if plan.intent == "briefing":
        if another_day(plan.time_phrase, state["message"], (await context.session.style()).today()):
            return Command(goto=END, update={**update, "reply": reply("text", replies.OTHER_DAYS[language])})
        return Command(goto="briefing", update=update)
    if plan.intent in FIND_INTENTS:
        return Command(goto="find_prepare", update=update)
    if plan.intent == "help":
        return Command(goto=END, update={**update, "reply": reply("help", "")})
    group = NOT_YET_GROUPS.get(plan.intent, "other")
    return Command(goto=END, update={**update, "reply": reply("text", replies.NOT_YET[group][language])})


async def find_prepare(
    state: AgentState, runtime: Runtime[AgentContext]
) -> Command[Literal["ask_person", "find_search", "__end__"]]:
    language = state["language"]
    plan = RequestPlan.model_validate(state["plan"])
    search, options = await find_workflow.prepare(runtime.context.session, plan, language, state.get("message", ""))
    if options:
        name = plan.people[0]
        pending = {
            "kind": "person",
            "question": find_workflow.question(name, options, language),
            "heading": replies.WHICH_PERSON_HEADING[language].format(name=one_line(name, 60)),
            "options": options,
            "asked_at": runtime.context.clock().isoformat(),
            "language": language,
        }
        return Command(goto="ask_person", update={"find": search, "pending": pending})
    if find_workflow.is_empty(search):
        return Command(goto=END, update={"reply": reply("text", replies.NEED_WORDS[language])})
    return Command(goto="find_search", update={"find": search})


def ask_person(state: AgentState) -> Command[Literal["find_search", "__end__"]]:
    """Ask which person was meant, and wait. Pure: see the module docstring."""
    pending = state.get("pending") or {}
    options = pending.get("options") or []
    choice = interrupt(pending)
    if not isinstance(choice, int) or isinstance(choice, bool) or not 0 <= choice < len(options):
        return Command(goto=END, update={"pending": None, "reply": reply("text", replies.NOT_SURE[state["language"]])})
    person = options[choice]
    search = {**(state.get("find") or {}), "sender": {"name": person["name"], "email": person["email"]}}
    return Command(goto="find_search", update={"find": search, "pending": None})


async def find_search(state: AgentState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
    context, language = runtime.context, state["language"]
    search = state.get("find") or {}
    context.progress(replies.SEARCHING_MAIL[language])
    results, some_words = await find_workflow.search(context.session, search)
    if some_words:
        search = {**search, "notes": [*search.get("notes", []), replies.SOME_WORDS_NOTE[language]]}
    style = (await context.session.style()).in_language(language)
    shown = find_workflow.results_view(results, search, language, style)
    return {
        "results": results,
        "sources": context.session.export_sources(),
        "reply": reply("results", view_text(shown), results=results, notes=search.get("notes", []), view=shown),
    }


async def briefing(state: AgentState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
    context, language = runtime.context, state["language"]
    context.progress(replies.PREPARING_BRIEFING[language])
    prepared = await briefing_workflow.todays(
        context.session,
        context.router,
        context.data,
        language,
        deadline=context.deadline,
        store=context.store,
        keep_days=context.keep_days,
        lines=context.lines,
    )
    data = {
        "meetings": prepared.meetings,
        "emails": prepared.emails,
        "summarised": prepared.summarised,
        "view": prepared.view,
        "date": prepared.for_date,
    }
    return {
        "results": prepared.emails,
        "sources": context.session.export_sources(),
        "reply": reply("briefing", prepared.text, **data),
    }


def build_graph(checkpointer: BaseCheckpointSaver[Any]) -> CompiledStateGraph[Any, Any, Any, Any]:
    graph = StateGraph(AgentState, context_schema=AgentContext)
    graph.add_node("understand", understand)
    graph.add_node("find_prepare", find_prepare)
    graph.add_node("ask_person", ask_person)
    graph.add_node("find_search", find_search)
    graph.add_node("briefing", briefing)
    graph.add_edge(START, "understand")
    graph.add_edge("find_search", END)
    graph.add_edge("briefing", END)
    return graph.compile(checkpointer=checkpointer, name="assistant")
