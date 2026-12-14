"""Types shared by the model providers, the provider policy and the router.

See docs/blueprint/02-architecture.md section 8.2 and docs/blueprint/03-ai-design.md section 9.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, Protocol

from pydantic import BaseModel

from ..config import DataClass


class Task(StrEnum):
    """What a model call is for. The policy routes each task to an allowed provider."""

    PLAN = "plan"  # fast model
    TRIAGE = "triage"  # fast model
    EXTRACT = "extract"  # fast model
    ANSWER = "answer"  # chat model
    DRAFT = "draft"  # chat model
    SUMMARISE = "summarise"  # chat model
    TOOL_LOOP = "tool_loop"  # chat model
    EMBED = "embed"  # embedding model
    JUDGE = "judge"  # eval judge: cloud, synthetic data only


FAST_TASKS = frozenset({Task.PLAN, Task.TRIAGE, Task.EXTRACT})
CHAT_TASKS = frozenset({Task.ANSWER, Task.DRAFT, Task.SUMMARISE, Task.TOOL_LOOP})


class LLMError(RuntimeError):
    """A model call failed. The message is safe to log and show: it never contains prompt or reply text."""


class ProviderPolicyError(LLMError):
    """The policy refused the call: no provider may receive this data for this task."""


class SchemaError(LLMError):
    """The reply didn't match the schema, even after one repair attempt."""


@dataclass(frozen=True, slots=True)
class Message:
    role: Literal["system", "user", "assistant"]
    content: str


@dataclass(frozen=True, slots=True)
class LLMResult:
    text: str
    provider: str
    model: str
    total_ms: float
    prompt_tokens: int | None = None
    output_tokens: int | None = None
    ttft_ms: float | None = None  # time to first token (Ollama: model load + prompt reading)
    parsed: BaseModel | None = None
    repaired: bool = False


class LLMProvider(Protocol):
    name: str
    model: str
    allowed_data: frozenset[DataClass]

    async def generate(
        self, messages: list[Message], *, schema: type[BaseModel] | None, max_tokens: int, temperature: float
    ) -> LLMResult: ...

    async def embed(self, texts: list[str]) -> list[list[float]]: ...
