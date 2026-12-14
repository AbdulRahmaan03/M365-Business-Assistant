"""The agent's conversation state in PostgreSQL (02 D5, 03 §3): a question survives a restart, threads are keyed
by user, nothing is pickled, and the database roles keep their limits on the checkpoint tables.

Run with `pytest -m integration` while `docker compose up -d db` is running."""

from __future__ import annotations

import json
from typing import Any

import psycopg
import pytest
from psycopg import errors

from m365_assistant.agent.assistant import Assistant, postgres_checkpointer
from m365_assistant.config import DataClass
from m365_assistant.graph import UserContext
from m365_assistant.graph.mock import MockGraph
from m365_assistant.llm import LLMRouter, ProviderRegistry, Task
from m365_assistant.tools.session import ToolSession
from tests.fakes import LOCAL, FakeProvider
from tests.integration.conftest import Databases

pytestmark = pytest.mark.integration

PLAN = json.dumps({"intent": "find", "language": "en", "people": ["Ahmed"], "time_phrase": None, "sources": ["mail"],
                   "keywords": ["proposal"], "target": None, "confidence": 0.9})  # fmt: skip


def assistant(saver: Any, plans: list[str]) -> Assistant:
    fast = FakeProvider("fast", LOCAL, plans)
    router = LLMRouter(ProviderRegistry(DataClass.SYNTHETIC, {Task.PLAN: [fast]}))
    return Assistant(router, DataClass.SYNTHETIC, saver, max_turn_seconds=60)


async def test_a_question_survives_a_restart(dbs: Databases, graph: MockGraph, omar: UserContext) -> None:
    def session() -> ToolSession:
        return ToolSession(omar, graph, now=lambda: graph.now)

    async with postgres_checkpointer(dbs.rw) as saver:
        question = await assistant(saver, [PLAN]).handle(session(), "chat-1", "find the proposal from Ahmed")
    assert question.kind == "question"

    async with postgres_checkpointer(dbs.rw) as saver:  # a new process: a new pool and a new graph
        answer = await assistant(saver, []).handle(session(), "chat-1", "1")
    assert answer.kind == "results" and "from Ahmed Al Mansoori" in answer.text

    with psycopg.connect(dbs.rw) as conn:
        threads = {row[0] for row in conn.execute("SELECT DISTINCT thread_id FROM checkpoints")}
        kinds = {row[0] for row in conn.execute("SELECT DISTINCT type FROM checkpoint_blobs")}
    assert threads == {f"{omar.user_id}:chat-1"}
    assert "pickle" not in kinds


def test_the_roles_limits_on_conversation_state(dbs: Databases) -> None:
    with psycopg.connect(dbs.maint, autocommit=True) as conn:  # the nightly purge can read and delete
        conn.execute("DELETE FROM checkpoint_writes WHERE thread_id = 'gone'")
        conn.execute("DELETE FROM checkpoint_blobs WHERE thread_id = 'gone'")
        conn.execute("DELETE FROM checkpoints WHERE thread_id = 'gone'")
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("INSERT INTO checkpoints (thread_id, checkpoint_id, checkpoint) VALUES ('x', 'y', '{}')")
    with psycopg.connect(dbs.rw, autocommit=True) as conn:  # the app can't touch LangGraph's version list
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("DELETE FROM checkpoint_migrations")
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("ALTER TABLE checkpoints ADD COLUMN sneaky int")
