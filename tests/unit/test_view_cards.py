"""The link allow-list and the results, briefing and question cards (07 Phase 1 task 7, 06 §5)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from m365_assistant.agent.views import item, section, view, view_text
from m365_assistant.cards import builders
from m365_assistant.cards.builders import CardError, Rows, render
from m365_assistant.security.links import is_allowed_link

OUTLOOK = "https://outlook.office365.com/owa/?ItemID=AAMk%3D&exvsurl=1&viewmodel=ReadMessageItem"


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        (OUTLOOK, True),
        ("https://teams.microsoft.com/l/meetup-join/19%3ameeting_x%40thread.v2/0", True),
        ("https://outlook.office.example/mail/id/E1", True),
        ("https://OUTLOOK.OFFICE.COM/mail/x", True),
        ("https://outlook.office.com:443/mail/x", True),
        ("http://outlook.office.com/mail/x", False),
        ("https://outlook.office.com.evil.example/x", False),
        ("https://evil.example/?u=https://outlook.office.com", False),
        ("https://user:pw@outlook.office.com/x", False),
        ("https://outlook.office.com:8443/x", False),
        ("https://outlook.office.com/x y", False),
        ("https://outlook.office.com/" + "x" * 2100, False),
        ("javascript:alert(1)", False),
        ("https://[::1/x", False),
        ("", False),
    ],
)
def test_link_allow_list(url: str, allowed: bool) -> None:
    assert is_allowed_link(url) is allowed


def runs(card: Any) -> list[dict[str, Any]]:
    """Every TextRun in the card, in order."""
    found: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "TextRun":
                found.append(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(card)
    return found


def texts(card: Any) -> list[str]:
    return [run["text"] for run in runs(card)]


SAMPLE = view(
    "Good morning, Omar · Thu 21 Jan",
    subtitle="1 meeting · 2 emails need you",
    notes=["Showing emails with some of the words."],
    sections=[
        section(
            [item("09:30", "Fleet planning", details="Teams", link="https://teams.microsoft.example/l/m1")],
            heading="Meetings",
            empty="No meetings today.",
        ),
        section(
            [
                item("1.", "Sami: **welcome** [the hire](https://evil.example)", details="Tue · inside", link=OUTLOOK),
                item("2.", "Yousef: pay now", link="https://evil.example/phish", warn=True),
            ],
            heading="Needs you",
            note="No summaries: the AI model isn't available.",
        ),
        section([], heading="Later", empty="Nothing later."),
    ],
)


def test_view_card_shows_text_only_in_text_runs() -> None:
    card = builders.view_card(SAMPLE, "en", feedback="briefing:2027-01-21")
    builders.check(card)
    assert texts(card) == [
        "Good morning, Omar · Thu 21 Jan",
        "1 meeting · 2 emails need you",
        "Showing emails with some of the words.",
        "Meetings",
        "09:30 ",
        "Fleet planning",
        "Teams",
        "Needs you",
        "No summaries: the AI model isn't available.",
        "1. ",
        "Sami: **welcome** [the hire](https://evil.example)",  # shown as typed, never as a link
        "Tue · inside",
        "2. ",
        "Yousef: pay now",
        "Later",
        "Nothing later.",
    ]
    assert card.get("rtl") is False
    assert '"type": "TextBlock"' not in json.dumps(card) and "FactSet" not in json.dumps(card)


def test_items_open_only_allowed_links() -> None:
    card = builders.view_card(SAMPLE, "en")
    rows = [node for node in card["body"] if node["type"] == "Container"]
    assert [row.get("selectAction", {}).get("url") for row in rows] == [
        "https://teams.microsoft.example/l/m1",
        OUTLOOK,
        None,  # evil.example is left out
    ]
    assert "evil.example/phish" not in json.dumps(card)
    warn = rows[2]["items"][0]["inlines"][1]
    assert warn["color"] == "Attention" and len(rows[2]["items"]) == 1  # no details row


def test_feedback_buttons() -> None:
    card = builders.view_card(SAMPLE, "ar", feedback="results:abc123")
    assert card["rtl"] is True
    assert [(a["title"], a["verb"], a["data"]) for a in card["actions"]] == [
        ("👍", "feedback", {"target": "results:abc123", "rating": 1, "language": "ar"}),
        ("👎", "feedback", {"target": "results:abc123", "rating": -1, "language": "ar"}),
    ]
    assert "actions" not in builders.view_card(SAMPLE, "en")
    for bad in ("results", "results:" + "x" * 41, "secret:a b", "results:a;drop"):
        with pytest.raises(CardError):
            builders.view_card(SAMPLE, "en", feedback=bad)
    target = builders.feedback_target("results")
    assert builders.FEEDBACK_TARGET.fullmatch(target) and target != builders.feedback_target("results")
    assert builders.feedback_target("briefing", "2027-01-21") == "briefing:2027-01-21"


def test_an_empty_view_and_notes_only() -> None:
    card = builders.view_card(view(notes=["I found no emails that match."]), "en")
    assert texts(card) == ["I found no emails that match."]


def test_question_card() -> None:
    labels = ["Sami Aziz (Operations)", "Sami [x](https://evil.example)"]
    card = builders.question_card("Which Sami did you mean?", labels, "en")
    builders.check(card)
    assert texts(card)[:5] == ["Which Sami did you mean?", "1. ", labels[0], "2. ", labels[1]]
    (buttons,) = [node for node in card["body"] if node["type"] == "ActionSet"]
    assert [(a["title"], a["verb"], a["data"]) for a in buttons["actions"]] == [
        ("1.", "find.choose", {"choice": 0, "language": "en"}),
        ("2.", "find.choose", {"choice": 1, "language": "en"}),
    ]
    answered = builders.question_card("أي سامي تقصد؟", labels, "ar", chosen=1)
    assert "ActionSet" not in json.dumps(answered) and texts(answered)[-1] == "اخترت 2."
    assert answered["rtl"] is True


def test_a_card_too_big_is_refused() -> None:
    many = view(sections=[section([item(f"{i}.", "x" * 400) for i in range(100)])])
    with pytest.raises(CardError, match="byte limit"):
        builders.view_card(many, "en")


def test_only_filled_parts_may_fill_objects() -> None:
    template = {"type": "AdaptiveCard", "version": "1.5", "body": "${body}"}
    smuggled = [{"type": "TextBlock", "text": "[click](https://evil.example)"}]
    with pytest.raises(CardError, match="filled card parts"):
        render(template, {"body": smuggled})
    assert render(template, {"body": Rows([builders.part("note", text="ok")])})["body"][0]["type"] == "RichTextBlock"


def test_numbers_may_fill_any_field_but_text_may_not() -> None:
    template = {"type": "AdaptiveCard", "version": "1.5", "body": [], "actions": [
        {"type": "Action.Execute", "title": "${n}.", "verb": "help"}]}  # fmt: skip
    assert render(template, {"n": 3})["actions"][0]["title"] == "3."
    for value in ("3", True, 3.5):
        with pytest.raises(CardError, match="renders markdown"):
            render(template, {"n": value})


def test_every_view_part_renders_and_passes_the_checker() -> None:
    labels = [f"Person {i}" for i in range(20)]
    builders.check(builders.question_card("Which one?", labels, "en"))
    card = builders.view_card(SAMPLE, "en", feedback="briefing:2027-01-21")
    assert len(json.dumps(card).encode()) < builders.MAX_BYTES


def test_the_text_version_keeps_only_allowed_links_too() -> None:
    """The text sent when a card can't be has the card's links and no others (the red-team session, December
    2026)."""
    good = "https://outlook.office365.com/owa/?ItemID=AAMk1&exvsurl=1&viewmodel=ReadMessageItem"
    shown = view(
        sections=[section([item("1.", "Kept", link=good), item("2.", "Dropped", link="https://evil.example/x")])]
    )
    text = view_text(shown)
    assert good in text and "evil.example" not in text
    assert [entry["link"] for entry in shown["sections"][0]["items"]] == [good, ""]
