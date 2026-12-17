"""How the bot is put together (agent/assistant.py): the demo agent on DemoCo, in memory, and each agent refusing the
other's data. The real agent's wiring is tested with the database in tests/integration/test_real_agent.py."""

from __future__ import annotations

from datetime import time
from uuid import UUID

import pytest

from m365_assistant.agent.assistant import demo_agent, real_agent
from m365_assistant.db.store import MemoryStore
from m365_assistant.graph import UserContext
from m365_assistant.graph.mock import MockGraph
from tests.conftest import make_settings
from tests.unit.test_identity import real_settings


async def no_token(_user_id: UUID) -> str | None:
    return None


async def test_the_demo_agent_runs_on_democo_without_a_database(
    graph: MockGraph, omar: UserContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(MockGraph, "load", classmethod(lambda cls, *args, **kwargs: graph))
    async with demo_agent(make_settings(briefing_prepare_at="06:30", cache_ttl_days=7)) as agent:
        assert isinstance(agent.store, MemoryStore) and await agent.store.users() == [omar]
        assert agent.assistant.store is agent.store and agent.assistant.keep_days == 7
        assert agent.session_for(None).user == omar  # every chat is DemoCo's pilot user
        jobs = agent.jobs
        assert jobs is not None and jobs.store is agent.store and jobs.prepare_at == time(6, 30)
        assert jobs.keep_days == 7 and jobs.clock() == graph.now  # DemoCo's time
        assert await jobs.purge() == {"briefings": 0, "mail_triage": 0}  # type: ignore[misc]


async def test_each_agent_refuses_the_other_kind_of_data() -> None:
    with pytest.raises(ValueError, match="synthetic data only"):
        async with demo_agent(real_settings()):
            pass
    with pytest.raises(ValueError, match="DATA_MODE=real"):
        async with real_agent(make_settings(), no_token):
            pass
