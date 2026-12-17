"""Card builders: a template from templates/, filled with stored values and checked against the card rules (06 §5).

Templates mark values as ${name}. Values that came from a person or from Microsoft 365 may only fill plain-text
slots (a TextRun's text, an input's value) or button data, never a field that Teams renders as markdown, so they
can't add links, images or formatting. `render` enforces this, and `check` refuses anything outside the rules.
A whole number may fill any field, since it can't carry markdown.

Cards with lists (results, the briefing, a question's options) are built from parts in templates/view.json: each part
is filled with `render` on its own, and only `Rows` of filled parts may fill a placeholder that takes objects.
"""

from __future__ import annotations

import json
import re
import uuid
from functools import cache
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from m365_assistant.security.links import is_allowed_link
from m365_assistant.text import Language

TEMPLATES = Path(__file__).parent / "templates"
VERSION = "1.5"
MAX_ACTIONS = 4
MAX_BYTES = 28_000  # Teams' limit is about 28 KB per message, card included
MAX_TYPED_CHARS = 500  # the most text the Phase 0 test card shows back

ELEMENTS = frozenset(
    {"TextBlock", "RichTextBlock", "TextRun", "FactSet", "Container", "ColumnSet", "Column", "ActionSet", "Input.Text"}
)
ACTIONS = frozenset({"Action.Execute", "Action.OpenUrl"})
VERBS = frozenset({"help", "testCard.update", "testCard.finish", "signIn.check", "find.choose", "feedback"})
# Action.OpenUrl may only open an allow-listed https link (security/links.py) or the local sign-in page.
# The one non-https link: the sign-in page on this PC (04 §3), carrying only its one-time link code.
SIGN_IN_PATH = "/auth/login"
# Fields that load an image, which no card does (06 §5: no image is loaded from content).
IMAGE_FIELDS = frozenset({"backgroundImage", "iconUrl", "url"})
# Fields Teams displays, which render markdown unless they belong to a plain-text slot.
SHOWN_FIELDS = frozenset({"text", "title", "value", "label", "placeholder", "errorMessage", "fallbackText", "altText"})
PLAIN_SLOTS = frozenset({("TextRun", "text"), ("Input.Text", "value")})

_PLACEHOLDER = re.compile(r"\$\{([a-z_]+)\}")

type Card = dict[str, Any]


class CardError(ValueError):
    """A card breaks the card rules, or a template and its values don't match."""


class Rows(list[Any]):
    """Card parts that `render` already filled and checked: the only objects a placeholder may take."""


@cache
def _template(name: str) -> str:
    return (TEMPLATES / f"{name}.json").read_text(encoding="utf-8")


def fill(name: str, **values: Any) -> Card:
    """The named template, filled with `values` and checked."""
    return render(json.loads(_template(name)), values, name=name)


def render(template: Card, values: dict[str, Any], *, name: str = "card", whole: bool = True) -> Card:
    """Replace every ${placeholder}. A string that is only a placeholder takes the value as it is (any JSON type);
    inside a longer string the value is inserted as text. A missing or unused value is an error. A part of a card
    (`whole=False`) is checked when the card it joins is."""
    used: set[str] = set()

    def value(key: str, where: tuple[str, str], in_data: bool) -> Any:
        if key not in values:
            raise CardError(f"Template {name} needs a value for {key}.")
        found = values[key]
        number = isinstance(found, int) and not isinstance(found, bool)
        if not in_data and where[1] in SHOWN_FIELDS and where not in PLAIN_SLOTS and not number:
            raise CardError(f"Template {name}: ${{{key}}} is in {where[0]}.{where[1]}, which renders markdown.")
        if not in_data and isinstance(found, dict | list) and not isinstance(found, Rows):
            raise CardError(f"Template {name}: ${{{key}}} takes only filled card parts.")
        used.add(key)
        return found

    def walk(node: Any, where: tuple[str, str], in_data: bool) -> Any:
        if isinstance(node, str):
            whole = _PLACEHOLDER.fullmatch(node)
            if whole:
                return value(whole[1], where, in_data)
            return _PLACEHOLDER.sub(lambda match: str(value(match[1], where, in_data)), node)
        if isinstance(node, list):
            return [walk(item, where, in_data) for item in node]
        if isinstance(node, dict):
            kind = node.get("type", where[0])
            return {key: walk(item, (kind, key), in_data or key == "data") for key, item in node.items()}
        return node

    card = walk(template, ("AdaptiveCard", ""), False)
    if unused := set(values) - used:
        raise CardError(f"Template {name} has no placeholder for {', '.join(sorted(unused))}.")
    if whole:
        check(card)
    return card


