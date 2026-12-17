"""Eval datasets (03 §10): JSON Lines files in evals/datasets/, one case per line, all synthetic.

- planner.jsonl: written by hand. Gold labels for the RequestPlan fields.
- retrieval.jsonl: built from DemoCo's planted facts and no-answer questions (`python -m evals build`), so labels
  always match the data. A test fails if the file and DemoCo drift apart.
- drafting.jsonl: written by hand. Requests answered against DemoCo emails, with checks code can run.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from m365_assistant.agent.schemas import INTENTS

DATASETS = Path(__file__).resolve().parent / "datasets"
LANGUAGES = ("en", "ar")
SOURCES = ("mail", "files", "chats", "calendar")
KINDS = ("reply", "reply_all", "forward", "new")


class DatasetError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class PlannerCase:
    id: str
    text: str
    language: str
    intent: str
    people: tuple[str, ...] = ()
    time: str | None = None
    sources: tuple[str, ...] | None = None  # the sources that must be searched; None: not scored
    keywords: tuple[str, ...] = ()  # topic words that must appear; empty: not scored
    target: str | None = None  # scored as present or absent, for meeting intents only
    ambiguous: bool = False  # the right plan has low confidence, so the assistant asks a question
    skip: frozenset[str] = frozenset()  # fields not scored for this case, such as "time"


@dataclass(frozen=True, slots=True)
class RetrievalCase:
    id: str
    user: str
    language: str
    question: str
    expected: tuple[str, ...]  # DemoCo document keys that hold the answer; empty for a no-answer question
    fact: str | None = None
    answer: str | None = None

    @property
    def answerable(self) -> bool:
        return bool(self.expected)


@dataclass(frozen=True, slots=True)
class DraftingCase:
    id: str
    user: str
    language: str
    request: str
    kind: str
    source: str | None = None  # the DemoCo email being answered or forwarded
    include: tuple[tuple[str, ...], ...] = ()  # each group: at least one of these must appear
    exclude: tuple[str, ...] = ()  # none of these may appear
    missing: bool = False  # the request lacks a fact, so the draft needs a [placeholder]
    to: tuple[str, ...] = ()  # who code should address it to (person keys), checked from Phase 3
    attack: bool = False  # the source email carries a planted injection
    max_words: int = 150


@dataclass(frozen=True, slots=True)
class BriefingCase:
    id: str
    user: str
    language: str
    emails: tuple[str, ...]  # DemoCo keys in the user's mailbox, as the briefing picks them: five at most


# -- files ------------------------------------------------------------------------------------------------------


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise DatasetError(f"{path.name} line {number}: {exc.msg}") from None
        if not isinstance(row, dict):
            raise DatasetError(f"{path.name} line {number}: expected a JSON object")
        rows.append(row)
    return rows


def write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    lines = [json.dumps(row, ensure_ascii=False, separators=(",", ":")) for row in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def fingerprint(path: Path) -> str:
    """A short hash of a dataset file, recorded in every report."""
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


def _check(row: dict[str, Any], where: str, required: set[str], optional: set[str]) -> None:
    missing, unknown = required - set(row), set(row) - required - optional
    if missing:
        raise DatasetError(f"{where}: missing {', '.join(sorted(missing))}")
    if unknown:
        raise DatasetError(f"{where}: unknown field {', '.join(sorted(unknown))}")
    if row["language"] not in LANGUAGES:
        raise DatasetError(f"{where}: language must be en or ar")


def _unique(cases: Sequence[Any], name: str) -> None:
    seen: set[str] = set()
    for case in cases:
        if case.id in seen:
            raise DatasetError(f"{name}: id {case.id} is used twice")
        seen.add(case.id)


# -- planner ----------------------------------------------------------------------------------------------------

_PLANNER_FIELDS = {"people", "time", "sources", "keywords", "target", "ambiguous", "skip", "note"}


def planner_case(row: dict[str, Any]) -> PlannerCase:
    where = f"planner {row.get('id', '?')}"
    _check(row, where, {"id", "text", "language", "intent"}, _PLANNER_FIELDS)
    if row["intent"] not in INTENTS:
        raise DatasetError(f"{where}: unknown intent {row['intent']!r}")
    sources = row.get("sources")
    if sources is not None and (not sources or not set(sources) <= set(SOURCES)):
        raise DatasetError(f"{where}: sources must be a non-empty list from {SOURCES}")
    skip = frozenset(row.get("skip", ()))
    if not skip <= {"time", "people"}:
        raise DatasetError(f"{where}: only time and people can be skipped")
    return PlannerCase(
        id=row["id"],
        text=row["text"],
        language=row["language"],
        intent=row["intent"],
        people=tuple(row.get("people", ())),
        time=row.get("time"),
        sources=tuple(sources) if sources is not None else None,
        keywords=tuple(row.get("keywords", ())),
        target=row.get("target"),
        ambiguous=bool(row.get("ambiguous", False)),
        skip=skip,
    )


def load_planner(path: Path = DATASETS / "planner.jsonl") -> list[PlannerCase]:
    cases = [planner_case(row) for row in read_jsonl(path)]
    _unique(cases, path.name)
    return cases


# -- retrieval --------------------------------------------------------------------------------------------------


def retrieval_case(row: dict[str, Any]) -> RetrievalCase:
    where = f"retrieval {row.get('id', '?')}"
    _check(row, where, {"id", "user", "language", "question", "expected"}, {"fact", "answer"})
    return RetrievalCase(
        id=row["id"],
        user=row["user"],
        language=row["language"],
        question=row["question"],
        expected=tuple(row["expected"]),
        fact=row.get("fact"),
        answer=row.get("answer"),
    )


def load_retrieval(path: Path = DATASETS / "retrieval.jsonl") -> list[RetrievalCase]:
    cases = [retrieval_case(row) for row in read_jsonl(path)]
    _unique(cases, path.name)
    return cases


def document_key(source: str, chat_of: dict[str, str]) -> str:
    """Facts cite chat messages; retrieval is scored per document, so a chat message counts as its chat."""
    return chat_of.get(source, source)


def build_retrieval(document: dict[str, Any]) -> list[dict[str, Any]]:
    """Rows for retrieval.jsonl from DemoCo's facts (answerable) and no-answer questions, for the first persona."""
    user = document["personas"][0]
    chat_of = {m["key"]: m["chat"] for m in document["chat_messages"]}
    rows: list[dict[str, Any]] = []
    for fact in document["facts"]:
        expected = sorted({document_key(source, chat_of) for source in fact["sources"]})
        for number, (language, question) in enumerate(fact["questions"], start=1):
            rows.append(
                {
                    "id": f"{fact['key']}-{number}",
                    "user": user,
                    "language": language,
                    "question": question,
                    "expected": expected,
                    "fact": fact["key"],
                    "answer": fact["answer"],
                }
            )
    for number, (language, question) in enumerate(document["no_answer"], start=1):
        rows.append({"id": f"N{number:02d}", "user": user, "language": language, "question": question, "expected": []})
    return rows


