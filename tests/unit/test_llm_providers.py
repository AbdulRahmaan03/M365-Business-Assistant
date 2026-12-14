"""Request and reply shapes for Ollama, Groq and Gemini (HTTP mocked with respx)."""

from __future__ import annotations

import json

import httpx
import pytest
import respx
from pydantic import BaseModel

from m365_assistant.config import DataClass
from m365_assistant.llm import LLMError, Message
from m365_assistant.llm.cloud import GEMINI_URL, GROQ_URL, GeminiProvider, GroqProvider
from m365_assistant.llm.ollama import OllamaProvider

OLLAMA = "http://127.0.0.1:11434"
MESSAGES = [Message("system", "Be brief."), Message("user", "Hi"), Message("assistant", "Hello"), Message("user", "?")]


class Answer(BaseModel):
    answer: str


def ollama(client: httpx.AsyncClient, think: bool | None = None) -> OllamaProvider:
    return OllamaProvider(client, OLLAMA, "qwen3:4b", num_ctx=8192, keep_alive="30m", think=think, timeout_s=5)


@respx.mock
async def test_ollama_chat_request_and_reply() -> None:
    route = respx.post(f"{OLLAMA}/api/chat").mock(
        return_value=httpx.Response(
            200,
            json={
                "message": {"role": "assistant", "content": '{"answer": "yes"}'},
                "prompt_eval_count": 120,
                "eval_count": 8,
                "load_duration": 2_000_000,
                "prompt_eval_duration": 30_000_000,
            },
        )
    )
    async with httpx.AsyncClient() as client:
        result = await ollama(client, think=False).generate(MESSAGES, schema=Answer, max_tokens=64, temperature=0.1)
    sent = json.loads(route.calls.last.request.content)
    assert sent["model"] == "qwen3:4b"
    assert sent["stream"] is False
    assert sent["keep_alive"] == "30m"
    assert sent["options"] == {"num_ctx": 8192, "num_predict": 64, "temperature": 0.1}
    assert sent["format"]["properties"]["answer"]["type"] == "string"
    assert sent["think"] is False
    assert [m["role"] for m in sent["messages"]] == ["system", "user", "assistant", "user"]
    assert result.text == '{"answer": "yes"}'
    assert (result.prompt_tokens, result.output_tokens) == (120, 8)
    assert result.ttft_ms == pytest.approx(32.0)


@respx.mock
async def test_ollama_omits_format_and_think_when_not_asked() -> None:
    route = respx.post(f"{OLLAMA}/api/chat").mock(return_value=httpx.Response(200, json={"message": {"content": "hi"}}))
    async with httpx.AsyncClient() as client:
        result = await ollama(client).generate(MESSAGES, schema=None, max_tokens=10, temperature=0)
    sent = json.loads(route.calls.last.request.content)
    assert "format" not in sent
    assert "think" not in sent
    assert result.ttft_ms is None


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (httpx.Response(404, json={"error": "model not found"}), "ollama pull qwen3:4b"),
        (httpx.Response(500, json={"error": "out of memory"}), "HTTP 500: out of memory"),
        (httpx.Response(500, text="not json"), "HTTP 500: no details"),
        (httpx.Response(200, text="not json"), "isn't JSON"),
        (httpx.Response(200, json={"message": {}}), "no message content"),
    ],
)
@respx.mock
async def test_ollama_errors_are_safe_and_clear(response: httpx.Response, expected: str) -> None:
    respx.post(f"{OLLAMA}/api/chat").mock(return_value=response)
    async with httpx.AsyncClient() as client:
        with pytest.raises(LLMError, match=expected):
            await ollama(client).generate(MESSAGES, schema=None, max_tokens=10, temperature=0)


@pytest.mark.parametrize(
    ("error", "expected"),
    [(httpx.ReadTimeout("slow"), "timed out"), (httpx.ConnectError("refused"), "Could not reach Ollama")],
)
@respx.mock
async def test_ollama_network_failures(error: Exception, expected: str) -> None:
    respx.post(f"{OLLAMA}/api/chat").mock(side_effect=error)
    async with httpx.AsyncClient() as client:
        with pytest.raises(LLMError, match=expected):
            await ollama(client).generate(MESSAGES, schema=None, max_tokens=10, temperature=0)


@respx.mock
async def test_ollama_embeddings_are_batched() -> None:
    def reply(request: httpx.Request) -> httpx.Response:
        texts = json.loads(request.content)["input"]
        return httpx.Response(200, json={"embeddings": [[float(i)] for i, _ in enumerate(texts)]})

    route = respx.post(f"{OLLAMA}/api/embed").mock(side_effect=reply)
    async with httpx.AsyncClient() as client:
        vectors = await ollama(client).embed([f"text {i}" for i in range(40)])
    assert len(vectors) == 40
    assert [len(json.loads(call.request.content)["input"]) for call in route.calls] == [32, 8]


