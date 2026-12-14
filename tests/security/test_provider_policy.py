"""Real company data can only reach local models (AGENTS.md rule 4).

Every branch of the provider policy has a test here that proves the unsafe path is blocked
(docs/blueprint/07-delivery-plan.md section 8).
"""

from __future__ import annotations

import httpx
import pytest
from pydantic import SecretStr

from m365_assistant.config import DataClass, Settings
from m365_assistant.llm import CallLog, LLMRouter, Message, ProviderPolicyError, ProviderRegistry, Task, build_registry
from m365_assistant.llm.cloud import GeminiProvider, GroqProvider
from m365_assistant.llm.ollama import OllamaProvider
from tests.conftest import SYNTHETIC_SETTINGS, make_settings
from tests.fakes import LOCAL, SYNTHETIC_ONLY, FakeProvider

HELLO = [Message("user", "hello")]


@pytest.mark.parametrize("provider_class", [GroqProvider, GeminiProvider])
async def test_cloud_providers_cannot_be_built_in_real_mode(provider_class: type) -> None:
    async with httpx.AsyncClient() as client:
        with pytest.raises(ProviderPolicyError):
            provider_class(client, "key", "model", process_mode=DataClass.REAL)


@pytest.mark.parametrize("provider_class", [GroqProvider, GeminiProvider])
async def test_cloud_providers_accept_synthetic_data_only(provider_class: type) -> None:
    async with httpx.AsyncClient() as client:
        provider = provider_class(client, "key", "model", process_mode=DataClass.SYNTHETIC)
    assert provider.allowed_data == frozenset({DataClass.SYNTHETIC})


def test_ollama_may_receive_both_data_classes() -> None:
    assert OllamaProvider.allowed_data == frozenset({DataClass.REAL, DataClass.SYNTHETIC})


async def test_real_registry_never_builds_cloud_providers_even_if_keys_slip_through() -> None:
    # model_construct skips validation, as if the config check had a bug.
    values = {**SYNTHETIC_SETTINGS, "data_mode": DataClass.REAL, "app_env": "local"}
    settings = Settings.model_construct(
        **values,  # type: ignore[arg-type]
        groq_api_key=SecretStr("gsk_should_never_be_used"),
        gemini_api_key=SecretStr("AIza_should_never_be_used"),
    )
    async with httpx.AsyncClient() as client:
        registry = build_registry(settings, client)
    names = [provider.name for provider in registry.all_providers()]
    assert all(name.startswith("ollama:") for name in names)
    assert registry.providers_for(Task.JUDGE) == ()


async def test_synthetic_registry_routes_tasks_and_adds_cloud_judges() -> None:
    settings = make_settings(groq_api_key="gsk_test_key_value", gemini_api_key="AIza_test_key_value")
    async with httpx.AsyncClient() as client:
        registry = build_registry(settings, client)
    assert registry.choose(Task.PLAN, DataClass.SYNTHETIC).name == "ollama:fast-model:3b"
    assert registry.choose(Task.DRAFT, DataClass.SYNTHETIC).name == "ollama:chat-model:8b"
    assert registry.choose(Task.EMBED, DataClass.SYNTHETIC).name == "ollama:embed-model"
    judges = [p.name for p in registry.providers_for(Task.JUDGE)]
    assert judges == ["groq:openai/gpt-oss-120b", "gemini:gemini-2.5-flash"]


def test_real_data_is_refused_in_a_synthetic_process() -> None:
    registry = ProviderRegistry(DataClass.SYNTHETIC, {Task.PLAN: [FakeProvider("local", LOCAL)]})
    with pytest.raises(ProviderPolicyError, match="runs with synthetic data"):
        registry.choose(Task.PLAN, DataClass.REAL)


def test_synthetic_data_is_refused_in_a_real_process() -> None:
    registry = ProviderRegistry(DataClass.REAL, {Task.PLAN: [FakeProvider("local", LOCAL)]})
    with pytest.raises(ProviderPolicyError, match="runs with real data"):
        registry.choose(Task.PLAN, DataClass.SYNTHETIC)


def test_real_data_never_goes_to_a_synthetic_only_provider() -> None:
    cloud = FakeProvider("cloud", SYNTHETIC_ONLY)
    registry = ProviderRegistry(DataClass.REAL, {Task.JUDGE: [cloud]})
    with pytest.raises(ProviderPolicyError, match="No provider may receive real data"):
        registry.choose(Task.JUDGE, DataClass.REAL)


def test_policy_skips_a_disallowed_provider_and_picks_an_allowed_one() -> None:
    cloud, local = FakeProvider("cloud", SYNTHETIC_ONLY), FakeProvider("local", LOCAL)
    registry = ProviderRegistry(DataClass.REAL, {Task.PLAN: [cloud, local]})
    assert registry.choose(Task.PLAN, DataClass.REAL) is local


def test_a_task_without_providers_is_refused() -> None:
    registry = ProviderRegistry(DataClass.SYNTHETIC, {})
    with pytest.raises(ProviderPolicyError):
        registry.choose(Task.ANSWER, DataClass.SYNTHETIC)


async def test_router_refuses_and_records_without_calling_any_provider() -> None:
    cloud = FakeProvider("cloud", SYNTHETIC_ONLY)
    calls = CallLog()
    router = LLMRouter(ProviderRegistry(DataClass.REAL, {Task.JUDGE: [cloud]}), calls)
    with pytest.raises(ProviderPolicyError):
        await router.generate(Task.JUDGE, DataClass.REAL, HELLO)
    assert cloud.calls == []
    assert [r.outcome for r in calls.records] == ["refused"]


async def test_router_embed_refuses_mixed_data() -> None:
    registry = ProviderRegistry(DataClass.SYNTHETIC, {Task.EMBED: [FakeProvider("local", LOCAL)]})
    with pytest.raises(ProviderPolicyError):
        await LLMRouter(registry).embed(DataClass.REAL, ["text"])
