"""The planner (03 §3, §7): one structured call on the fast model turns a message into a RequestPlan.

The `plan-request` skill is the prompt. Code then resolves the plan's names, time phrase and target. The evals use
the same messages (evals/planner.py), so the eval measures what the assistant runs.

The find fast path: when code has recognised a find request (`find.is_find_request`), a shorter call with the
`find-request` skill writes only the FindPlan's names, time words and topic words. Each token the model writes costs
about 0.15 s on the pilot PC, and a full plan is about 70 of them (evals/reports/planner-igpu-ministral-3-8b.md).
"""

from __future__ import annotations

from ..config import DataClass
from ..llm import LLMRouter, Message, SchemaError, Task
from .schemas import FindPlan, RequestPlan
from .skills import load_skill

PLAN_MAX_TOKENS = 300
FIND_MAX_TOKENS = 120  # names, a time phrase and up to 8 words
MAX_MESSAGE_CHARS = 2000  # a pasted email shouldn't fill the context window (03 §5)
UNCLEAR_BELOW = 0.5  # below this confidence the assistant asks instead of guessing (FR-X1, 03 §3)


def planner_messages(text: str) -> list[Message]:
    return [Message("system", load_skill("plan-request").body), Message("user", text[:MAX_MESSAGE_CHARS])]


async def plan_request(router: LLMRouter, data: DataClass, text: str) -> RequestPlan:
    """The plan for one message. Raises LLMError (model unavailable) or SchemaError (no valid plan after a repair)."""
    result = await router.generate(
        Task.PLAN, data, planner_messages(text), schema=RequestPlan, max_tokens=PLAN_MAX_TOKENS, temperature=0.0
    )
    if not isinstance(result.parsed, RequestPlan):  # the router validated it against this schema
        raise SchemaError("The planner's reply wasn't a RequestPlan.")
    return result.parsed


def find_messages(text: str) -> list[Message]:
    return [Message("system", load_skill("find-request").body), Message("user", text[:MAX_MESSAGE_CHARS])]


async def plan_find(router: LLMRouter, data: DataClass, text: str) -> FindPlan:
    """What to search for, for a message code has recognised as a find. Raises LLMError or SchemaError, like
    plan_request."""
    result = await router.generate(
        Task.PLAN, data, find_messages(text), schema=FindPlan, max_tokens=FIND_MAX_TOKENS, temperature=0.0
    )
    if not isinstance(result.parsed, FindPlan):
        raise SchemaError("The find call's reply wasn't a FindPlan.")
    return result.parsed


def unclear(plan: RequestPlan) -> bool:
    return plan.confidence < UNCLEAR_BELOW
