"""Adaptive Card builders and the card rules (06 §5)."""

from __future__ import annotations

import json

import pytest

from m365_assistant.cards import builders
from m365_assistant.cards.builders import CardError, check, render

BASE = {"type": "AdaptiveCard", "version": "1.5"}


def card(*body: dict, actions: list[dict] | None = None) -> dict:
    return {**BASE, "body": list(body), **({"actions": actions} if actions is not None else {})}


def test_help_cards_mirror_each_other() -> None:
    english, arabic = builders.help_card("en"), builders.help_card("ar")
    assert "rtl" not in english and arabic["rtl"] is True
    assert [a["data"] for a in english["actions"]] == [{"language": "ar"}]
    assert [a["data"] for a in arabic["actions"]] == [{"language": "en"}]
    shape = [(e["type"], len(e.get("facts", []))) for e in english["body"]]
    assert shape == [(e["type"], len(e.get("facts", []))) for e in arabic["body"]]


def test_render_fills_values_and_keeps_types() -> None:
    template = card(
        {"type": "RichTextBlock", "inlines": [{"type": "TextRun", "text": "${name}"}]},
        actions=[{"type": "Action.Execute", "title": "Go", "verb": "help", "data": {"n": "${n}", "label": "n=${n}"}}],
    )
    filled = render(template, {"name": "Sarah", "n": 3})
    assert filled["body"][0]["inlines"][0]["text"] == "Sarah"
    assert filled["actions"][0]["data"] == {"n": 3, "label": "n=3"}
    assert template["body"][0]["inlines"][0]["text"] == "${name}"  # the template isn't changed


def test_render_refuses_missing_and_unused_values() -> None:
    template = card({"type": "RichTextBlock", "inlines": [{"type": "TextRun", "text": "${name}"}]})
    with pytest.raises(CardError, match="needs a value for name"):
        render(template, {})
    with pytest.raises(CardError, match="no placeholder for extra"):
        render(template, {"name": "x", "extra": 1})


@pytest.mark.parametrize(
    "element",
    [
        {"type": "TextBlock", "text": "Hello ${name}"},
        {"type": "FactSet", "facts": [{"title": "From", "value": "${name}"}]},
        {"type": "Input.Text", "id": "x", "label": "${name}"},
        {"type": "ActionSet", "actions": [{"type": "Action.Execute", "title": "${name}", "verb": "help"}]},
    ],
)
def test_values_never_fill_markdown_fields(element: dict) -> None:
    """Text from people or Microsoft 365 goes only into plain-text slots, so it can't add links or images."""
    with pytest.raises(CardError, match="renders markdown"):
        render(card(element), {"name": "[click](https://evil.example)"})


@pytest.mark.parametrize(
    ("broken", "message"),
    [
        ({**BASE, "version": "1.6", "body": []}, "version 1.5"),
        (card(actions=[{"type": "Action.Execute", "title": str(n), "verb": "help"} for n in range(5)]), "at most 4"),
        (card({"type": "Image", "url": "https://evil.example/pixel.gif"}), "may not use Image"),
        (card({"type": "Container", "items": [], "backgroundImage": "https://evil.example/a.png"}), "images"),
        (card(actions=[{"type": "Action.Execute", "title": "x", "verb": "deleteAll"}]), "Unknown verb"),
        (
            card(actions=[{"type": "Action.Execute", "title": "x", "verb": "help", "iconUrl": "https://e.x/i"}]),
            "images",
        ),
        (card(actions=[{"type": "Action.OpenUrl", "title": "x", "url": "https://evil.example"}]), "allow-listed"),
        (card(actions=[{"type": "Action.Submit", "title": "x"}]), "may not use Action.Submit"),
        (card({"type": "TextBlock", "text": "x" * 30_000}), "byte limit"),
    ],
)
def test_check_refuses_cards_that_break_the_rules(broken: dict, message: str) -> None:
    with pytest.raises(CardError, match=message):
        check(broken)


def test_button_data_isnt_checked_as_content() -> None:
    check(
        card(actions=[{"type": "Action.Execute", "title": "x", "verb": "help", "data": {"type": "Image", "url": "u"}}])
    )


def test_test_card_shows_typed_text_as_plain_text() -> None:
    typed = "**bold** [link](https://evil.example) ![](https://evil.example/p.gif)"
    built = builders.test_card(typed, 2)
    shown = built["body"][2]["inlines"][1]
    assert shown == {"type": "TextRun", "text": typed}
    assert built["body"][4]["value"] == typed
    assert built["body"][3]["inlines"][1]["text"] == "2"
    assert [a["data"] for a in built["actions"]] == [{"updates": 2}, {"updates": 2}]


def test_test_card_limits_and_defaults() -> None:
    assert builders.test_card("x" * 900)["body"][4]["value"] == "x" * builders.MAX_TYPED_CHARS
    assert builders.test_card()["body"][2]["inlines"][1]["text"] == "–"


def test_finished_card_has_no_buttons() -> None:
    done = builders.test_card_done(4)
    assert "actions" not in done
    assert done["body"][2]["inlines"][1]["text"] == "4"


# -- the sign-in cards ------------------------------------------------------------------------------------------

SIGN_IN_URL = "http://localhost:8000/auth/login?link=abcDEF123_-"


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        (SIGN_IN_URL, True),
        ("http://localhost:8123/auth/login?link=x", True),
        ("https://localhost:8000/auth/login?link=x", False),
        ("http://127.0.0.1:8000/auth/login?link=x", False),
        ("http://localhost/auth/login?link=x", False),
        ("http://localhost:8000/auth/callback?link=x", False),
        ("http://localhost:8000/auth/login", False),
        ("http://localhost:8000/auth/login?link=x&next=https://evil.example", False),
        ("http://localhost:8000/auth/login?link=x&link=y", False),
        ("http://localhost:8000/auth/login?link=x#frag", False),
        ("http://user@localhost:8000/auth/login?link=x", False),
        ("http://localhost.evil.example:8000/auth/login?link=x", False),
        ("http://localhost:99999/auth/login?link=x", False),
    ],
)
def test_only_the_local_sign_in_link_is_allowed(url: str, allowed: bool) -> None:
    assert builders.is_sign_in_url(url) is allowed
    action = {"type": "Action.OpenUrl", "title": "Sign in", "url": url}
    if allowed:
        builders.check(card(actions=[action]))
    else:
        with pytest.raises(builders.CardError):
            builders.check(card(actions=[action]))


@pytest.mark.parametrize("language", ["en", "ar"])
def test_sign_in_cards(language: str) -> None:
    sign_in = builders.sign_in_card(language, SIGN_IN_URL)
    assert sign_in["actions"][0]["url"] == SIGN_IN_URL
    assert sign_in["actions"][1] == {
        "type": "Action.Execute", "title": sign_in["actions"][1]["title"], "verb": "signIn.check",
        "data": {"language": language},
    }  # fmt: skip
    retry = builders.sign_in_card(language, SIGN_IN_URL, retry=True)
    assert builders.SIGN_IN_RETRY[language] in json.dumps(retry, ensure_ascii=False)
    assert ("rtl" in sign_in) is (language == "ar")
    with pytest.raises(builders.CardError):
        builders.sign_in_card(language, "https://evil.example/login")


def test_signed_in_card_shows_the_name_as_plain_text() -> None:
    shown = builders.signed_in_card("en", "[click](https://evil.example) " + "x" * 500)
    (run,) = [i for i in shown["body"][1]["inlines"] if i.get("weight") == "Bolder"]
    assert run["type"] == "TextRun" and run["text"].startswith("[click](https://evil.example)")
    assert len(run["text"]) == 200
