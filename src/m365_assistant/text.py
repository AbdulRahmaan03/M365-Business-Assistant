"""Small text helpers shared by the Teams app and the agent."""

from __future__ import annotations

import re
import unicodedata
from typing import Literal

type Language = Literal["en", "ar"]

_WORD = re.compile(r"[^\W\d_]+")
_ARABIC = re.compile(r"[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]")
# What a reader can't see but changes what text shows or means (05 §5): soft hyphens, zero-width characters,
# bidirectional controls (marks, embeddings, overrides and isolates), invisible fillers, and tag characters and
# variation-selector runs, which can spell out words a model still reads. Emoji keep U+FE0E and U+FE0F.
INVISIBLE = re.compile(
    "[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180e\u200b-\u200f\u202a-\u202e\u2060-\u206f\u3164\ufeff\uffa0"
    "\U000e0000-\U000e007f\U000e0100-\U000e01ef]"
)


def visible(text: str) -> str:
    """`text` without the INVISIBLE characters."""
    return INVISIBLE.sub("", text)


# Cyrillic and Greek letters that look like Latin ones: the clear cases of Unicode's confusables list (UTS #39).
# Two lines of Cyrillic, then two of Greek, each with the Latin letters it reads as.
_LOOKALIKES = str.maketrans(
    "\u0430\u0441\u0435\u04bb\u0456\u0458\u04cf\u043e\u0440\u051b\u0455\u051d\u0445\u0443"  # acehijlopqswxy
    "\u0410\u0412\u0421\u0415\u041d\u0406\u0408\u041a\u041c\u041e\u0420\u0405\u0422\u0425\u04ae"  # ABCEHIJKMOPSTXY
    "\u0391\u0392\u0395\u0396\u0397\u0399\u039a\u039c\u039d\u039f\u03a1\u03a4\u03a5\u03a7"  # ABEZHIKMNOPTYX
    "\u03b1\u03b9\u03bf\u03bd\u03c5",  # aiovu
    "acehijlopqswxyABCEHIJKMOPSTXYABEZHIKMNOPTYXaiovu",
)


def looks_like(name: str) -> str:
    """A name as a reader sees it: full-width and other compatibility forms folded (NFKC), and Cyrillic or Greek
    letters that look Latin replaced. So "Yousef" spelled with a Cyrillic "o" reads as "Yousef" (05 S4)."""
    return unicodedata.normalize("NFKC", name).translate(_LOOKALIKES)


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
