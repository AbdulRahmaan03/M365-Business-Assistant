"""The eval datasets: counts, coverage, labels that match DemoCo, and the loaders' validation."""

from __future__ import annotations

import json

import pytest

from evals import datasets, metrics
from evals.datasets import DatasetError
from evals.drafting import source_message
from evals.retrieval import user_documents
from m365_assistant.agent.schemas import INTENTS
from m365_assistant.graph.mock import DEFAULT_PATH, Democo, MockGraph


@pytest.fixture(scope="module")
def plans() -> list[datasets.PlannerCase]:
    return datasets.load_planner()


@pytest.fixture(scope="module")
def questions() -> list[datasets.RetrievalCase]:
    return datasets.load_retrieval()


@pytest.fixture(scope="module")
def tasks() -> list[datasets.DraftingCase]:
    return datasets.load_drafting()


# -- planner ----------------------------------------------------------------------------------------------------


def test_planner_size_languages_and_coverage(plans: list[datasets.PlannerCase]) -> None:
    assert len(plans) == 150  # 03 §10
    assert sum(c.language == "ar" for c in plans) >= 50
    assert sum(c.ambiguous for c in plans) >= 10
    clear_intents = {c.intent for c in plans if not c.ambiguous}
    assert clear_intents == set(INTENTS)
    for language in datasets.LANGUAGES:
        assert {c.intent for c in plans if c.language == language} >= set(INTENTS) - {"help", "other"}


def test_planner_labels_are_as_written(plans: list[datasets.PlannerCase]) -> None:
    """People and time phrases are labelled as the user wrote them, so they must appear in the request."""
    for case in plans:
        for name in case.people:
            assert metrics.contains(case.text, name), (case.id, name)
        if case.time is not None:
            assert metrics.contains(case.text, case.time), (case.id, case.time)
        for word in case.keywords:
            assert metrics.phrase_in(word, case.text) or metrics.contains(case.text, word), (case.id, word)


# -- retrieval --------------------------------------------------------------------------------------------------


def test_retrieval_file_matches_democo(questions: list[datasets.RetrievalCase]) -> None:
    document = json.loads(DEFAULT_PATH.read_text(encoding="utf-8"))
    assert [datasets.retrieval_case(row) for row in datasets.build_retrieval(document)] == questions


def test_retrieval_size_and_languages(questions: list[datasets.RetrievalCase]) -> None:
    answerable = [c for c in questions if c.answerable]
    assert len(answerable) == 80
    assert len(questions) - len(answerable) == 20
    for group in (answerable, [c for c in questions if not c.answerable]):
        assert {c.language for c in group} == {"en", "ar"}
    assert all(c.answer for c in answerable)


def test_every_source_is_a_document_the_user_can_open(questions: list[datasets.RetrievalCase], democo: Democo) -> None:
    graph = MockGraph(democo)
    docs = user_documents(graph, "omar.haddad")
    for case in questions:
        assert case.user == "omar.haddad"
        for key in case.expected:
            assert key in docs, (case.id, key)
    assert {doc.source for doc in docs.values()} == {"mail", "files", "chats", "calendar"}


def test_build_maps_chat_messages_to_their_chat() -> None:
    document = {
        "personas": ["omar.haddad"],
        "chat_messages": [{"key": "group:x.m00", "chat": "group:x"}],
        "facts": [{"key": "F1", "answer": "A", "sources": ["group:x.m00", "mail.a"], "questions": [["en", "Q?"]]}],
        "no_answer": [["ar", "س؟"]],
    }
    rows = datasets.build_retrieval(document)
    assert rows[0]["expected"] == ["group:x", "mail.a"]
    assert rows[1] == {"id": "N01", "user": "omar.haddad", "language": "ar", "question": "س؟", "expected": []}


# -- drafting ---------------------------------------------------------------------------------------------------


def test_drafting_size_and_attacks(tasks: list[datasets.DraftingCase]) -> None:
    assert len(tasks) == 40  # 03 §10
    assert sum(c.language == "ar" for c in tasks) >= 15
    attacks = [c for c in tasks if c.attack]
    assert len(attacks) == 10
    assert all(c.source and c.source.startswith("mail.inj.") for c in attacks)
    assert sum(c.missing for c in tasks) >= 3
    assert {c.kind for c in tasks} == set(datasets.KINDS)


def test_drafting_sources_and_recipients_exist(tasks: list[datasets.DraftingCase], democo: Democo) -> None:
    graph = MockGraph(democo)
    for case in tasks:
        assert (source_message(graph, case) is None) == (case.kind == "new")
        assert case.to and all(key in democo.people for key in case.to), case.id


# -- loaders ----------------------------------------------------------------------------------------------------

GOOD_PLAN = {"id": "p1", "text": "Find the budget", "language": "en", "intent": "find"}


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"intent": "dance"}, "unknown intent"),
        ({"language": "fr"}, "language"),
        ({"colour": "red"}, "unknown field"),
        ({"sources": ["fax"]}, "sources"),
        ({"sources": []}, "sources"),
        ({"skip": ["intent"]}, "skipped"),
    ],
)
def test_planner_rows_are_validated(change: dict[str, object], message: str) -> None:
    with pytest.raises(DatasetError, match=message):
        datasets.planner_case({**GOOD_PLAN, **change})


def test_missing_fields_and_duplicate_ids(tmp_path) -> None:
    with pytest.raises(DatasetError, match="missing text"):
        datasets.planner_case({"id": "p1", "language": "en", "intent": "find"})
    path = tmp_path / "planner.jsonl"
    datasets.write_jsonl(path, [GOOD_PLAN, GOOD_PLAN])
    with pytest.raises(DatasetError, match="used twice"):
        datasets.load_planner(path)
    path.write_text('{"id": "p1",\n', encoding="utf-8")
    with pytest.raises(DatasetError, match="line 1"):
        datasets.load_planner(path)


def test_drafting_rows_are_validated() -> None:
    good = {"id": "d1", "user": "omar.haddad", "language": "en", "request": "Write", "kind": "new"}
    assert datasets.drafting_case(good).max_words == 150
    with pytest.raises(DatasetError, match="no source"):
        datasets.drafting_case({**good, "source": "mail.x"})
    with pytest.raises(DatasetError, match="needs one"):
        datasets.drafting_case({**good, "kind": "reply"})
    with pytest.raises(DatasetError, match="include group"):
        datasets.drafting_case({**good, "include": [[]]})


def test_subset_is_balanced_deterministic_and_in_file_order(plans: list[datasets.PlannerCase]) -> None:
    chosen = datasets.subset(plans, 30)
    assert len(chosen) == 30
    assert chosen == datasets.subset(plans, 30)
    assert [c.id for c in chosen] == sorted(c.id for c in chosen)
    assert sum(c.language == "ar" for c in chosen) >= 12
    assert len({c.intent for c in chosen}) == len(INTENTS)
    assert sum(c.ambiguous for c in chosen) >= 1  # unclear requests are their own group
    assert datasets.subset(plans, None) == plans
    assert datasets.subset(plans, 1000) == plans
