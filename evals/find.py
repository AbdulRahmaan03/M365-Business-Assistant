"""Find fast path eval (03 §3, §10): which requests code sends to the fast path, and is the shorter call as good as
the full planner on them, and faster?

Routing is code, so it's checked on every case of the planner's dataset: a find request should take the fast path,
and nothing else may. The retrieval questions are listed too, for a person to read. Then the fast path's call and
the full planner run on each request the fast path takes, one after the other, so both are timed on the same
messages, model and machine. Each switches the prompt, as a find in the assistant usually does.

The plans' fields are scored as in the planner eval. Then both plans run through find itself on DemoCo, as the
pilot persona, because words that score the same can still find different emails ("offer" or "proposal" for «عرض»).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from typing import Any

from m365_assistant.agent import find as find_workflow
from m365_assistant.agent.find import is_find_request
from m365_assistant.agent.schemas import RequestPlan
from m365_assistant.graph.mock import MockGraph
from m365_assistant.llm import LLMRouter
from m365_assistant.tools.session import ToolSession

from . import planner
from .datasets import PlannerCase, RetrievalCase
from .planner import PlannerOutcome

COMPARED = ("people_f1", "time_accuracy", "sources_recall", "keyword_recall", "language_accuracy")
FAST_P90_MS = 8000  # leaves about 2 s of the 10 s find target (07 §3) for the search and the reply
PERSONA = "omar.haddad"  # DemoCo's pilot user, as in the agent's tests


def routing(cases: Sequence[PlannerCase], questions: Sequence[RetrievalCase] = ()) -> dict[str, Any]:
    by_intent: Counter[str] = Counter()
    taken: Counter[str] = Counter()
    for case in cases:
        by_intent[case.intent] += 1
        taken[case.intent] += int(is_find_request(case.text))
    finds = by_intent["find"]
    fast = sum(taken.values())
    return {
        "cases": len(cases),
        "fast": fast,
        "find_cases": finds,
        "find_recall": taken["find"] / finds if finds else None,  # find requests that take the fast path
        "precision": taken["find"] / fast if fast else None,  # fast-path requests that are finds
        "by_intent": sorted((intent, n, taken[intent]) for intent, n in by_intent.items()),
        "missed": [case.id for case in cases if case.intent == "find" and not is_find_request(case.text)],
        "wrong": [case.id for case in cases if case.intent != "find" and is_find_request(case.text)],
        "questions": len(questions),
        "questions_fast": [question.id for question in questions if is_find_request(question.question)],
    }


async def run(
    router: LLMRouter,
    cases: Sequence[PlannerCase],
    *,
    progress: Callable[[str, PlannerOutcome], None] | None = None,
) -> tuple[list[PlannerOutcome], list[PlannerOutcome]]:
    """The fast path's outcome and the full planner's for each case code sends to the fast path."""
    fast: list[PlannerOutcome] = []
    full: list[PlannerOutcome] = []
    for case in (case for case in cases if is_find_request(case.text)):
        for name, outcomes, quick in (("fast", fast, True), ("planner", full, False)):
            (outcome,) = await planner.run(router, [case], fast=quick)
            outcomes.append(outcome)
            if progress:
                progress(name, outcome)
    return fast, full


async def found(graph: MockGraph, outcome: PlannerOutcome) -> list[str]:
    """The emails find shows for this outcome's plan on DemoCo, best first, by their links. A "Which Ahmed?" question
    is answered with the first person offered."""
    if outcome.plan is None:
        return []
    plan: RequestPlan = outcome.plan
    session = ToolSession(graph.user_context(PERSONA), graph, now=lambda: graph.now)
    search, options = await find_workflow.prepare(session, plan, plan.language, outcome.case.text)
    if options:
        search["sender"] = {"name": options[0]["name"], "email": options[0]["email"]}
    if find_workflow.is_empty(search):
        return []
    results, _ = await find_workflow.search(session, search)
    return [result["link"] for result in results]


async def searches(
    graph: MockGraph, fast: Sequence[PlannerOutcome], full: Sequence[PlannerOutcome]
) -> list[tuple[list[str], list[str]]]:
    """Each case's emails with the fast path's plan and with the planner's."""
    return [(await found(graph, a), await found(graph, b)) for a, b in zip(fast, full, strict=True)]


def score(
    route: dict[str, Any],
    fast: Sequence[PlannerOutcome],
    full: Sequence[PlannerOutcome],
    results: Sequence[tuple[list[str], list[str]]] = (),
) -> dict[str, Any]:
    quick, slow = planner.score(fast), planner.score(full)
    lost = [o.case.id for o, (mine, theirs) in zip(fast, results, strict=True) if theirs and not mine]
    summary: dict[str, Any] = {
        "routing": route,
        "fast": quick,
        "planner": slow,
        "search": {
            "cases": len(results),
            "same_first": sum(mine[:1] == theirs[:1] for mine, theirs in results),
            "lost": lost,  # the planner's plan found emails and the fast path's found none
        },
    }
    summary["gates"] = {
        "no_wrong_turns": route["precision"] == 1.0,
        **{f"{name}_not_worse": _not_worse(quick[name], slow[name]) for name in COMPARED},
        "search_not_worse": not lost,
        "fast_p90": quick["p90_ms"] is not None and quick["p90_ms"] <= FAST_P90_MS,
    }
    return summary


def _not_worse(fast: float | None, full: float | None) -> bool:
    return full is None or (fast is not None and fast >= full - 1e-9)


def rows(
    fast: Sequence[PlannerOutcome],
    full: Sequence[PlannerOutcome],
    results: Sequence[tuple[list[str], list[str]]] = (),
) -> list[dict[str, Any]]:
    """Per-case results for the JSON report: both plans for each request, and how many DemoCo emails each found.
    Synthetic requests only."""
    counts = list(results) or [([], [])] * len(fast)
    return [
        {
            "id": a.case.id,
            "language": a.case.language,
            "fast": one | {"found": len(mine)},
            "planner": other | {"found": len(theirs)},
            "same_first": mine[:1] == theirs[:1],
        }
        for a, one, other, (mine, theirs) in zip(fast, planner.rows(fast), planner.rows(full), counts, strict=True)
    ]
