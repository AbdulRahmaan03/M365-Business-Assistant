"""A small subset of KQL (Keyword Query Language) for the mock's /search/query.

Supported: words (all must match), "exact phrases", OR, NOT or -word, prefix*, property:value restrictions and date
comparisons such as received>=2027-01-11. Matching ignores case, Arabic diacritics and letter variants, English
plurals and the Arabic article. A restriction on a property the entity doesn't have matches nothing, so a badly
built query shows up as "no results" in tests. Real Microsoft Search is smarter; this is enough to exercise the app.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, tzinfo

_AR_MARKS = re.compile("[ؐ-ًؚ-ٰٟۖ-ۭـ]")
_AR_FOLD = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي"})
_AR_ARTICLES = ("وال", "بال", "كال", "فال", "لل", "ال")
_WORD = re.compile(r"\w+")
_PART = re.compile(
    r'(?P<neg>-)?(?:(?P<prop>[A-Za-z]+)(?P<op>>=|<=|:|>|<|=)(?P<value>"[^"]*"|[^\s()"]+)'
    r'|"(?P<phrase>[^"]*)"|(?P<word>[^\s()"]+))'
)


def normalize(text: str) -> str:
    return _AR_MARKS.sub("", text.casefold()).translate(_AR_FOLD)


def stem(token: str) -> str:
    """Light stemming, applied to the query and the text alike: English plurals, -ed, -ing and a final e,
    and the Arabic definite article. "damaged" and "damage" both become "damag"."""
    if token.isascii():
        if len(token) > 4 and token.endswith("ies"):
            token = token[:-3] + "y"
        elif len(token) > 4 and token.endswith(("sses", "xes", "ches", "shes")):
            token = token[:-2]
        elif len(token) > 3 and token.endswith("s") and not token.endswith(("ss", "us", "is")):
            token = token[:-1]
        for suffix in ("ing", "ed"):
            if token.endswith(suffix) and len(token) - len(suffix) >= 3:
                token = token[: -len(suffix)]
                if token[-1] == token[-2] and token[-1] not in "lsz":  # shipped -> ship
                    token = token[:-1]
                break
        if len(token) > 3 and token.endswith("e"):
            token = token[:-1]
        return token
    for article in _AR_ARTICLES:
        if token.startswith(article) and len(token) - len(article) >= 2:
            return token[len(article) :]
    return token


def raw_tokens(text: str) -> list[str]:
    return _WORD.findall(normalize(text))


def tokens(text: str) -> list[str]:
    return [stem(token) for token in raw_tokens(text)]


@dataclass(frozen=True, slots=True)
class Term:
    value: str
    prop: str | None = None  # lower-case property name
    op: str = ":"
    negated: bool = False
    phrase: bool = False
    prefix: bool = False


@dataclass(frozen=True, slots=True)
class Query:
    alternatives: tuple[tuple[Term, ...], ...]  # OR of ANDs

    def is_empty(self) -> bool:
        return not any(self.alternatives)

    def highlights(self) -> set[str]:
        return {
            token
            for alternative in self.alternatives
            for term in alternative
            if not term.negated and term.op == ":"
            for token in tokens(term.value.rstrip("*"))
        }

    def matches(self, doc: Doc) -> bool:
        return any(all(doc.match(term) != term.negated for term in alt) for alt in self.alternatives if alt)


def parse(query: str) -> Query:
    alternatives: list[list[Term]] = [[]]
    negate_next = False
    for part in _PART.finditer(query):
        word = part.group("word")
        if word in {"AND", "OR", "NOT"}:
            if word == "OR":
                alternatives.append([])
            negate_next = word == "NOT"
            continue
        negated = bool(part.group("neg")) or negate_next
        negate_next = False
        if part.group("prop"):
            raw = part.group("value")
            value = raw.strip('"')
            term = Term(value, part.group("prop").lower(), part.group("op"), negated, raw.startswith('"'),
                        value.endswith("*"))  # fmt: skip
        elif part.group("phrase") is not None:
            term = Term(part.group("phrase"), negated=negated, phrase=True)
        else:
            term = Term(word, negated=negated, prefix=word.endswith("*"))
        alternatives[-1].append(term)
    return Query(tuple(tuple(alt) for alt in alternatives if alt))


@dataclass(slots=True)
class Doc:
    """One searchable item: free text plus named properties."""

    text: str
    fields: dict[str, str] = field(default_factory=dict)
    dates: dict[str, datetime] = field(default_factory=dict)
    tz: tzinfo = UTC  # for date comparisons, which use the user's calendar dates
    _cache: dict[str, tuple[list[str], list[str]]] = field(default_factory=dict)

    def match(self, term: Term) -> bool:
        if term.prop is None:
            return self._text_match(term, self.text)
        if term.prop in self.dates:
            return _compare(self.dates[term.prop].astimezone(self.tz).date(), term.op, term.value)
        if term.prop in self.fields and term.op == ":":
            return self._text_match(term, self.fields[term.prop])
        return False

    def _text_match(self, term: Term, text: str) -> bool:
        if text not in self._cache:
            self._cache[text] = (raw_tokens(text), tokens(text))
        raw, stemmed = self._cache[text]
        if term.prefix:
            needle = normalize(term.value.rstrip("*"))
            return bool(needle) and any(token.startswith(needle) for token in raw)
        wanted = tokens(term.value)
        if not wanted:
            return False
        if term.phrase or len(wanted) > 1:
            return f" {' '.join(wanted)} " in f" {' '.join(stemmed)} "
        return wanted[0] in stemmed


def _compare(actual: date, op: str, value: str) -> bool:
    try:
        wanted = date.fromisoformat(value[:10])
    except ValueError:
        return False
    return {
        ":": actual == wanted,
        "=": actual == wanted,
        ">": actual > wanted,
        ">=": actual >= wanted,
        "<": actual < wanted,
        "<=": actual <= wanted,
    }[op]


def summary(text: str, highlights: Iterable[str], *, words: int = 30) -> str:
    """A Graph-style hit summary: about `words` words around the first hit, with <c0>hits</c0> and <ddd/> gaps."""
    spans = list(_WORD.finditer(text))
    if not spans:
        return ""
    wanted = set(highlights)
    hits = {i for i, span in enumerate(spans) if stem(normalize(span.group())) in wanted}
    start = max(0, (min(hits) if hits else 0) - words // 3)
    end = min(len(spans), start + words)
    out = "<ddd/>" if start else ""
    cursor = spans[start].start()
    for index in range(start, end):
        span = spans[index]
        out += text[cursor : span.start()]
        out += f"<c0>{span.group()}</c0>" if index in hits else span.group()
        cursor = span.end()
    out = " ".join(out.split())
    return out + ("<ddd/>" if end < len(spans) else "")
