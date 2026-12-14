"""Free cloud models, for synthetic data only: development and eval judging.

A cloud provider can't even be constructed when the process runs with real data. The provider policy
and the configuration check enforce the same rule (AGENTS.md rule 4), so it takes three independent
mistakes to send real content to the cloud.

**Not verified live:** both request formats follow the providers' public docs and are tested with
recorded shapes. They are first called for real when a free key is added in synthetic mode.
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx
from pydantic import BaseModel

from ..config import DataClass
from .types import LLMError, LLMResult, Message, ProviderPolicyError

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class _CloudProvider:
    allowed_data = frozenset({DataClass.SYNTHETIC})
    vendor = "cloud"

    def __init__(
        self, client: httpx.AsyncClient, api_key: str, model: str, *, process_mode: DataClass, timeout_s: float = 120.0
    ) -> None:
        if process_mode is not DataClass.SYNTHETIC:
            raise ProviderPolicyError(f"{self.vendor} may only be used when DATA_MODE=synthetic.")
        self._client = client
        self._key = api_key
        self.model = model
        self.name = f"{self.vendor}:{model}"
        self._timeout = timeout_s

    async def embed(self, texts: list[str]) -> list[list[float]]:
        raise LLMError(f"{self.name} isn't used for embeddings.")

    async def _post(self, url: str, body: dict[str, Any], headers: dict[str, str]) -> tuple[dict[str, Any], float]:
        started = time.perf_counter()
        try:
            response = await self._client.post(url, json=body, headers=headers, timeout=self._timeout)
        except httpx.TimeoutException:
            raise LLMError(f"{self.name} timed out after {self._timeout:.0f} s.") from None
        except httpx.HTTPError as exc:
            raise LLMError(f"Could not reach {self.vendor} ({type(exc).__name__}).") from None
        total_ms = (time.perf_counter() - started) * 1000
        if response.status_code == 429:
            raise LLMError(f"{self.name} hit its free-tier rate limit (HTTP 429). Try again later.")
        if response.status_code >= 400:
            raise LLMError(f"{self.name} failed with HTTP {response.status_code}.")
        try:
            return response.json(), total_ms
        except ValueError:
            raise LLMError(f"{self.name} returned a reply that isn't JSON.") from None


def _schema_instruction(schema: type[BaseModel]) -> str:
    return "Reply with only a JSON object that matches this JSON schema:\n" + json.dumps(schema.model_json_schema())


class GroqProvider(_CloudProvider):
    """Groq's OpenAI-compatible chat completions API."""

    vendor = "groq"

    async def generate(
        self, messages: list[Message], *, schema: type[BaseModel] | None, max_tokens: int, temperature: float
    ) -> LLMResult:
        payload = [{"role": m.role, "content": m.content} for m in messages]
        body: dict[str, Any] = {
            "model": self.model,
            "messages": payload,
            "temperature": temperature,
            "max_completion_tokens": max_tokens,
        }
        if schema is not None:
            payload.insert(0, {"role": "system", "content": _schema_instruction(schema)})
            body["response_format"] = {"type": "json_object"}
        data, total_ms = await self._post(GROQ_URL, body, {"Authorization": f"Bearer {self._key}"})
        try:
            text = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise LLMError(f"{self.name} returned no message content.") from None
        usage = data.get("usage") or {}
        return LLMResult(
            text=text or "",
            provider=self.name,
            model=self.model,
            total_ms=total_ms,
            prompt_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
        )


class GeminiProvider(_CloudProvider):
    """Google AI Studio's generateContent API."""

    vendor = "gemini"

    async def generate(
        self, messages: list[Message], *, schema: type[BaseModel] | None, max_tokens: int, temperature: float
    ) -> LLMResult:
        system = "\n\n".join(m.content for m in messages if m.role == "system")
        contents = [
            {"role": "model" if m.role == "assistant" else "user", "parts": [{"text": m.content}]}
            for m in messages
            if m.role != "system"
        ]
        config: dict[str, Any] = {"temperature": temperature, "maxOutputTokens": max_tokens}
        if schema is not None:
            config["responseMimeType"] = "application/json"
            config["responseJsonSchema"] = schema.model_json_schema()
        body: dict[str, Any] = {"contents": contents, "generationConfig": config}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        url = GEMINI_URL.format(model=self.model)
        data, total_ms = await self._post(url, body, {"x-goog-api-key": self._key})
        try:
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(part.get("text", "") for part in parts)
        except (KeyError, IndexError, TypeError):
            raise LLMError(f"{self.name} returned no content (it may have been blocked).") from None
        usage = data.get("usageMetadata") or {}
        return LLMResult(
            text=text,
            provider=self.name,
            model=self.model,
            total_ms=total_ms,
            prompt_tokens=usage.get("promptTokenCount"),
            output_tokens=usage.get("candidatesTokenCount"),
        )
