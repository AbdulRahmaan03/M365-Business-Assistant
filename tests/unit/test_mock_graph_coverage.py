"""The mock serves exactly the Phase 1–3 rows of the Graph matrix (04 §6): no more, no less."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from m365_assistant.graph import GraphError, UserContext
from m365_assistant.graph.mock import ROUTES, UNSERVED, MockGraph

DOC = Path(__file__).resolve().parents[2] / "docs" / "blueprint" / "04-microsoft-365-integration.md"
ROW = re.compile(
    r"^\| (G\d+) \| [^|]* \| `(GET|POST|PATCH|PUT|DELETE) ([^`?\s]+)[^`]*`[^|]* \| [^|]* \| ([^|]+) \|", re.MULTILINE
)


def _shape(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "{}", path)


def documented() -> dict[str, tuple[str, str]]:
    """Rows for Phases 1 to 3: {row: (method, path)}."""
    rows = {}
    for row, method, path, phase in ROW.findall(DOC.read_text(encoding="utf-8")):
        if phase.strip()[:1] in {"1", "2", "3"}:
            rows[row] = (method, _shape(path))
    return rows


def test_the_matrix_parses() -> None:
    rows = documented()
    assert len(rows) >= 40
    assert rows["G1"] == ("GET", "/me")
    assert rows["G34"] == ("GET", "/drives/{}/items/{}/content")
    assert "G4" not in rows  # people search via /search/query is a later phase


def test_every_phase_1_to_3_row_is_served_and_nothing_else() -> None:
    served = {row: (route.method, _shape(route.template)) for route in ROUTES for row in route.rows}
    assert served == documented()


def test_each_row_is_served_once() -> None:
    rows = [row for route in ROUTES for row in route.rows]
    assert len(rows) == len(set(rows))


@pytest.mark.parametrize(
    "path",
    [
        "/me/contacts",
        "/me/onlineMeetings",  # Phase 4 (G43)
        "/me/joinedTeams",  # Phase 4 (G46)
        "/users/someone@democo.example/messages",
        "/beta/me",
    ],
)
async def test_unlisted_endpoints_are_refused(graph: MockGraph, omar: UserContext, path: str) -> None:
    with pytest.raises(GraphError) as caught:
        await graph.get(omar, path)
    assert caught.value.status == 400
    assert "04" in caught.value.message
    if not path.startswith("/beta"):
        assert caught.value.message == UNSERVED
