"""Structured replies are validated with one repair, and accounting never logs content."""

from __future__ import annotations

import logging

import pytest
from pydantic import BaseModel

from m365_assistant.config import DataClass
from m365_assistant.llm import CallLog, LLMError, LLMRouter, Message, ProviderRegistry, SchemaError, Task
from tests.fakes import LOCAL, FakeProvider

SECRET_PROMPT = "Quarterly figures for the Al Noor account are confidential"


class Plan(BaseModel):
    intent: str
    confidence: float


def router_with(*replies: str | Exception) -> tuple[LLMRouter, FakeProvider, CallLog]:
    provider = FakeProvider("local", LOCAL, replies)
    calls = CallLog()
    registry = ProviderRegistry(DataClass.SYNTHETIC, {Task.PLAN: [provider], Task.EMBED: [provider]})
    return LLMRouter(registry, calls), provider, calls


async def test_plain_generation_is_recorded() -> None:
    router, _, calls = router_with("hi there")
    result = await router.generate(Task.PLAN, DataClass.SYNTHETIC, [Message("user", "hello")])
    assert result.text == "hi there"
    record = calls.records[0]
    assert (record.task, record.data, record.outcome) == ("plan", "synthetic", "ok")
    assert (record.prompt_tokens, record.output_tokens) == (10, 5)


async def test_valid_json_is_parsed() -> None:
    router, _, _ = router_with('{"intent": "find", "confidence": 0.9}')
    result = await router.generate(Task.PLAN, DataClass.SYNTHETIC, [Message("user", "x")], schema=Plan)
    assert result.parsed == Plan(intent="find", confidence=0.9)
    assert not result.repaired


async def test_fenced_json_is_accepted() -> None:
    router, _, _ = router_with('```json\n{"intent": "ask", "confidence": 0.5}\n```')
    result = await router.generate(Task.PLAN, DataClass.SYNTHETIC, [Message("user", "x")], schema=Plan)
    assert result.parsed == Plan(intent="ask", confidence=0.5)


async def test_invalid_json_gets_one_repair() -> None:
    router, provider, calls = router_with('{"intent": "find"}', '{"intent": "find", "confidence": 0.8}')
    result = await router.generate(Task.PLAN, DataClass.SYNTHETIC, [Message("user", "x")], schema=Plan)
    assert result.repaired
    assert result.parsed == Plan(intent="find", confidence=0.8)
    repair_request = provider.calls[1][-1].content
    assert "confidence" in repair_request
    assert calls.records[-1].outcome == "repaired"


async def test_a_second_failure_raises_schema_error() -> None:
    router, provider, calls = router_with("not json", "still not json")
    with pytest.raises(SchemaError):
        await router.generate(Task.PLAN, DataClass.SYNTHETIC, [Message("user", "x")], schema=Plan)
    assert len(provider.calls) == 2
    assert calls.records[-1].outcome == "schema_failed"


async def test_provider_errors_are_recorded_and_raised() -> None:
    router, _, calls = router_with(LLMError("down"))
    with pytest.raises(LLMError):
        await router.generate(Task.PLAN, DataClass.SYNTHETIC, [Message("user", "x")])
    assert calls.records[-1].outcome == "error"


async def test_a_failed_repair_call_is_recorded_as_an_error() -> None:
    router, _, calls = router_with("not json", LLMError("down"))
    with pytest.raises(LLMError):
        await router.generate(Task.PLAN, DataClass.SYNTHETIC, [Message("user", "x")], schema=Plan)
    assert calls.records[-1].outcome == "error"


async def test_embeddings_are_recorded() -> None:
    router, _, calls = router_with()
    vectors = await router.embed(DataClass.SYNTHETIC, ["a", "bb"])
    assert len(vectors) == 2
    assert calls.records[-1].task == "embed"


async def test_embedding_errors_are_recorded() -> None:
    router, _, calls = router_with()
    with pytest.raises(LLMError):
        await router.embed(DataClass.SYNTHETIC, [])
    assert calls.records[-1].outcome == "error"


async def test_accounting_logs_never_contain_prompt_or_reply_text(caplog: pytest.LogCaptureFixture) -> None:
    router, _, _ = router_with("The Al Noor figures are attached")
    with caplog.at_level(logging.INFO, logger="m365_assistant.llm.calls"):
        await router.generate(Task.PLAN, DataClass.SYNTHETIC, [Message("user", SECRET_PROMPT)])
    logged = " ".join(str(vars(record)) for record in caplog.records)
    assert "model call" in logged
    assert "Al Noor" not in logged
