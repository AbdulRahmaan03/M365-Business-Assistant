"""The agent with a real local model (07 Phase 1 testing): the mock Graph (DemoCo), PostgreSQL for conversations and
the store, and Ollama with the models chosen in the bake-off (`CHAT_MODEL` and `FAST_MODEL` in `.env`).

It proves the pieces work together: the planner's structured output, the "Which Ahmed?" question answered with a
button, and the briefing's summaries, kept in the database and shown again without a second model call. DemoCo is
synthetic, so nothing real is involved.

Slow on a CPU: a few minutes, more if Ollama must load the model first. Run with `pytest -m ollama` while Ollama and
`docker compose up -d db` are running.
"""

from __future__ import annotations

from datetime import date

import httpx
import psycopg
import pytest
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from m365_assistant.agent.assistant import Assistant, postgres_pool, strict_serializer
from m365_assistant.config import ConfigError, DataClass, Settings, load_settings
from m365_assistant.db.store import PostgresStore
from m365_assistant.graph import UserContext
from m365_assistant.graph.mock import MockGraph
from m365_assistant.llm import CallLog, LLMRouter, build_registry
from m365_assistant.tools.session import ToolSession
from tests.conftest import make_settings
from tests.integration.conftest import Databases

pytestmark = pytest.mark.ollama  # not `integration`: that run stays quick

CHAT = "chat-ollama"


def tagged(model: str) -> str:
    return model if ":" in model else f"{model}:latest"


@pytest.fixture
def models() -> Settings:
    """Synthetic settings with the chosen models from `.env`, skipped when Ollama or a model is missing."""
    try:
        chosen = load_settings()
    except ConfigError as exc:
        pytest.skip(f"needs a valid .env: {exc}")
    try:
        tags = httpx.get(f"{chosen.ollama_base_url.rstrip('/')}/api/tags", timeout=5).json()
    except httpx.HTTPError:
        pytest.skip("Ollama isn't running")
    installed = {model["name"] for model in tags.get("models", [])}
    for model in (chosen.chat_model, chosen.fast_model):
        if tagged(model) not in installed:
            pytest.skip(f"{model} isn't installed (ollama pull {model})")
    return make_settings(
        chat_model=chosen.chat_model,
        fast_model=chosen.fast_model,
        embed_model=chosen.embed_model,
        ollama_base_url=chosen.ollama_base_url,
        max_turn_seconds=120,
    )


async def test_find_and_the_briefing_with_a_local_model(
    dbs: Databases, graph: MockGraph, omar: UserContext, models: Settings
) -> None:
    with psycopg.connect(dbs.rw, autocommit=True) as conn:  # DemoCo's pilot user, so the briefing can be kept
        conn.execute(
            "INSERT INTO users (id, entra_oid, tenant_id, display_name) VALUES (%s, %s, %s, 'DemoCo pilot user') "
            "ON CONFLICT DO NOTHING",
            (omar.user_id, omar.oid, omar.tenant_id),
        )

    def session() -> ToolSession:
        return ToolSession(omar, graph, now=lambda: graph.now)

    calls = CallLog()
    async with httpx.AsyncClient() as http, postgres_pool(dbs.rw) as pool:
        router = LLMRouter(build_registry(models, http), calls)
        store = PostgresStore(pool)
        saver = AsyncPostgresSaver(pool, serde=strict_serializer())
        assistant = Assistant(router, DataClass.SYNTHETIC, saver, max_turn_seconds=300, store=store)

        question = await assistant.handle(session(), CHAT, "find the proposal from Ahmed")
        assert question.kind == "question", question.text
        assert "Ahmed Al Mansoori" in question.data["labels"][0]
        answer = await assistant.choose(session(), CHAT, 0, "en")  # the first button
        assert answer.kind == "results" and "Final proposal v3 for Gulf Retail" in answer.text
        assert [(c.task, c.outcome) for c in calls.records] in ([("plan", "ok")], [("plan", "repaired")])

        briefing = await assistant.handle(session(), CHAT, "brief me")
        assert briefing.kind == "briefing" and briefing.data["summarised"] is True, briefing.text
        assert any(item["summary"] for item in briefing.data["emails"])  # the model picks what to summarise
        assert await store.briefing(omar.user_id, date.fromisoformat(briefing.data["date"])) is not None
        made = len(calls.records)

        again = await assistant.handle(session(), CHAT, "brief me")  # from the store: no second model call
        assert len(calls.records) == made
        assert [e["summary"] for e in again.data["emails"]] == [e["summary"] for e in briefing.data["emails"]]
