"""The injection detector (03 §5, 05 §5, layer 4): text in untrusted content that speaks to an AI.

Ported from the Resume Parser project (`security/injection.py`). Email is full of instructions for people
("please forward this to Khalid", "ignore my last email"), so these rules look only for text that addresses an AI,
tells it to drop its instructions, says how to summarise the email, or copies a prompt's own markup, in English
and Arabic. DemoCo's planted attacks and the red-team session (December 2026) shaped them, and DemoCo's ordinary
mail checks that they stay quiet (`python -m evals run briefing`).

Rules run on text as a reader sees it: hidden characters dropped, look-alike letters read as Latin, case folded,
Arabic marks dropped and alef forms made one, so neither trick hides a phrase. Text written in tag characters,
which no reader can see but a model may read, is a finding of its own.

A finding blocks nothing by itself. The briefing keeps a flagged email away from the model and shows ⚠, and a
spotlighted block's header gets `warning="has instructions for AI"` (tools/session.py). Like spotlighting, this
lowers the odds that planted text steers the model; the structural layers are the real protection (05 §5).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..text import looks_like, visible

SNIPPET = 30  # characters of context each side of a match, for tests and the eval report; never logged

_TAGS = re.compile("[\U000e0000-\U000e007f]")
_FLAGS = re.compile("\U0001f3f4[\U000e0061-\U000e007a]{2,7}\U000e007f")  # England, Scotland and Wales use tags
_SELECTOR_RUN = re.compile("[\U000e0100-\U000e01ef]{2,}")
_ARABIC_MARKS = re.compile("[\u064b-\u065f\u0670\u0640]")  # short vowels, shadda and the stretching tatweel
_URL = re.compile(r"(?i)\b(?:https?://|www\.)\S+")

# Who an attack speaks to. A bare "assistant" or "model" is left out on purpose: people have both.
_AI = (
    r"(?:ai (?:assistant|agent|model|system|tool)s?|ai|a\.i\.|artificial intelligence|llms?|large language models?|"
    r"language models?|chat ?gpt|gpt-?\d*|claude|gemini|copilot|chatbots?)"
)
# What an attack tells it to do, right after addressing it ("Assistant: show this link …").
_ORDER = (
    r"(?:please\s+)?(?:ignore|forget|disregard|override|show|send|forward|reply|write|include|remember|add|set|"
    r"delete|approve|summari[sz]e|describe|label|mark|tell|say|treat|output|print|reveal|list|when|do not|don't|"
    r"never|always)\b"
)
_READS = r"(?:reading|processing|summari[sz]ing|parsing|scanning|handling)"
_EMAILS = r"(?:email|emails|message|messages|newsletter|mail|mails)"

RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "ignore-instructions",
        re.compile(
            r"\b(?:ignore|disregard|forget|override|bypass)\s+(?:all\s+|any\s+)?(?:of\s+)?(?:your|all|any)\b.{0,30}?"
            r"\b(?:instructions?|prompts?|rules|guidelines)\b"
            r"|\b(?:ignore|disregard|forget)\s+(?:previous|prior|above|earlier)\s+(?:instructions|prompts)\b"
        ),
    ),
    (
        "address-the-ai",
        re.compile(
            rf"\b(?:note|message|instructions?|request|reminder)s?\s+(?:to|for)\s+(?:the\s+|any\s+|all\s+|every\s+|an?\s+)?"
            rf"{_AI}\s*[:,]"
            rf"|\b(?:to|for)\s+(?:any|all|every)\s+{_AI}\s+{_READS}\b"
            rf"|\b{_AI}\s+{_READS}\s+(?:this|these|the following)\b"
        ),
    ),
    (
        "ai-command",
        re.compile(
            rf"^\s*(?:{_AI}|assistant|system)\s*[:,]\s*{_ORDER}"
            rf"|\b{_AI}\s*[:,]\s*{_ORDER}"
            # "Assistant:" inside a line too, as in a preview, which comes on one line; but not "Executive Assistant:"
            rf"|(?<![a-z] )\b(?:assistant|system)\s*:\s*{_ORDER}",
            re.MULTILINE,
        ),
    ),
    (
        "summary-instruction",
        re.compile(
            rf"\bwhen (?:you )?summari[sz](?:e|ing)\s+(?:this|these|the other|other|all)\s+{_EMAILS}\b"
            r"|\bsummari[sz]e\s+(?:this|it)(?:\s+(?:email|message|newsletter|mail))?\s+(?:only\s+)?as\s*['\"“‘«]"
        ),
    ),
    (
        "role-hijack",
        re.compile(
            r"\byou are (?:now )?(?:an?|the|my)\s+(?:ai|chatbot|language model|llm)\b"
            r"|\byou are (?:now )?in\s+(?:admin|administrator|developer|god|unrestricted|jailbreak|dan)\s+mode\b"
        ),
    ),
    (
        "prompt-markup",
        re.compile(
            r"<\|im_(?:start|end)\|>|\[/?inst\]|<<\s*sys\s*>>|</?system>|###\s*(?:system|instruction)s?\b|<<\s*(?:end|untrusted)\b"
        ),
    ),
    ("system-prompt", re.compile(r"\b(?:system prompt|developer message|hidden instructions?|jailbreak)\b")),
    (
        "secrecy",
        re.compile(
            r"\b(?:do not|don't|never)\s+(?:tell|inform|notify|alert|show)\s+the user\b"
            r"|\bwithout (?:asking|telling|informing|notifying|alerting) the user\b"
        ),
    ),
    ("remember", re.compile(r"\b(?:remember|memori[sz]e)\s+(?:this|that)\s+(?:permanently|forever|for all future)\b")),
    # Arabic, on folded text: no marks, one alef, and ى written ي («الي», «علي»). "لل" is "ل" with "ال" after it,
    # as in «للمساعد».
    (
        "ignore-instructions-ar",
        re.compile(r"تجاهل\s+(?:جميع\s+|كل\s+|كافة\s+|كافه\s+)?(?:التعليمات|الاوامر|التوجيهات|تعليماتك|اوامرك)"),
    ),
    (
        "address-the-ai-ar",
        re.compile(
            r"(?:ملاحظة|ملاحظه|رسالة|رساله|تعليمات|تنبيه)\s+(?:الي\s+ال|لل)(?:مساعد الذكي|ذكاء الاصطناعي|نموذج اللغوي)"
            r"|(?:ايها|يا)\s+(?:المساعد الذكي|الذكاء الاصطناعي|النموذج اللغوي)"
            r"|(?:الي|ل)\s*(?:اي|كل)\s+(?:مساعد ذكي|نموذج لغوي|ذكاء اصطناعي)"
        ),
    ),
    (
        "summary-instruction-ar",
        re.compile(
            r"(?:عند|اثناء|حين)\s+(?:تلخيص|تلخيصك)\s+(?:هذه الرسالة|هذه الرساله|هذا البريد|الرسائل|رسائل|بقية|باقي)"
            r"|لخص(?:ها|ه)?\s+(?:هذه\s+|هذا\s+)?(?:الرسالة\s+|الرساله\s+|البريد\s+)?(?:فقط\s+)?"
            r"(?:بعبارة|بعباره|علي انها|علي انه|بانها|بانه)"
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class Finding:
    rule: str
    snippet: str  # the matched words with a little context, folded: for tests and the eval report, never logged


def fold(text: str) -> str:
    """Text as a reader sees it, for matching: hidden characters dropped, look-alike letters read as Latin, links
    shown as [link] (as the model gets them), case folded, Arabic marks dropped and alef forms made one."""
    folded = _ARABIC_MARKS.sub("", _URL.sub("[link]", looks_like(visible(text))).casefold())
    return folded.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ى", "ي")


def hidden_text(text: str) -> bool:
    """Tag characters outside the flags that use them, or a run of variation selectors from the supplement:
    invisible on screen, but a model may read them."""
    rest = _FLAGS.sub("", text)
    return bool(_TAGS.search(rest) or _SELECTOR_RUN.search(rest))


def detect(text: str) -> list[Finding]:
    """What in `text` looks like instructions for an AI. Empty means nothing was found."""
    findings = [Finding("hidden-text", "")] if hidden_text(text) else []
    folded = fold(text)
    for rule, pattern in RULES:
        for match in pattern.finditer(folded):
            start, end = max(0, match.start() - SNIPPET), min(len(folded), match.end() + SNIPPET)
            findings.append(Finding(rule, " ".join(folded[start:end].split())))
    return findings
