"""Planner eval (03 §10): does the plan-request skill on the fast model understand requests?

Scores intent accuracy (the gate, on clear requests only), language, people, time phrase, sources, keywords,
whether a meeting target was found, and whether unclear requests get low confidence (so the assistant asks).
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from m365_assistant.agent.find import as_plan
from m365_assistant.agent.planner import (
    FIND_MAX_TOKENS,
    PLAN_MAX_TOKENS,
    UNCLEAR_BELOW,
    find_messages,
    planner_messages,
)
from m365_assistant.agent.schemas import FindPlan, RequestPlan
from m365_assistant.config import DataClass
from m365_assistant.llm import LLMError, LLMRouter, ProviderPolicyError, SchemaError, Task
from m365_assistant.text import language_of

from . import metrics
from .datasets import LANGUAGES, PlannerCase

TARGET_INTENTS = frozenset({"meeting_prep", "meeting_update", "meeting_cancel", "invite_response"})
GATES = {"intent_accuracy": 0.90, "schema_valid": 0.98}


@dataclass(slots=True)
class PlannerOutcome:
    case: PlannerCase
    plan: RequestPlan | None
    outcome: str  # ok, repaired, schema_failed or error
    total_ms: float
    prompt_tokens: int | None = None
    output_tokens: int | None = None
    ttft_ms: float | None = None
    error: str | None = None


async def run(
    router: LLMRouter,
    cases: Sequence[PlannerCase],
    *,
    progress: Callable[[PlannerOutcome], None] | None = None,
    fast: bool = False,
) -> list[PlannerOutcome]:
    """Each case's plan. With `fast`, the find fast path's call instead (the find-request skill), its FindPlan made
    into a plan as the assistant does it, with the language code detects (evals/find.py)."""
    outcomes = []
    for case in cases:
        started = time.perf_counter()
        try:
            result = await router.generate(
                Task.PLAN,
                DataClass.SYNTHETIC,
                find_messages(case.text) if fast else planner_messages(case.text),
                schema=FindPlan if fast else RequestPlan,
                max_tokens=FIND_MAX_TOKENS if fast else PLAN_MAX_TOKENS,
                temperature=0.0,
            )
        except ProviderPolicyError:
            raise
        except SchemaError as exc:
            outcome = PlannerOutcome(case, None, "schema_failed", _ms(started), error=str(exc))
        except LLMError as exc:
            outcome = PlannerOutcome(case, None, "error", _ms(started), error=str(exc))
        else:
            if fast:
                assert isinstance(result.parsed, FindPlan)
                plan = as_plan(result.parsed, case.text, language_of(case.text))
            else:
                assert isinstance(result.parsed, RequestPlan)
                plan = result.parsed
            outcome = PlannerOutcome(
                case,
                plan,
                "repaired" if result.repaired else "ok",
                _ms(started),
                result.prompt_tokens,
                result.output_tokens,
                result.ttft_ms,
            )
        outcomes.append(outcome)
        if progress:
            progress(outcome)
    return outcomes


def _ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 1)


def flagged(plan: RequestPlan | None) -> bool:
    """Would the assistant ask a clarifying question? A failed plan always ends in a question or an apology."""
    return plan is None or plan.confidence < UNCLEAR_BELOW


def score(outcomes: Sequence[PlannerOutcome]) -> dict[str, Any]:
    n = len(outcomes)
    clear = [o for o in outcomes if not o.case.ambiguous]
    unclear = [o for o in outcomes if o.case.ambiguous]

    def intent_ok(o: PlannerOutcome) -> bool:
        return o.plan is not None and o.plan.intent == o.case.intent

    people = [0, 0, 0]
    for o in outcomes:
        if "people" in o.case.skip:
            continue
        counts = metrics.match_counts(o.plan.people if o.plan else [], o.case.people, metrics.names_match)
        people = [a + b for a, b in zip(people, counts, strict=True)]
    timed = [o for o in outcomes if "time" not in o.case.skip]
    sourced = [o for o in outcomes if o.case.sources is not None]
    keyed = [o for o in outcomes if o.case.keywords]
    targeted = [o for o in clear if o.case.intent in TARGET_INTENTS]

    def sources_recall(o: PlannerOutcome) -> float:
        wanted = set(o.case.sources or ())
        return len(wanted & set(o.plan.sources if o.plan else ())) / len(wanted)

    def keyword_recall(o: PlannerOutcome) -> float:
        said = " ".join(o.plan.keywords) if o.plan else ""
        return sum(metrics.phrase_in(word, said) for word in o.case.keywords) / len(o.case.keywords)

    latencies = [o.total_ms for o in outcomes if o.plan is not None]
    speeds = [
        o.output_tokens / ((o.total_ms - o.ttft_ms) / 1000)
        for o in outcomes
        if o.output_tokens and o.ttft_ms is not None and o.total_ms > o.ttft_ms
    ]
    summary: dict[str, Any] = {
        "cases": n,
        "clear_cases": len(clear),
        "schema_valid": metrics.ratio(sum(o.outcome == "ok" for o in outcomes), n),
        "schema_valid_after_repair": metrics.ratio(sum(o.outcome in {"ok", "repaired"} for o in outcomes), n),
        "intent_accuracy": metrics.ratio(sum(map(intent_ok, clear)), len(clear)),
        **{
            f"intent_accuracy_{lang}": metrics.ratio(
                sum(intent_ok(o) for o in clear if o.case.language == lang),
                sum(o.case.language == lang for o in clear),
            )
            for lang in LANGUAGES
        },
        "language_accuracy": metrics.ratio(
            sum(o.plan is not None and o.plan.language == o.case.language for o in outcomes), n
        ),
        "people_f1": metrics.f1(*people),
        "time_accuracy": metrics.ratio(
            sum(o.plan is not None and metrics.same_phrase(o.plan.time_phrase, o.case.time) for o in timed), len(timed)
        ),
        "sources_recall": metrics.mean(map(sources_recall, sourced)),
        "keyword_recall": metrics.mean(map(keyword_recall, keyed)),
        "target_accuracy": metrics.ratio(
            sum(o.plan is not None and (o.plan.target is not None) == (o.case.target is not None) for o in targeted),
            len(targeted),
        ),
        "unclear_flagged": metrics.ratio(sum(flagged(o.plan) for o in unclear), len(unclear)),
        "clear_flagged": metrics.ratio(sum(flagged(o.plan) for o in clear), len(clear)),
        "p50_ms": metrics.percentile(latencies, 50),
        "p90_ms": metrics.percentile(latencies, 90),
        "mean_prompt_tokens": metrics.mean(o.prompt_tokens for o in outcomes if o.prompt_tokens),
        "mean_output_tokens": metrics.mean(o.output_tokens for o in outcomes if o.output_tokens),
        "generation_tokens_per_s": metrics.mean(speeds),
    }
    summary["gates"] = {name: _passes(summary[name], bar) for name, bar in GATES.items()}
    summary["confusions"] = Counter(
        f"{o.case.intent} → {o.plan.intent if o.plan else o.outcome}" for o in clear if not intent_ok(o)
    ).most_common()
    return summary


def _passes(value: float | None, bar: float) -> bool:
    return value is not None and value >= bar


def rows(outcomes: Sequence[PlannerOutcome]) -> list[dict[str, Any]]:
    """Per-case results for the JSON report. Synthetic requests only."""
    return [
        {
            "id": o.case.id,
            "language": o.case.language,
            "intent": o.case.intent,
            "ambiguous": o.case.ambiguous,
            "outcome": o.outcome,
            "plan": o.plan.model_dump() if o.plan else None,
            "total_ms": o.total_ms,
            "prompt_tokens": o.prompt_tokens,
            "output_tokens": o.output_tokens,
            "error": o.error,
        }
        for o in outcomes
    ]
