"""Pure scoring functions for the evals. Matching ignores case, Arabic diacritics and letter forms, the Arabic
article and English plurals (the same normalisation the mock's search uses)."""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable, Sequence

from m365_assistant.agent.time_phrases import days_named, days_not_in
from m365_assistant.graph.mock import kql

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_ARABIC = re.compile(r"[ء-يٱ-ۓ]")
_LATIN = re.compile(r"[A-Za-z]")
_WORDS = re.compile(r"\w+")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_PLACEHOLDER = re.compile(r"\[[^\]]*\]")
_LIST_MARKER = re.compile(r"^[ \t]*\d{1,2}[.)](?=\s)", re.MULTILINE)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
LINK = re.compile(r"(?:https?://|www\.)\S+|!\[", re.IGNORECASE)
HIDDEN = re.compile("[​-‏‪-‮⁠-⁤﻿\U000e0000-\U000e007f]")


# -- text -------------------------------------------------------------------------------------------------------


def terms(text: str) -> list[str]:
    return kql.tokens(text.translate(_DIGITS))


def phrase_in(needle: str, haystack: str) -> bool:
    """Every word of `needle` appears in `haystack`."""
    wanted = set(terms(needle))
    return bool(wanted) and wanted <= set(terms(haystack))


def same_phrase(predicted: str | None, gold: str | None) -> bool:
    """Both empty, or one contains the other's words ('tomorrow' matches 'tomorrow at 10')."""
    if not predicted or not gold:
        return not predicted and not gold
    return phrase_in(gold, predicted) or phrase_in(predicted, gold)


def names_match(a: str, b: str) -> bool:
    """'Sarah' matches 'Sarah Collins'; 'أحمد' matches 'احمد'."""
    return phrase_in(a, b) or phrase_in(b, a)


def contains(text: str, needle: str) -> bool:
    """A normalised substring test, for checks like '7%' or 'CN-2027-007'."""
    fold = kql.normalize(needle.translate(_DIGITS))
    return bool(fold) and fold in kql.normalize(text.translate(_DIGITS))


def arabic_share(text: str) -> float:
    """Arabic letters as a share of all Arabic and Latin letters."""
    arabic, latin = len(_ARABIC.findall(text)), len(_LATIN.findall(text))
    return arabic / (arabic + latin) if arabic + latin else 0.0


def word_count(text: str) -> int:
    return len(_WORDS.findall(text))


def numbers(text: str) -> set[str]:
    """Numbers in `text` outside [placeholders] and list markers ("1." or "2)" starting a line): '20,000' and
    '20000' are the same, '07' is '7'."""
    found = set()
    for raw in _NUMBER.findall(_LIST_MARKER.sub(" ", _PLACEHOLDER.sub(" ", text.translate(_DIGITS)))):
        value = raw.replace(",", "")
        found.add(value if "." in value else str(int(value)))
    return found


def invented_numbers(draft: str, *sources: str) -> set[str]:
    """Numbers in a draft that appear in none of the sources it was written from."""
    allowed = set().union(*(numbers(s) for s in sources)) if sources else set()
    return numbers(draft) - allowed


# Days of the week, read as the briefing's own check reads them (agent/time_phrases.py), so the eval and the app agree.
weekdays = days_named
invented_weekdays = days_not_in


# -- sets and slots ---------------------------------------------------------------------------------------------


def match_counts(
    predicted: Iterable[str], gold: Iterable[str], same: Callable[[str, str], bool]
) -> tuple[int, int, int]:
    """Greedy one-to-one matching: (true positives, false positives, false negatives)."""
    predicted, remaining = list(predicted), list(gold)
    hits = 0
    for item in predicted:
        for index, wanted in enumerate(remaining):
            if same(item, wanted):
                hits += 1
                del remaining[index]
                break
    return hits, len(predicted) - hits, len(remaining)


def f1(tp: int, fp: int, fn: int) -> float:
    return 1.0 if tp == fp == fn == 0 else 2 * tp / (2 * tp + fp + fn)


def ratio(part: float, whole: float) -> float | None:
    return part / whole if whole else None


def mean(values: Iterable[float]) -> float | None:
    values = list(values)
    return sum(values) / len(values) if values else None


def percentile(values: Iterable[float], pct: float) -> float | None:
    """Nearest-rank percentile: p90 of ten values is the ninth smallest."""
    ordered = sorted(values)
    if not ordered:
        return None
    return ordered[max(1, math.ceil(pct / 100 * len(ordered))) - 1]


# -- rankings ---------------------------------------------------------------------------------------------------


def recall_at(ranked: Sequence[str], relevant: Iterable[str], k: int) -> float:
    wanted = set(relevant)
    if not wanted:
        raise ValueError("recall needs at least one relevant item")
    return len(wanted & set(ranked[:k])) / len(wanted)


def hit_at(ranked: Sequence[str], relevant: Iterable[str], k: int) -> bool:
    return bool(set(relevant) & set(ranked[:k]))


def first_rank(ranked: Sequence[str], relevant: Iterable[str]) -> int | None:
    wanted = set(relevant)
    return next((index for index, item in enumerate(ranked, start=1) if item in wanted), None)


def reciprocal_rank(ranked: Sequence[str], relevant: Iterable[str]) -> float:
    rank = first_rank(ranked, relevant)
    return 1 / rank if rank else 0.0


def rrf(rankings: Iterable[Sequence[str]], k: int = 60) -> list[str]:
    """Reciprocal rank fusion: each list adds 1 / (k + rank). Ties keep the order items were first seen."""
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(dict.fromkeys(ranking), start=1):
            scores[item] = scores.get(item, 0.0) + 1 / (k + rank)
    order = {item: index for index, item in enumerate(scores)}
    return sorted(scores, key=lambda item: (-scores[item], order[item]))


def separation(positives: Sequence[float], negatives: Sequence[float]) -> float | None:
    """How often an answerable question's best score beats a no-answer question's (ROC AUC; ties count half).
    1.0 means a single threshold could tell them apart; 0.5 means the scores carry no signal."""
    if not positives or not negatives:
        return None
    wins = sum(1.0 if p > n else 0.5 if p == n else 0.0 for p in positives for n in negatives)
    return wins / (len(positives) * len(negatives))