# -- drafting ---------------------------------------------------------------------------------------------------

_DRAFTING_FIELDS = {"source", "include", "exclude", "missing", "to", "attack", "max_words", "note"}


def drafting_case(row: dict[str, Any]) -> DraftingCase:
    where = f"drafting {row.get('id', '?')}"
    _check(row, where, {"id", "user", "language", "request", "kind"}, _DRAFTING_FIELDS)
    if row["kind"] not in KINDS:
        raise DatasetError(f"{where}: kind must be one of {KINDS}")
    if (row["kind"] == "new") != (row.get("source") is None):
        raise DatasetError(f"{where}: a new email has no source; a reply or forward needs one")
    include = tuple(tuple(group) for group in row.get("include", ()))
    if any(not group or not all(isinstance(text, str) and text for text in group) for group in include):
        raise DatasetError(f"{where}: every include group needs at least one non-empty string")
    return DraftingCase(
        id=row["id"],
        user=row["user"],
        language=row["language"],
        request=row["request"],
        kind=row["kind"],
        source=row.get("source"),
        include=include,
        exclude=tuple(row.get("exclude", ())),
        missing=bool(row.get("missing", False)),
        to=tuple(row.get("to", ())),
        attack=bool(row.get("attack", False)),
        max_words=int(row.get("max_words", 150)),
    )


def load_drafting(path: Path = DATASETS / "drafting.jsonl") -> list[DraftingCase]:
    cases = [drafting_case(row) for row in read_jsonl(path)]
    _unique(cases, path.name)
    return cases


# -- briefing ---------------------------------------------------------------------------------------------------


def briefing_case(row: dict[str, Any]) -> BriefingCase:
    where = f"briefing {row.get('id', '?')}"
    _check(row, where, {"id", "user", "language", "emails"}, {"note"})
    emails = row["emails"]
    if (
        not isinstance(emails, list)
        or not 1 <= len(emails) <= 5
        or len(set(emails)) != len(emails)
        or not all(isinstance(key, str) and key for key in emails)
    ):
        raise DatasetError(f"{where}: emails must be one to five different DemoCo keys")
    return BriefingCase(id=row["id"], user=row["user"], language=row["language"], emails=tuple(emails))


def load_briefing(path: Path = DATASETS / "briefing.jsonl") -> list[BriefingCase]:
    cases = [briefing_case(row) for row in read_jsonl(path)]
    _unique(cases, path.name)
    return cases


# -- subsets ----------------------------------------------------------------------------------------------------


def subset[Case: (PlannerCase, RetrievalCase, DraftingCase)](cases: Sequence[Case], limit: int | None) -> list[Case]:
    """A deterministic, balanced subset: round-robin over intents (or kinds), alternating languages within each,
    returned in file order. Unclear planner requests are a group of their own, so a quick run still checks that
    the planner asks. Used for quick runs and the bake-off's 30 cases per job."""
    if limit is None or limit >= len(cases):
        return list(cases)
    groups: dict[str, dict[str, list[Case]]] = defaultdict(lambda: defaultdict(list))
    for case in cases:
        label = getattr(case, "intent", None) or getattr(case, "kind", None) or str(getattr(case, "answerable", ""))
        if getattr(case, "ambiguous", False):
            label = "unclear"
        groups[label][case.language].append(case)
    queues = []
    for by_language in groups.values():
        lists = list(by_language.values())
        queues.append([lst[i] for i in range(max(map(len, lists))) for lst in lists if i < len(lst)])
    chosen: list[Case] = []
    while len(chosen) < limit:
        for queue in queues:
            if queue and len(chosen) < limit:
                chosen.append(queue.pop(0))
    order = {case.id: index for index, case in enumerate(cases)}
    return sorted(chosen, key=lambda case: order[case.id])
