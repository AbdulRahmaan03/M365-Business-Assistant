"""The planner (03 §3, §7): one structured call on the fast model turns a message into a RequestPlan.

The `plan-request` skill is the prompt. Code then resolves the plan's names, time phrase and target. The evals use
the same messages (evals/planner.py), so the eval measures what the assistant runs.
"""

from __future__ import annotations

from ..config import DataClass
from ..llm import LLMRouter, Message, SchemaError, Task
from .schemas import RequestPlan
from .skills import load_skill

PLAN_MAX_TOKENS = 300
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


def unclear(plan: RequestPlan) -> bool:
    return plan.confidence < UNCLEAR_BELOW
