"""Model providers for an eval run: local Ollama models picked per run, plus cloud judges from settings.

Everything still goes through the provider policy (ProviderRegistry and LLMRouter), in synthetic mode.
"""

from __future__ import annotations

from typing import Any

import httpx

from m365_assistant.config import DataClass, Settings
from m365_assistant.llm import CallLog, LLMError, LLMRouter, ProviderRegistry, Task, build_registry
from m365_assistant.llm.ollama import OllamaProvider
from m365_assistant.llm.types import LLMProvider

EVAL_TIMEOUT_S = 300.0  # evals measure slow models instead of cutting them off; the report shows p90 latency


async def ollama_get(client: httpx.AsyncClient, settings: Settings, path: str) -> dict[str, Any]:
    try:
        response = await client.get(settings.ollama_base_url.rstrip("/") + path, timeout=30)
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise LLMError(f"Could not read {path} from Ollama ({type(exc).__name__}).") from None


async def capabilities(client: httpx.AsyncClient, settings: Settings, model: str) -> set[str]:
    try:
        response = await client.post(
            settings.ollama_base_url.rstrip("/") + "/api/show", json={"model": model}, timeout=30
        )
    except httpx.HTTPError as exc:
        raise LLMError(f"Could not reach Ollama ({type(exc).__name__}).") from None
    if response.status_code == 404:
        raise LLMError(f"Ollama doesn't have the model {model}. Run: ollama pull {model}")
    response.raise_for_status()
    return set(response.json().get("capabilities") or [])


async def ollama_provider(client: httpx.AsyncClient, settings: Settings, model: str) -> OllamaProvider:
    """A local model. Thinking models run with thinking off: on a CPU it costs minutes per answer."""
    think = False if "thinking" in await capabilities(client, settings, model) else None
    return OllamaProvider(
        client,
        settings.ollama_base_url,
        model,
        num_ctx=settings.ollama_num_ctx,
        keep_alive=settings.ollama_keep_alive,
        think=think,
        timeout_s=EVAL_TIMEOUT_S,
    )


def judges(settings: Settings, client: httpx.AsyncClient) -> list[LLMProvider]:
    """Cloud judges, built by the app's own registry: only in synthetic mode, only with a key set."""
    return list(build_registry(settings, client).providers_for(Task.JUDGE))


def eval_router(routes: dict[Task, LLMProvider], *, judge: list[LLMProvider] | None = None) -> LLMRouter:
    table: dict[Task, list[LLMProvider]] = {task: [provider] for task, provider in routes.items()}
    table[Task.JUDGE] = list(judge or [])
    return LLMRouter(ProviderRegistry(DataClass.SYNTHETIC, table), CallLog())


async def loaded_models(client: httpx.AsyncClient, settings: Settings) -> dict[str, float]:
    """Models Ollama has in memory, with their size in GB (on a CPU this is RAM)."""
    data = await ollama_get(client, settings, "/api/ps")
    return {m["name"]: round(m.get("size", 0) / 1e9, 2) for m in data.get("models", [])}