@respx.mock
async def test_ollama_embedding_count_mismatch_is_an_error() -> None:
    respx.post(f"{OLLAMA}/api/embed").mock(return_value=httpx.Response(200, json={"embeddings": [[0.1]]}))
    async with httpx.AsyncClient() as client:
        with pytest.raises(LLMError, match="1 embeddings for 2 texts"):
            await ollama(client).embed(["a", "b"])


@respx.mock
async def test_groq_request_and_reply() -> None:
    route = respx.post(GROQ_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"answer": "ok"}'}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 4},
            },
        )
    )
    async with httpx.AsyncClient() as client:
        provider = GroqProvider(client, "gsk_test_key", "openai/gpt-oss-120b", process_mode=DataClass.SYNTHETIC)
        result = await provider.generate(MESSAGES, schema=Answer, max_tokens=50, temperature=0)
    request = route.calls.last.request
    sent = json.loads(request.content)
    assert request.headers["Authorization"] == "Bearer gsk_test_key"
    assert sent["response_format"] == {"type": "json_object"}
    assert "JSON schema" in sent["messages"][0]["content"]
    assert sent["max_completion_tokens"] == 50
    assert (result.text, result.prompt_tokens, result.output_tokens) == ('{"answer": "ok"}', 50, 4)


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (httpx.Response(429, json={}), "rate limit"),
        (httpx.Response(401, json={"error": "bad key gsk_test_key"}), "HTTP 401"),
        (httpx.Response(200, json={"choices": []}), "no message content"),
        (httpx.Response(200, text="<html>"), "isn't JSON"),
    ],
)
@respx.mock
async def test_groq_errors_never_echo_the_key(response: httpx.Response, expected: str) -> None:
    respx.post(GROQ_URL).mock(return_value=response)
    async with httpx.AsyncClient() as client:
        provider = GroqProvider(client, "gsk_test_key", "m", process_mode=DataClass.SYNTHETIC)
        with pytest.raises(LLMError, match=expected) as caught:
            await provider.generate(MESSAGES, schema=None, max_tokens=5, temperature=0)
    assert "gsk_test_key" not in str(caught.value)


@pytest.mark.parametrize(
    ("error", "expected"),
    [(httpx.ReadTimeout("slow"), "timed out"), (httpx.ConnectError("refused"), "Could not reach groq")],
)
@respx.mock
async def test_cloud_network_failures(error: Exception, expected: str) -> None:
    respx.post(GROQ_URL).mock(side_effect=error)
    async with httpx.AsyncClient() as client:
        provider = GroqProvider(client, "k", "m", process_mode=DataClass.SYNTHETIC)
        with pytest.raises(LLMError, match=expected):
            await provider.generate(MESSAGES, schema=None, max_tokens=5, temperature=0)


@respx.mock
async def test_gemini_request_and_reply() -> None:
    url = GEMINI_URL.format(model="gemini-2.5-flash")
    route = respx.post(url).mock(
        return_value=httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": '{"answer": '}, {"text": '"ok"}'}]}}],
                "usageMetadata": {"promptTokenCount": 40, "candidatesTokenCount": 6},
            },
        )
    )
    async with httpx.AsyncClient() as client:
        provider = GeminiProvider(client, "AIza_test", "gemini-2.5-flash", process_mode=DataClass.SYNTHETIC)
        result = await provider.generate(MESSAGES, schema=Answer, max_tokens=50, temperature=0)
    request = route.calls.last.request
    sent = json.loads(request.content)
    assert request.headers["x-goog-api-key"] == "AIza_test"
    assert sent["systemInstruction"] == {"parts": [{"text": "Be brief."}]}
    assert [c["role"] for c in sent["contents"]] == ["user", "model", "user"]
    assert sent["generationConfig"]["responseMimeType"] == "application/json"
    assert "answer" in sent["generationConfig"]["responseJsonSchema"]["properties"]
    assert (result.text, result.prompt_tokens, result.output_tokens) == ('{"answer": "ok"}', 40, 6)


@respx.mock
async def test_gemini_blocked_reply_is_an_error() -> None:
    respx.post(GEMINI_URL.format(model="m")).mock(return_value=httpx.Response(200, json={"candidates": []}))
    async with httpx.AsyncClient() as client:
        provider = GeminiProvider(client, "k", "m", process_mode=DataClass.SYNTHETIC)
        with pytest.raises(LLMError, match="no content"):
            await provider.generate([Message("user", "x")], schema=None, max_tokens=5, temperature=0)


async def test_cloud_providers_do_not_embed() -> None:
    async with httpx.AsyncClient() as client:
        provider = GeminiProvider(client, "k", "m", process_mode=DataClass.SYNTHETIC)
        with pytest.raises(LLMError, match="isn't used for embeddings"):
            await provider.embed(["x"])
