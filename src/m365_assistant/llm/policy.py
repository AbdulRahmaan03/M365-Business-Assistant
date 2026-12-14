"""The provider policy and the router every model call goes through.

Every call declares its task and its data class. The policy picks a provider allowed for that data
class, or refuses (docs/blueprint/03-ai-design.md section 9):

- The process runs in one data mode. A call that declares the other data class is refused, so real
  and synthetic data never meet.
- Only providers whose `allowed_data` includes the data class can be chosen. Ollama allows both;
  cloud providers allow synthetic only.
- In real mode, cloud providers are never constructed at all.

The router also validates structured replies (one repair attempt) and logs each call's accounting
record, which never contains prompt or reply text.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

import httpx
from pydantic import BaseModel, ValidationError

from ..config import DataClass, Settings
from .cloud import GeminiProvider, GroqProvider
from .ollama import OllamaProvider
from .types import (
    CHAT_TASKS,
    FAST_TASKS,
    LLMError,
    LLMProvider,
    LLMResult,
    Message,
    ProviderPolicyError,
    SchemaError,
    Task,
)

log = logging.getLogger("m365_assistant.llm.calls")

DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"


class ProviderRegistry:
    """Which providers serve which task, for a process running in one data mode."""

    def __init__(self, process_mode: DataClass, routes: Mapping[Task, Sequence[LLMProvider]]) -> None:
        self.process_mode = process_mode
        self._routes = {task: tuple(providers) for task, providers in routes.items()}

    def providers_for(self, task: Task) -> tuple[LLMProvider, ...]:
        return self._routes.get(task, ())

    def all_providers(self) -> Iterable[LLMProvider]:
        seen: set[int] = set()
        for providers in self._routes.values():
            for provider in providers:
                if id(provider) not in seen:
                    seen.add(id(provider))
                    yield provider

    def choose(self, task: Task, data: DataClass) -> LLMProvider:
        if data is not self.process_mode:
            raise ProviderPolicyError(
                f"This process runs with {self.process_mode} data, so a call with {data} data is refused."
            )
        allowed = [p for p in self.providers_for(task) if data in p.allowed_data]
        if not allowed:
            raise ProviderPolicyError(f"No provider may receive {data} data for the {task} task.")  # fail closed
        return allowed[0]


def build_registry(settings: Settings, client: httpx.AsyncClient) -> ProviderRegistry:
    """Ollama for every real-data task; cloud judges only when DATA_MODE=synthetic and a key is set."""

    def ollama(model: str, think: bool | None = None) -> OllamaProvider:
        return OllamaProvider(
            client,
            settings.ollama_base_url,
            model,
            num_ctx=settings.ollama_num_ctx,
            keep_alive=settings.ollama_keep_alive,
            think=think,
            timeout_s=float(settings.max_turn_seconds),
        )

    fast, chat, embed = ollama(settings.fast_model), ollama(settings.chat_model), ollama(settings.embed_model)
    routes: dict[Task, list[LLMProvider]] = {task: [fast] for task in FAST_TASKS}
    routes |= {task: [chat] for task in CHAT_TASKS}
    routes[Task.EMBED] = [embed]
    judges: list[LLMProvider] = []
    if settings.data_mode is DataClass.SYNTHETIC:
        if settings.groq_api_key is not None:
            key = settings.groq_api_key.get_secret_value()
            judges.append(GroqProvider(client, key, DEFAULT_GROQ_MODEL, process_mode=settings.data_mode))
        if settings.gemini_api_key is not None:
            key = settings.gemini_api_key.get_secret_value()
            judges.append(GeminiProvider(client, key, DEFAULT_GEMINI_MODEL, process_mode=settings.data_mode))
    routes[Task.JUDGE] = judges
    return ProviderRegistry(settings.data_mode, routes)


@dataclass(frozen=True, slots=True)
class CallRecord:
    """Accounting for one model call. Never holds prompt or reply text."""

    task: str
    data: str
    provider: str
    outcome: str  # ok, repaired, schema_failed, error, refused
    total_ms: float
    prompt_tokens: int | None = None
    output_tokens: int | None = None
    ttft_ms: float | None = None


@dataclass
class CallLog:
    """Keeps call records in memory, for evals and the bake-off."""

    records: list[CallRecord] = field(default_factory=list)

    def add(self, record: CallRecord) -> None:
        self.records.append(record)


class LLMRouter:
    def __init__(self, registry: ProviderRegistry, call_log: CallLog | None = None) -> None:
        self.registry = registry
        self.call_log = call_log

    async def generate(
        self,
        task: Task,
        data: DataClass,
        messages: list[Message],
        *,
        schema: type[BaseModel] | None = None,
        max_tokens: int = 800,
        temperature: float = 0.2,
    ) -> LLMResult:
        started = time.perf_counter()
        try:
            provider = self.registry.choose(task, data)
        except ProviderPolicyError:
            self._record(task, data, "-", "refused", started)
            raise
        try:
            result = await provider.generate(messages, schema=schema, max_tokens=max_tokens, temperature=temperature)
        except LLMError:
            self._record(task, data, provider.name, "error", started)
            raise
        if schema is None:
            self._record(task, data, provider.name, "ok", started, result)
            return result

        parsed, error = _parse(schema, result.text)
        if parsed is not None:
            self._record(task, data, provider.name, "ok", started, result)
            return _with(result, parsed=parsed)

        # One repair: send the validation error back, then give up.
        repair = [*messages, Message("assistant", result.text), Message("user", _repair_prompt(error))]
        try:
            second = await provider.generate(repair, schema=schema, max_tokens=max_tokens, temperature=0.0)
        except LLMError:
            self._record(task, data, provider.name, "error", started, result)
            raise
        parsed, _ = _parse(schema, second.text)
        if parsed is None:
            self._record(task, data, provider.name, "schema_failed", started, second)
            raise SchemaError(f"{provider.name} didn't return valid {schema.__name__} JSON after one repair.")
        self._record(task, data, provider.name, "repaired", started, second)
        return _with(second, parsed=parsed, repaired=True)

    async def embed(self, data: DataClass, texts: list[str]) -> list[list[float]]:
        started = time.perf_counter()
        provider = self.registry.choose(Task.EMBED, data)
        try:
            vectors = await provider.embed(texts)
        except LLMError:
            self._record(Task.EMBED, data, provider.name, "error", started)
            raise
        self._record(Task.EMBED, data, provider.name, "ok", started)
        return vectors

    def _record(
        self, task: Task, data: DataClass, provider: str, outcome: str, started: float, result: LLMResult | None = None
    ) -> None:
        record = CallRecord(
            task=str(task),
            data=str(data),
            provider=provider,
            outcome=outcome,
            total_ms=round((time.perf_counter() - started) * 1000, 1),
            prompt_tokens=result.prompt_tokens if result else None,
            output_tokens=result.output_tokens if result else None,
            ttft_ms=round(result.ttft_ms, 1) if result and result.ttft_ms is not None else None,
        )
        log.info("model call", extra={"call": _as_dict(record)})
        if self.call_log is not None:
            self.call_log.add(record)


def _parse(schema: type[BaseModel], text: str) -> tuple[BaseModel | None, str]:
    try:
        return schema.model_validate_json(_strip_fences(text)), ""
    except ValidationError as exc:
        # Field locations and messages only: never the model's text.
        details = "; ".join(
            f"{'.'.join(str(p) for p in e['loc']) or 'reply'}: {e['msg']}" for e in exc.errors(include_input=False)
        )
        return None, details[:600]


def _strip_fences(text: str) -> str:
    """Some models wrap JSON in ``` fences even when asked not to."""
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped.split("\n", 1)[1] if "\n" in stripped else ""
        stripped = stripped.rsplit("```", 1)[0]
    return stripped.strip()


def _repair_prompt(error: str) -> str:
    return (
        "Your reply did not match the required JSON schema. Problems: "
        f"{error}. Reply again with only the corrected JSON object."
    )


def _with(result: LLMResult, *, parsed: BaseModel, repaired: bool = False) -> LLMResult:
    return LLMResult(
        text=result.text,
        provider=result.provider,
        model=result.model,
        total_ms=result.total_ms,
        prompt_tokens=result.prompt_tokens,
        output_tokens=result.output_tokens,
        ttft_ms=result.ttft_ms,
        parsed=parsed,
        repaired=repaired,
    )


def _as_dict(record: CallRecord) -> dict[str, object]:
    return {name: getattr(record, name) for name in record.__slots__}
