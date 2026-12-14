"""Reply-language detection (06 §9)."""

from __future__ import annotations

import pytest

from m365_assistant.text import language_of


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
