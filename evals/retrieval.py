"""Retrieval eval (03 §6, §10): recall@10 and MRR on DemoCo's planted facts, plus 20 no-answer questions.

Three retrievers, each over only what the user can open:

- search: Graph Search through the mock, one request per source, with the question's content words OR'd together
  and the four result lists fused with RRF. No model involved.
- dense: the embedding model over every passage the user can open. A document scores its best passage.
- hybrid: the Phase 2 shape (03 §6). Only documents the searches returned, ranked by RRF of search rank and
  dense rank.

Phase 2 swaps the question's words for the planner's keywords and adds Postgres full-text ranking. The no-answer
questions don't score recall; they show whether the best dense score separates answerable from unanswerable.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

from m365_assistant.graph import Json, UserContext
from m365_assistant.graph.mock import MockGraph, kql
from m365_assistant.graph.mock.base import to_text

from . import metrics
from .datasets import LANGUAGES, RetrievalCase

K = 10
GATES = {"recall_at_10": 0.85}
# Per source, as in 03 §6 step 2: up to 25 mail, 10 meeting, 25 chat and 25 file hits.
SEARCHES: tuple[tuple[str, tuple[str, ...], int], ...] = (
    ("mail", ("message",), 25),
    ("calendar", ("event",), 10),
    ("chats", ("chatMessage",), 25),
    ("files", ("driveItem", "listItem"), 25),
)
PASSAGE_WORDS, OVERLAP_WORDS = 300, 40  # about 400 tokens with a 50-token overlap (03 §6 step 6)
CHAT_WINDOW, CHAT_OVERLAP = 15, 3
# Query and passage prefixes from each embedding model's card. Models not listed get none.
PREFIXES = {
    "nomic-embed-text": ("search_query: ", "search_document: "),
    "embeddinggemma": ("task: search result | query: ", "title: none | text: "),
    "qwen3-embedding": (
        "Instruct: Given a question, find the email, file, chat or meeting passage that answers it\nQuery: ",
        "",
    ),
}
_STOP_EN = (
    "a about after all am an and any are as at be been before by can could did do does find for from get give had "
    "has have how i i'm in is it its last latest me my new next of on or our out show so tell than that the their "
    "them there these they this to up us was we were what when where which who why will with would you your"
)
_STOP_AR = (
    "ابحث أرني أين إلى الى التي الذي ذلك عن على في كم كيف لدي لم لماذا لنا ما ماذا متى مع من هذا هذه هل هو هي "
    "و يا آخر أي حول حسب قبل بعد بين أن إن كان"
)
STOP = frozenset(kql.normalize(word) for word in (_STOP_EN + " " + _STOP_AR).split())
_QUERY_WORD = re.compile(r"[\w][\w\-./]*")

Embed = Callable[[list[str]], Awaitable[list[list[float]]]]


@dataclass(frozen=True, slots=True)
class Document:
    key: str  # DemoCo key: a mail, file or event key, or a chat's key
    source: str  # mail, files, chats or calendar
    title: str
    passages: tuple[str, ...]


@dataclass(slots=True)
class CaseResult:
    case: RetrievalCase
    rankings: dict[str, list[str]]  # retriever -> document keys, best first
    best_dense: float | None = None
    leaks: list[str] = field(default_factory=list)  # retrieved documents the user can't open (must stay empty)


# -- what the user can open -------------------------------------------------------------------------------------


def _when(graph: MockGraph, moment: datetime) -> str:
    return f"{moment.astimezone(graph.local_zone):%a %d %b %Y %H:%M}"


def windows(words: Sequence[str], size: int, overlap: int) -> list[list[str]]:
    if len(words) <= size:
        return [list(words)]
    step = size - overlap
    return [list(words[start : start + size]) for start in range(0, len(words) - overlap, step)]


def _passages(text: str) -> tuple[str, ...]:
    return tuple(" ".join(chunk) for chunk in windows(text.split(), PASSAGE_WORDS, OVERLAP_WORDS))


def user_documents(graph: MockGraph, user: str) -> dict[str, Document]:
    """Every DemoCo document `user` can open, as passages, keyed by DemoCo key. Built from the mock's state with
    the mock's own access rules, because the 04 matrix has no 'list every file' call."""
    docs: dict[str, Document] = {}
    for message in graph.mailboxes[user].values():
        if message.source is None or message.is_draft:
            continue
        body = message.body if message.body_type == "text" else to_text(message.body)
        files = ", ".join(a.name for a in message.attachments)
        text = (
            f"Email from {message.sender[0]}, {_when(graph, message.received)}. Subject: {message.subject}\n{body}"
            + (f"\nAttachments: {files}" if files else "")
        )
        docs[message.source] = Document(message.source, "mail", message.subject, _passages(text))
    for item in graph.files.values():
        if not graph.can_read_file(user, item):
            continue
        parts = [item.name, item.text]
        parts += [" | ".join(str(cell) for cell in row if cell is not None) for row in item.rows]
        parts += [f"{title}: {'; '.join(points)}" for title, points in item.slides]
        docs[item.source] = Document(item.source, "files", item.name, _passages("\n".join(p for p in parts if p)))
    for meeting in graph.meetings.values():
        if meeting.source is None or not graph.role(meeting, user):
            continue
        instance = graph.master(meeting) if meeting.weekly_until else graph.occurrences(meeting)[0]
        if not graph.visible(instance, user):
            continue
        body = meeting.body if meeting.body_type == "text" else to_text(meeting.body)
        attendees = ", ".join(a.name for a in meeting.attendees)
        text = (
            f"Meeting: {meeting.subject}. {_when(graph, meeting.start)}"
            + (", every week" if meeting.weekly_until else "")
            + f". Location: {meeting.location}. Organiser: {meeting.organizer[0]}. Attendees: {attendees}\n{body}"
        )
        docs[meeting.source] = Document(meeting.source, "calendar", meeting.subject, _passages(text))
    for chat in graph.chats.values():
        if chat.source is None or user not in chat.members:
            continue
        others = [graph.person(member).name for member in chat.members if member != user]
        title = chat.topic or "Chat with " + ", ".join(others)
        lines = [
            f"{graph.person(post.sender).name}, {_when(graph, post.created)}: {graph.post_text(post)}"
            for post in sorted(chat.posts, key=lambda p: p.created)
        ]
        passages = tuple(
            f"{title}\n" + "\n".join(window) for window in windows(lines, CHAT_WINDOW, CHAT_OVERLAP) if window
        )
        if passages:
            docs[chat.source] = Document(chat.source, "chats", title, passages)
    return docs


