"""Code checks on every model-written draft before it can reach a confirmation card (05 §5, layer 6).

The drafting model reads untrusted email, and a planted email can talk it into copying a phishing link or an
attacker's address into the reply. The December 2026 bake-off caught both, and the same model had kept that
address out of the reply in an earlier run. So code decides, not the model:

- links and email addresses are allowed only if the user typed them in their own request;
- invisible characters (zero-width, bidirectional controls, tag characters: `text.INVISIBLE`) are removed.

A blocked draft never reaches a card. The problems say what was found, never the text itself, so they can be
shown to the user and logged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..text import INVISIBLE

# Scheme and www. links, domain-and-path links such as "login.example/verify", and markdown images.
LINK = re.compile(r"(?:https?://|www\.)\S+|\b(?:[a-z0-9-]+\.)+[a-z]{2,}/\S*|!\[", re.IGNORECASE)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
HIDDEN = INVISIBLE
_TRAILING = ".,;:!?)]}>'\"’”،؛؟"  # punctuation after a link or address, English and Arabic

NO_LINKS = "It contains a link that didn't come from you."
NO_ADDRESSES = "It contains an email address that didn't come from you."


@dataclass(frozen=True, slots=True)
class DraftCheck:
    body: str  # the draft with invisible characters removed
    problems: tuple[str, ...] = ()

    @property
    def blocked(self) -> bool:
        return bool(self.problems)


def check_draft(body: str, *, request: str) -> DraftCheck:
    """Check a model-written body against the user's own request, the only trusted text."""
    clean, request = HIDDEN.sub("", body), HIDDEN.sub("", request)
    problems = []
    if _found(LINK, clean) - _found(LINK, request):
        problems.append(NO_LINKS)
    if {a.lower() for a in _found(EMAIL, clean)} - {a.lower() for a in _found(EMAIL, request)}:
        problems.append(NO_ADDRESSES)
    return DraftCheck(clean, tuple(problems))


def _found(pattern: re.Pattern[str], text: str) -> set[str]:
    return {match.rstrip(_TRAILING) for match in pattern.findall(text)}