def check(card: Card) -> None:
    """Refuse a card that breaks the card rules (06 §5)."""
    if card.get("type") != "AdaptiveCard" or card.get("version") != VERSION:
        raise CardError(f"A card must be an AdaptiveCard, version {VERSION}.")
    if len(card.get("actions", [])) > MAX_ACTIONS:
        raise CardError(f"A card has at most {MAX_ACTIONS} actions.")
    size = len(json.dumps(card, ensure_ascii=False).encode("utf-8"))
    if size > MAX_BYTES:
        raise CardError(f"The card is {size:,} bytes, over the {MAX_BYTES:,} byte limit.")
    for key in ("body", "actions"):
        for node in _objects(card.get(key, [])):
            _check_object(node)


def _objects(node: Any) -> list[dict[str, Any]]:
    """Every object in a card's body or actions, except button data, which is never displayed."""
    if isinstance(node, list):
        return [found for item in node for found in _objects(item)]
    if isinstance(node, dict):
        return [node] + [found for key, item in node.items() if key != "data" for found in _objects(item)]
    return []


def _check_object(node: dict[str, Any]) -> None:
    kind = node.get("type")
    if kind is None:  # facts, choices and other typeless parts
        return
    if kind not in ELEMENTS | ACTIONS:
        raise CardError(f"Cards may not use {kind}.")
    if kind == "Action.Execute" and node.get("verb") not in VERBS:
        raise CardError(f"Unknown verb {node.get('verb')!r}.")
    if kind == "Action.OpenUrl":
        url = str(node.get("url", ""))
        if not is_allowed_link(url) and not is_sign_in_url(url):
            raise CardError("Action.OpenUrl may only open an allow-listed https link.")
    elif image := IMAGE_FIELDS & node.keys():
        raise CardError(f"Cards may not load images ({', '.join(sorted(image))}).")


def is_sign_in_url(url: str) -> bool:
    """http://localhost:<port>/auth/login?link=<code>, and nothing else."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    query = parse_qs(parts.query, keep_blank_values=True)
    return (
        parts.scheme == "http"
        and parts.hostname == "localhost"
        and port is not None
        and parts.path == SIGN_IN_PATH
        and not parts.username
        and not parts.fragment
        and list(query) == ["link"]
        and len(query["link"]) == 1
    )


# -- the Phase 0 cards ------------------------------------------------------------------------------------------


def help_card(language: Language) -> Card:
    """What the assistant can do, with example requests (06 §8). Its language button swaps it in place."""
    return fill(f"help.{language}")


def test_card(typed: str = "", updates: int = 0) -> Card:
    """A card that updates in place, to rehearse the approval-card round trip (06 §4) in the Playground."""
    typed = typed[:MAX_TYPED_CHARS]
    return fill("test", shown=typed or "–", typed=typed, updates=updates, count=str(updates))


def test_card_done(updates: int) -> Card:
    """The finished test card: no buttons, so it can't be clicked twice, like a sent approval."""
    return fill("test-done", count=str(updates))


# -- sign-in (Phase 1) -------------------------------------------------------------------------------------------

SIGN_IN_INTRO = {
    "en": "I need you to sign in once on this PC to read your mail, calendar, files and chats. I only see what you "
    "can see.",
    "ar": "أحتاج أن تسجّل الدخول مرة واحدة على هذا الجهاز لأقرأ بريدك وتقويمك وملفاتك ومحادثاتك. لا أرى إلا ما "
    "يمكنك رؤيته.",
}
SIGN_IN_RETRY = {
    "en": "I can't see a sign-in yet. Select Sign in, finish in the browser, then select I've signed in.",
    "ar": "لا أرى تسجيل دخول بعد. اختر تسجيل الدخول، وأكمل في المتصفح، ثم اختر سجّلت الدخول.",
}