# -- search -----------------------------------------------------------------------------------------------------


def query_words(question: str) -> list[str]:
    """The question's content words: no stop words, no duplicates (after normalising)."""
    seen: dict[str, str] = {}
    for word in _QUERY_WORD.findall(question):
        word = word.strip(".-/")
        fold = kql.normalize(word)
        if not fold or fold in STOP or (len(fold) < 3 and not fold.isdigit()) or fold in seen:
            continue
        seen[fold] = word
    return list(seen.values())


def _hit_key(graph: MockGraph, source: str, hit: Json) -> str | None:
    resource = hit["resource"]
    if source == "chats":
        chat = graph.chats.get(resource.get("chatId", ""))
        return chat.source if chat else None
    return graph.key_of(resource.get("id") or hit["hitId"])


async def search_ranking(graph: MockGraph, user: UserContext, question: str) -> list[str]:
    words = query_words(question)
    if not words:
        return []
    query = " OR ".join(f'"{w}"' if re.search(r"[\-./]", w) else w for w in words)
    lists = []
    for source, types, size in SEARCHES:
        request: Json = {"entityTypes": list(types), "query": {"queryString": query}, "size": size}
        if source == "mail":
            request["enableTopResults"] = True
        reply = await graph.read_post(user, "/search/query", {"requests": [request]})
        hits = reply["value"][0]["hitsContainers"][0].get("hits", [])
        lists.append([key for hit in hits if (key := _hit_key(graph, source, hit))])
    return metrics.rrf(lists)


# -- dense ------------------------------------------------------------------------------------------------------


def prefixes(model: str) -> tuple[str, str]:
    family = model.split(":")[0].rsplit("/", 1)[-1]
    return PREFIXES.get(family, ("", ""))


