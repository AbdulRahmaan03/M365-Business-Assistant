"""The Graph endpoints the assistant may call: one route per 04 §6 row (Phases 1–3).

The mock Graph serves exactly these, and the real client refuses anything else, so an endpoint without a row in
04 can't be called (AGENTS.md rule 2). tests/unit/test_mock_graph_coverage.py checks the table against 04.
`kind` says how a route may be used: `read` (GET), `read_post` (a POST that only reads), `write` (only with an
approved action) or `download` (file content).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class Route:
    rows: tuple[str, ...]  # the 04 §6 rows this route serves
    method: str
    template: str  # the path as 04 writes it, with {placeholders}
    handler: str
    kind: str  # read, read_post, write or download
    extra: dict[str, Any] = field(default_factory=dict, hash=False)


ROUTES = [
    Route(("G1",), "GET", "/me", "get_me", "read"),
    Route(("G2",), "GET", "/users", "list_users", "read"),
    Route(("G3",), "GET", "/me/people", "list_people", "read"),
    Route(("G5",), "GET", "/me/mailboxSettings", "get_mailbox_settings", "read"),
    Route(("G6", "G21", "G31", "G37"), "POST", "/search/query", "search", "read_post"),
    Route(("G7",), "GET", "/me/messages/{id}", "get_message", "read"),
    Route(("G8",), "GET", "/me/messages", "list_messages", "read"),
    Route(("G9",), "GET", "/me/messages/{id}/attachments", "list_attachments", "read"),
    Route(("G10",), "GET", "/me/mailFolders/inbox/messages/delta", "message_delta", "read", {"folder": "inbox"}),
    Route(("G52",), "GET", "/me/mailFolders/{folder-id}", "get_mail_folder", "read"),
    Route(
        ("G11",), "GET", "/me/mailFolders/sentitems/messages/delta", "message_delta", "read", {"folder": "sentitems"}
    ),
    Route(("G12",), "POST", "/me/messages/{id}/createReply", "create_reply", "write"),
    Route(("G13",), "POST", "/me/messages/{id}/createReplyAll", "create_reply_all", "write"),
    Route(("G14",), "POST", "/me/messages/{id}/createForward", "create_forward", "write"),
    Route(("G15",), "POST", "/me/messages", "create_message", "write"),
    Route(("G16",), "PATCH", "/me/messages/{id}", "update_message", "write"),
    Route(("G17",), "POST", "/me/messages/{id}/send", "send_message", "write"),
    Route(("G18",), "GET", "/me/calendarView", "calendar_view", "read"),
    Route(("G19",), "GET", "/me/calendarView/delta", "calendar_delta", "read"),
    Route(("G20",), "GET", "/me/events/{id}", "get_event", "read"),
    Route(("G22",), "GET", "/me/events/{id}/instances", "list_instances", "read"),
    Route(("G23",), "POST", "/me/calendar/getSchedule", "get_schedule", "read_post"),
    Route(("G24",), "POST", "/me/findMeetingTimes", "find_meeting_times", "read_post"),
    Route(("G25",), "POST", "/me/events", "create_event", "write"),
    Route(("G26",), "PATCH", "/me/events/{id}", "update_event", "write"),
    Route(("G27",), "POST", "/me/events/{id}/cancel", "cancel_event", "write"),
    Route(("G28",), "POST", "/me/events/{id}/accept", "accept_event", "write"),
    Route(("G29",), "POST", "/me/events/{id}/tentativelyAccept", "tentatively_accept_event", "write"),
    Route(("G30",), "POST", "/me/events/{id}/decline", "decline_event", "write"),
    Route(("G32",), "GET", "/drives/{drive-id}/items/{item-id}", "get_drive_item", "read"),
    Route(("G33", "G34"), "GET", "/drives/{drive-id}/items/{item-id}/content", "download_content", "download"),
    Route(("G35",), "GET", "/me/chats", "list_chats", "read"),
    Route(("G36",), "GET", "/chats/{chat-id}/messages", "list_chat_messages", "read"),
    Route(("G38",), "POST", "/chats/{chat-id}/messages", "post_chat_message", "write"),
    Route(("G39",), "GET", "/me/todo/lists", "list_todo_lists", "read"),
    Route(("G40",), "POST", "/me/todo/lists/{list-id}/tasks", "create_todo_task", "write"),
    Route(("G41",), "GET", "/me/planner/plans", "list_plans", "read"),
    Route(("G42",), "POST", "/planner/tasks", "create_planner_task", "write"),
    Route(("G51",), "POST", "/$batch", "batch", "read_post"),
]


def _compile(template: str) -> re.Pattern[str]:
    """/drives/{drive-id}/items/{item-id} matches with groups drive and item."""
    parts = re.split(r"\{([^}]+)\}", template)
    regex = "".join(re.escape(p) if i % 2 == 0 else f"(?P<{p.split('-')[0]}>[^/]+)" for i, p in enumerate(parts))
    return re.compile(f"^{regex}$", re.IGNORECASE)


_COMPILED = [(route, _compile(route.template)) for route in ROUTES]


def match_route(method: str, path: str) -> tuple[Route, dict[str, str]] | None:
    """The route for a method and a path without its query string, with the IDs in the path, or None."""
    for route, pattern in _COMPILED:
        found = pattern.match(path)
        if found and route.method == method.upper():
            return route, found.groupdict()
    return None
