"""Ollama: the only provider allowed to receive real company data.

Uses Ollama's native API (`/api/chat` and `/api/embed`). Structured outputs pass the JSON schema as
`format`. Context size and keep-alive are always set explicitly, because Ollama's defaults are small.
"""

from __future__ import annotations

import time
from typing import Any

import httpx
from pydantic import BaseModel

from ..config import DataClass
from .types import LLMError, LLMResult, Message

EMBED_BATCH = 32


class OllamaProvider:
    allowed_data = frozenset({DataClass.REAL, DataClass.SYNTHETIC})

    def __init__(
        self,
        client: httpx.AsyncClient,
        base_url: str,
        model: str,
        *,
        num_ctx: int,
        keep_alive: str,
        think: bool | None = None,
        timeout_s: float = 300.0,
    ) -> None:
        self._client = client
        self._base = base_url.rstrip("/")
        self.model = model
        self.name = f"ollama:{model}"
        self._num_ctx = num_ctx
        self._keep_alive = keep_alive
        self._think = think  # None: leave the model's default. False: no "thinking" text (faster on a CPU).
        self._timeout = timeout_s

    async def generate(
        self, messages: list[Message], *, schema: type[BaseModel] | None, max_tokens: int, temperature: float
    ) -> LLMResult:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "stream": False,
            "keep_alive": self._keep_alive,
            "options": {"num_ctx": self._num_ctx, "num_predict": max_tokens, "temperature": temperature},
        }
        if schema is not None:
            body["format"] = schema.model_json_schema()
        if self._think is not None:
            body["think"] = self._think
        started = time.perf_counter()
        data = await self._post("/api/chat", body)
        total_ms = (time.perf_counter() - started) * 1000
        message = data.get("message") or {}
        text = message.get("content")
        if not isinstance(text, str):
            raise LLMError(f"{self.name} returned no message content.")
        ttft_ns = (data.get("load_duration") or 0) + (data.get("prompt_eval_duration") or 0)
        return LLMResult(
            text=text,
            provider=self.name,
            model=self.model,
            total_ms=total_ms,
            prompt_tokens=data.get("prompt_eval_count"),
            output_tokens=data.get("eval_count"),
            ttft_ms=ttft_ns / 1e6 if ttft_ns else None,
        )

    async def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), EMBED_BATCH):
            batch = texts[start : start + EMBED_BATCH]
            body = {"model": self.model, "input": batch, "keep_alive": self._keep_alive, "truncate": True}
            data = await self._post("/api/embed", body)
            got = data.get("embeddings")
            if not isinstance(got, list) or len(got) != len(batch):
                raise LLMError(
                    f"{self.name} returned {len(got) if isinstance(got, list) else 0} embeddings "
                    f"for {len(batch)} texts."
                )
            vectors.extend(got)
        return vectors

    async def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = await self._client.post(self._base + path, json=body, timeout=self._timeout)
        except httpx.TimeoutException:
            raise LLMError(f"{self.name} timed out after {self._timeout:.0f} s.") from None
        except httpx.HTTPError as exc:
            raise LLMError(f"Could not reach Ollama at {self._base} ({type(exc).__name__}).") from None
        if response.status_code == 404:
            raise LLMError(f"Ollama doesn't have the model {self.model}. Run: ollama pull {self.model}")
        if response.status_code >= 400:
            raise LLMError(f"{self.name} failed with HTTP {response.status_code}: {_ollama_error(response)}")
        try:
            return response.json()
        except ValueError:
            raise LLMError(f"{self.name} returned a reply that isn't JSON.") from None


def _ollama_error(response: httpx.Response) -> str:
    """Ollama's own error text (about the request, never the prompt), shortened."""
    try:
        error = response.json().get("error", "")
    except ValueError:
        error = ""
    return str(error)[:200] or "no details"
