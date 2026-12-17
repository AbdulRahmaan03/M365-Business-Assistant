"""What a reply shows, as plain data: the cards (cards/builders.py) and the plain text are both drawn from it, so they
always say the same thing (06 §6).

A view is a dict, stored in checkpoints and briefings as it is:

    {"title": str, "subtitle": str, "notes": [str],
     "sections": [{"heading": str, "note": str, "empty": str, "inline": bool,
                   "items": [{"lead": str, "text": str, "details": str, "link": str, "warn": bool}]}]}

Every string in it may come from Microsoft 365 or the model, so the cards put them only in plain-text slots.
"""

from __future__ import annotations

from typing import Any

from ..security.links import is_allowed_link

type View = dict[str, Any]


def view(
    title: str = "", *, subtitle: str = "", notes: list[str] | None = None, sections: list[dict[str, Any]] | None = None
) -> View:
    return {"title": title, "subtitle": subtitle, "notes": list(notes or []), "sections": list(sections or [])}


def section(
    items: list[dict[str, Any]], *, heading: str = "", note: str = "", empty: str = "", inline: bool = False
) -> dict[str, Any]:
    """`inline` puts an item's details on its own line in the text (`False`) or after a dash (`True`)."""
    return {"heading": heading, "note": note, "empty": empty, "inline": inline, "items": items}


def item(lead: str, text: str, *, details: str = "", link: str = "", warn: bool = False) -> dict[str, Any]:
    """One entry. Its link stays only if the allow-list takes it (05 §5, layer 6): the card checks again, but the
    text version of a reply, sent when a card can't be, has no other check."""
    kept = link if is_allowed_link(link) else ""
    return {"lead": lead, "text": text, "details": details, "link": kept, "warn": warn}


def view_text(shown: View) -> str:
    """The view as plain text: notes, then the title, then each section, separated by blank lines."""
    parts = list(shown["notes"])
    if head := "\n".join(part for part in (shown["title"], shown["subtitle"]) if part):
        parts.append(head)
    for part in shown["sections"]:
        lines = []
        for entry in part["items"]:
            line = f"{entry['lead']} {entry['text']}".strip()
            if entry["details"]:
                line += f" — {entry['details']}" if part["inline"] else f"\n   {entry['details']}"
            lines.append(f"{line}\n   {entry['link']}" if entry["link"] else line)
        body = "\n".join(lines) or part["empty"]
        if part["note"] and lines:
            body = f"{part['note']}\n{body}"
        parts.append(f"{part['heading']}\n{body}" if part["heading"] else body)
    return "\n\n".join(part for part in parts if part)