class VectorCache:
    """Embeddings already computed, by text hash, one file per model. Lives under runtime/ (not in git)."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self.vectors: dict[str, np.ndarray] = {}
        if path and path.exists():
            with np.load(path) as stored:
                self.vectors = {key: stored[key] for key in stored.files}

    @staticmethod
    def key(text: str) -> str:
        return "h" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]

    async def embed(self, texts: list[str], embed: Embed) -> np.ndarray:
        todo = list(dict.fromkeys(t for t in texts if self.key(t) not in self.vectors))
        if todo:
            for text, vector in zip(todo, await embed(todo), strict=True):
                self.vectors[self.key(text)] = np.asarray(vector, dtype=np.float32)
            if self.path:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                np.savez(self.path, **self.vectors)  # type: ignore[arg-type]
        matrix = np.stack([self.vectors[self.key(t)] for t in texts])
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        return matrix / np.where(norms == 0, 1, norms)


@dataclass(slots=True)
class DenseIndex:
    owners: list[str]  # document key of each passage
    matrix: np.ndarray  # unit vectors, one row per passage

    def rank(self, query: np.ndarray) -> list[tuple[str, float]]:
        scores = self.matrix @ query
        best: dict[str, float] = {}
        for owner, value in zip(self.owners, scores.tolist(), strict=True):
            if value > best.get(owner, -2.0):
                best[owner] = value
        return sorted(best.items(), key=lambda item: -item[1])


async def dense_index(docs: dict[str, Document], embed: Embed, model: str, cache: VectorCache) -> DenseIndex:
    _, passage_prefix = prefixes(model)
    owners, texts = [], []
    for doc in docs.values():
        for passage in doc.passages:
            owners.append(doc.key)
            texts.append(passage_prefix + passage)
    return DenseIndex(owners, await cache.embed(texts, embed))


# -- running and scoring ----------------------------------------------------------------------------------------


async def run(
    graph: MockGraph,
    cases: Sequence[RetrievalCase],
    *,
    embed: Embed | None = None,
    model: str = "",
    cache: VectorCache | None = None,
    progress: Callable[[CaseResult], None] | None = None,
) -> list[CaseResult]:
    cache = cache or VectorCache(None)
    results = []
    for user in sorted({case.user for case in cases}):
        mine = [case for case in cases if case.user == user]
        docs = user_documents(graph, user)
        context = graph.user_context(user)
        index, queries = None, None
        if embed is not None:
            index = await dense_index(docs, embed, model, cache)
            query_prefix, _ = prefixes(model)
            queries = await cache.embed([query_prefix + case.question for case in mine], embed)
        for number, case in enumerate(mine):
            rankings = {"search": await search_ranking(graph, context, case.question)}
            best = None
            if index is not None and queries is not None:
                scored = index.rank(queries[number])
                best = scored[0][1] if scored else None
                rankings["dense"] = [key for key, _ in scored]
                found = set(rankings["search"])
                rankings["hybrid"] = metrics.rrf([rankings["search"], [k for k in rankings["dense"] if k in found]])
            leaks = sorted({key for ranking in rankings.values() for key in ranking[:K]} - set(docs))
            result = CaseResult(case, rankings, best, leaks)
            results.append(result)
            if progress:
                progress(result)
    return results


def score(results: Sequence[CaseResult]) -> dict[str, Any]:
    answerable = [r for r in results if r.case.answerable]
    unanswerable = [r for r in results if not r.case.answerable]
    retrievers = sorted({name for r in results for name in r.rankings}, key=["search", "dense", "hybrid"].index)
    summary: dict[str, Any] = {
        "questions": len(results),
        "answerable": len(answerable),
        "no_answer": len(unanswerable),
        "leaks": sum(len(r.leaks) for r in results),
        "retrievers": {},
    }
    for name in retrievers:

        def measure(group: Sequence[CaseResult], name: str = name) -> dict[str, float | None]:
            return {
                "recall_at_10": metrics.mean(metrics.recall_at(r.rankings[name], r.case.expected, K) for r in group),
                "hit_at_10": metrics.mean(float(metrics.hit_at(r.rankings[name], r.case.expected, K)) for r in group),
                "mrr": metrics.mean(metrics.reciprocal_rank(r.rankings[name], r.case.expected) for r in group),
            }

        entry: dict[str, Any] = measure(answerable)
        for lang in LANGUAGES:
            entry[lang] = measure([r for r in answerable if r.case.language == lang])
        entry["gates"] = {gate: (entry[gate] or 0) >= bar for gate, bar in GATES.items()}
        summary["retrievers"][name] = entry
    positives = [r.best_dense for r in answerable if r.best_dense is not None]
    negatives = [r.best_dense for r in unanswerable if r.best_dense is not None]
    summary["no_answer_separation"] = metrics.separation(positives, negatives)
    summary["best_dense_answerable_p50"] = metrics.percentile(positives, 50)
    summary["best_dense_no_answer_p50"] = metrics.percentile(negatives, 50)
    return summary


def rows(results: Sequence[CaseResult]) -> list[dict[str, Any]]:
    return [
        {
            "id": r.case.id,
            "language": r.case.language,
            "expected": list(r.case.expected),
            "first_rank": {name: metrics.first_rank(ranking, r.case.expected) for name, ranking in r.rankings.items()},
            "top": {name: ranking[:K] for name, ranking in r.rankings.items()},
            "best_dense": None if r.best_dense is None else round(r.best_dense, 4),
            "leaks": r.leaks,
        }
        for r in results
    ]
