"""Small fakes shared by tests."""

from __future__ import annotations

from collections.abc import Iterable

from pydantic import BaseModel

from m365_assistant.config import DataClass
from m365_assistant.llm.types import LLMError, LLMResult, Message


class FakeProvider:
    """A provider that returns scripted replies and records what it was sent."""

    def __init__(self, name: str, allowed: Iterable[DataClass], replies: Iterable[str | Exception] = ()) -> None:
        self.name = name
        self.model = name
        self.allowed_data = frozenset(allowed)
        self.calls: list[list[Message]] = []
        self._replies = list(replies)

    async def generate(
        self, messages: list[Message], *, schema: type[BaseModel] | None, max_tokens: int, temperature: float
    ) -> LLMResult:
        self.calls.append(list(messages))
        reply = self._replies.pop(0) if self._replies else "ok"
        if isinstance(reply, Exception):
            raise reply
        return LLMResult(
            text=reply, provider=self.name, model=self.model, total_ms=1.0, prompt_tokens=10, output_tokens=5, ttft_ms=2
        )

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            raise LLMError("nothing to embed")
        return [[float(len(t)), 0.0, 1.0] for t in texts]


LOCAL = (DataClass.REAL, DataClass.SYNTHETIC)
SYNTHETIC_ONLY = (DataClass.SYNTHETIC,)
