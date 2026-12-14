"""Shared test setup.

Tests never read the developer's `.env` or real environment settings: every Settings field (and the
LangSmith tracing variables LangSmith reads directly) is removed from the environment for each test.
"""

from __future__ import annotations

import json

import pytest

from m365_assistant.config import _LEGACY_TRACING_VARS, Settings
from m365_assistant.graph import UserContext
from m365_assistant.graph.mock import Democo, MockGraph
from m365_assistant.graph.mock.data import parse_democo

SYNTHETIC_SETTINGS = {
    "app_env": "local",
    "data_mode": "synthetic",
    "database_url": "postgresql://app_rw:db-password-for-tests@127.0.0.1:5432/assistant",
    "chat_model": "chat-model:8b",
    "fast_model": "fast-model:3b",
    "embed_model": "embed-model",
}


def make_settings(**overrides: object) -> Settings:
    """Validated settings for tests, never read from a .env file."""
    return Settings(_env_file=None, **{**SYNTHETIC_SETTINGS, **overrides})  # type: ignore[call-arg]


@pytest.fixture(autouse=True)
def _isolated_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in [*Settings.model_fields, *_LEGACY_TRACING_VARS, "POSTGRES_PASSWORD"]:
        monkeypatch.delenv(name.upper(), raising=False)


@pytest.fixture(scope="session")
def democo() -> Democo:
    """DemoCo built in memory from the default seed, so tests don't depend on a generated file."""
    from synthetic.generate import DEFAULT_SEED, build_world, to_document

    document = json.loads(json.dumps(to_document(build_world(DEFAULT_SEED), DEFAULT_SEED)))
    return parse_democo(document)


@pytest.fixture
def graph(democo: Democo) -> MockGraph:
    """A fresh mock Graph per test: writes change its state."""
    return MockGraph(democo)


@pytest.fixture
def omar(graph: MockGraph) -> UserContext:
    return graph.user_context("omar.haddad")


@pytest.fixture
def ahmed(graph: MockGraph) -> UserContext:
    return graph.user_context("ahmed.almansoori")
