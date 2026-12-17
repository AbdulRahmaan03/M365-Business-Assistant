"""The real-tenant check script (07 Phase 1 task 8), on DemoCo's mock Graph: every check runs, and the output holds
only results, status codes, counts and hosts."""

from __future__ import annotations

from typing import Any

import pytest

from m365_assistant.graph import UserContext
from m365_assistant.graph.mock import MockGraph
from scripts import tenant_checks
from scripts.tenant_checks import Checks, path_shape, tampered


async def test_every_check_runs_on_democo(graph: MockGraph, omar: UserContext) -> None:
    results = await Checks(graph, omar, now=graph.now).run()
    rows = {c.row for c in results}
    assert {"G8", "G9", "G3", "G51", "G7, G51", "G10", "G19", "§9", "I5", "G25", "G46, G47"} <= rows
    failed = [c for c in results if c.outcome == "fail"]
    assert failed == [], tenant_checks.table(failed)
    assert next(c for c in results if c.row == "G25").outcome == "skip"  # never without the flag
    links = next(c for c in results if c.row == "I5")
    assert "outlook.office.example" in links.detail


async def test_output_holds_no_content(graph: MockGraph, omar: UserContext) -> None:
    printed = tenant_checks.table(await Checks(graph, omar, now=graph.now).run())
    for secret in ("Gulf Retail", "Ahmed", "Omar", "@democo.example", "proposal", "deltatoken", "ItemID"):
        assert secret not in printed


async def test_the_test_meeting_runs_only_when_asked(graph: MockGraph, omar: UserContext) -> None:
    writes: list[tuple[str, dict[str, Any]]] = []

    class Recording:
        def __getattr__(self, name: str) -> Any:
            return getattr(graph, name)

        async def write(self, user: UserContext, method: str, path: str, body: Any, *, action_id: Any) -> Any:
            writes.append((path, body))
            return {"onlineMeeting": {"joinUrl": "https://teams.microsoft.com/l/meetup-join/x"}}

    results = await Checks(Recording(), omar, now=graph.now).run()  # type: ignore[arg-type]
    assert writes == []
    results = await Checks(Recording(), omar, now=graph.now).run(create_meeting=True)  # type: ignore[arg-type]
    ((path, body),) = writes
    assert path == "/me/events" and "attendees" not in body and body["isOnlineMeeting"] is True
    meeting = next(c for c in results if c.row == "G25")
    assert meeting.outcome == "pass" and "teams.microsoft.com" in meeting.detail


@pytest.mark.parametrize(
    ("link", "shape"),
    [
        ("https://graph.microsoft.com/v1.0/me/mailFolders('inbox')/messages/delta?$deltatoken=abc",
         "/v1.0/me/mailFolders('…')/messages/delta"),
        ("https://graph.microsoft.com/v1.0/me/mailFolders/" + "A" * 60 + "/messages/delta?$deltatoken=abc",
         "/v1.0/me/mailFolders/…/messages/delta"),
    ],
)  # fmt: skip
def test_delta_link_shapes_hide_ids(link: str, shape: str) -> None:
    assert path_shape(link) == shape
    assert "AAAAnotarealtoken" in tampered(link) and "abc" not in tampered(link)
