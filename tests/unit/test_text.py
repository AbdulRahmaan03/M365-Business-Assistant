"""Reply-language detection (06 §9), and reading text as a person sees it (05 §5)."""

from __future__ import annotations

import pytest

from m365_assistant.text import language_of, looks_like, visible


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("hello", "en"),
        ("مرحبا", "ar"),
        ("ابحث عن Gulf Retail Quarterly Business Review", "ar"),  # Arabic request, long English title
        ("Reply to أحمد about the shipment", "en"),
        ("Sarah قالت إن الشحنة تأخرت", "ar"),  # starts with a name, mostly Arabic
        ("PO-7781 متى وصل", "ar"),
        ("", "en"),
        ("123 !!", "en"),
    ],
)
def test_language_of(text: str, language: str) -> None:
    assert language_of(text) == language


def test_visible_drops_what_a_reader_cant_see() -> None:
    hidden = "a\u00adb\u200bc\u200fd\u202ee\u2066f\u2069g\u3164h\ufeffi" + "".join(chr(0xE0000 + ord(c)) for c in "pay")
    assert visible(hidden) == "abcdefghi"
    kept = "عمر \u2764\ufe0f \U0001f44d"  # Arabic, and emoji with their presentation selector
    assert visible(kept) == kept


@pytest.mark.parametrize(
    ("name", "seen"),
    [
        ("Y\u043eusef Darwish", "Yousef Darwish"),  # a Cyrillic o
        ("\u0391hmed", "Ahmed"),  # a Greek capital alpha
        ("\uff39ousef", "Yousef"),  # full width
        ("Yousef Darwish", "Yousef Darwish"),
        ("عمر حداد", "عمر حداد"),
    ],
)
def test_looks_like_reads_look_alike_letters_as_latin(name: str, seen: str) -> None:
    assert looks_like(name) == seen