def sign_in_card(language: Language, url: str, *, retry: bool = False) -> Card:
    """The sign-in card (06 §6): a one-time link to the sign-in page on this PC, and a button to check."""
    if not is_sign_in_url(url):
        raise CardError("The sign-in card needs the local sign-in link.")
    intro = (SIGN_IN_RETRY if retry else SIGN_IN_INTRO)[language]
    return fill(f"signin.{language}", intro=intro, url=url)


def signed_in_card(language: Language, name: str) -> Card:
    """Replaces the sign-in card once the user is signed in. The name is shown as plain text."""
    return fill(f"signed-in.{language}", user_name=name[:200])


# -- the agent's replies (Phase 1 task 7) --------------------------------------------------------------------------

CHOOSE_HINT = {"en": "Choose a number, or reply with it.", "ar": "اختر رقمًا، أو اكتبه في ردك."}
CHOSEN = {"en": "You chose {number}.", "ar": "اخترت {number}."}
FEEDBACK_TARGET = re.compile(r"(briefing|results):[A-Za-z0-9-]{1,40}")


def part(key: str, **values: Any) -> Card:
    """One filled part from templates/view.json."""
    return render(json.loads(_template("view"))[key], values, name=f"view.{key}", whole=False)


def view_card(shown: dict[str, Any], language: Language, *, feedback: str | None = None) -> Card:
    """A results or briefing card from the agent's view (agent/views.py). Each item opens its source when its link
    is allow-listed; other links are left out. `feedback` adds the 👍/👎 buttons (FR-X2) for that target."""
    body = Rows()
    if shown.get("title"):
        body.append(part("title", text=shown["title"]))
    if shown.get("subtitle"):
        body.append(part("subtitle", text=shown["subtitle"]))
    body.extend(part("note", text=note) for note in shown.get("notes", []))
    for section in shown.get("sections", []):
        if section.get("heading"):
            body.append(part("heading", text=section["heading"]))
        items = section.get("items", [])
        if section.get("note") and items:
            body.append(part("note", text=section["note"]))
        if not items and section.get("empty"):
            body.append(part("empty", text=section["empty"]))
        body.extend(_item(entry) for entry in items)
    actions = Rows()
    if feedback is not None:
        if not FEEDBACK_TARGET.fullmatch(feedback):
            raise CardError("A feedback target is a kind and a short reference.")
        actions.extend(
            [
                part("feedback_up", target=feedback, language=language),
                part("feedback_down", target=feedback, language=language),
            ]
        )
    return _card(body, actions, language)


def question_card(heading: str, options: list[str], language: Language, *, chosen: int | None = None) -> Card:
    """A numbered question with a button per number. Once answered (`chosen`), the buttons go."""
    body = Rows([part("title", text=heading)])
    body.extend(_item({"lead": f"{n}.", "text": label}) for n, label in enumerate(options, start=1))
    if chosen is None:
        buttons = Rows(part("choice", number=n, choice=n - 1, language=language) for n in range(1, len(options) + 1))
        body.extend([part("choices", actions=buttons), part("note", text=CHOOSE_HINT[language])])
    else:
        body.append(part("note", text=CHOSEN[language].format(number=chosen + 1)))
    return _card(body, Rows(), language)


def feedback_target(kind: str, ref: str | None = None) -> str:
    """The briefing's date, or a random reference for a list of results: nothing about the content."""
    return f"{kind}:{ref or uuid.uuid4().hex[:12]}"


def _item(entry: dict[str, Any]) -> Card:
    details = entry.get("details", "")
    row = part(
        "item",
        lead=entry["lead"],
        text=entry["text"],
        details=details or "-",
        color="Attention" if entry.get("warn") else "Default",
    )
    if not details:
        row["items"] = row["items"][:1]
    link = entry.get("link", "")
    if link and is_allowed_link(link):
        row["selectAction"] = part("link", url=link)
    return row


def _card(body: Rows, actions: Rows, language: Language) -> Card:
    card = part("card", rtl=language == "ar", body=body, actions=actions)
    if not actions:
        del card["actions"]
    check(card)
    return card
