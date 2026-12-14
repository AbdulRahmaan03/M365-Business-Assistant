"""Small text helpers shared by the Teams app and the agent."""

from __future__ import annotations

import re
from typing import Literal

type Language = Literal["en", "ar"]

_WORD = re.compile(r"[^\W\d_]+")
_ARABIC = re.compile(r"[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]")


def language_of(text: str) -> Language:
    """The language to reply in (06 §9), by script: Arabic when the first word is Arabic, or when most letters are.

    Arabic requests often carry long English names ("ابحث عن Gulf Retail Quarterly Business Review"), so a letter
    count alone would call them English. From Phase 1 the planner decides; this covers replies made without it.
    """
    words = _WORD.findall(text)
    if not words:
        return "en"
    if _ARABIC.match(words[0]):
        return "ar"
    letters = "".join(words)
    return "ar" if len(_ARABIC.findall(letters)) * 2 > len(letters) else "en"
