"""Mail "find" (07 Phase 1 task 5): who the sender is, which dates, which words, and the reply. On DemoCo."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from evals import datasets
from m365_assistant.agent import find, replies
from m365_assistant.agent.schemas import FindPlan, RequestPlan
from m365_assistant.graph import UserContext
from m365_assistant.graph.mock import MockGraph
from m365_assistant.times import TimeStyle
from m365_assistant.tools.session import ToolSession

STYLE = TimeStyle(ZoneInfo("Asia/Dubai"), True, datetime(2027, 1, 21, 5, 0, tzinfo=UTC))


def plan(**fields: Any) -> RequestPlan:
    base: dict[str, Any] = {"intent": "find", "language": "en", "sources": ["mail"], "confidence": 0.9}
    return RequestPlan.model_validate({**base, **fields})


def session_for(graph: MockGraph, user: UserContext) -> ToolSession:
    return ToolSession(user, graph, now=lambda: graph.now)


@pytest.mark.parametrize(
    ("keywords", "groups"),
    [
        ([], []),
        (["proposal"], ["proposal"]),
        (["price list", "Q1"], ["price list Q1"]),
        (["تصاريح", "المواقف", "parking", "permits"], ["تصاريح المواقف", "parking permits"]),
        (["فاتورة", "GRP-4471", "invoice"], ["فاتورة GRP-4471", "invoice GRP-4471"]),
        (["PO-7781"], ["PO-7781"]),
        (['"quoted"', "(paren)", "from:x", "-not", "OR", "Invoice", "invoice"], ["quoted paren from x not Invoice"]),
    ],
)
def test_search_words(keywords: list[str], groups: list[str]) -> None:
    assert find.search_words(keywords) == groups


async def test_one_match_is_the_sender(graph: MockGraph, omar: UserContext) -> None:
    search, options = await find.prepare(session_for(graph, omar), plan(people=["Hamad"]), "en")
    assert options == [] and search["sender"] == {"name": "Hamad Al Ketbi", "email": "hamad.alketbi@democo.example"}
    assert search["notes"] == []


async def test_several_matches_are_a_question(graph: MockGraph, omar: UserContext) -> None:
    search, options = await find.prepare(session_for(graph, omar), plan(people=["Ahmed"], keywords=["proposal"]), "en")
    assert search["sender"] is None and [o["name"] for o in options] == ["Ahmed Al Mansoori", "Ahmed Saleh"]
    text = find.question("Ahmed", options, "en")
    assert text.startswith('Which "Ahmed" do you mean?') and "2. Ahmed Saleh (IT Support Specialist, IT)" in text


async def test_the_user_isnt_a_match_for_their_own_name(graph: MockGraph, omar: UserContext) -> None:
    search, options = await find.prepare(session_for(graph, omar), plan(people=["Omar"]), "en")
    assert options == [] and search["sender"]["email"] == "omar.siddiqui@gulfretail.example"


async def test_a_full_name_settles_it_and_lookalikes_show_as_external(graph: MockGraph, omar: UserContext) -> None:
    session = session_for(graph, omar)
    people = await find.people_named(session, "Yousef", "en")
    impostor = [p for p in people if p["email"].endswith("@mail.example")]
    assert impostor and impostor[0]["detail"].endswith("external")
    assert find.pick("Yousef Darwish", people) is None  # two people share the name: ask
    assert find.pick("Mariam Yousef", people) == people[0]


async def test_nobody_found_searches_the_name_as_written(graph: MockGraph, omar: UserContext) -> None:
    search, options = await find.prepare(session_for(graph, omar), plan(people=["Zed Nobody"]), "en")
    assert options == [] and search["sender"] == {"name": "Zed Nobody", "email": ""}
    assert search["notes"] == [replies.NOBODY_NOTE["en"].format(name="Zed Nobody")]


async def test_notes_and_dates(graph: MockGraph, omar: UserContext) -> None:
    session = session_for(graph, omar)
    request = plan(
        intent="ask", people=["Hamad", "Khalid"], time_phrase="last week", sources=["mail", "files"], keywords=["x"]
    )
    search, _ = await find.prepare(session, request, "en")
    assert (search["since"], search["until"]) == ("2027-01-11", "2027-01-17")  # DemoCo's today is Thu 21 Jan 2027
    assert search["notes"] == [
        replies.ASK_NOTE["en"],
        replies.OTHER_SOURCES_NOTE["en"],
        replies.FIRST_PERSON_ONLY_NOTE["en"].format(name="Hamad"),
    ]
    unknown, _ = await find.prepare(session, plan(time_phrase="around Eid", keywords=["x"]), "ar")
    assert unknown["since"] is None and unknown["notes"] == [
        replies.UNKNOWN_DATES_NOTE["ar"].format(phrase="around Eid")
    ]
    latest, _ = await find.prepare(session, plan(time_phrase="the latest", keywords=["x"]), "en")
    assert latest["notes"] == [] and latest["newest_first"] is True


async def test_nothing_to_look_for(graph: MockGraph, omar: UserContext) -> None:
    search, _ = await find.prepare(session_for(graph, omar), plan(keywords=[]), "en")
    assert find.is_empty(search)


@pytest.mark.parametrize(
    ("answer", "index"),
    [
        ("2", 1), (" 1. ", 0), ("٢", 1), ("the second one", 1), ("الثاني", 1), ("number 3", 2), ("رقم ١", 0),
        ("Ahmed Saleh", 1), ("saleh", 1), ("mansoori", 0), ("4", None), ("0", None), ("Ahmed", None), ("ah", None),
        ("find the contract from Hamad", None), ("", None),
    ],
)  # fmt: skip
def test_matching_an_answer(answer: str, index: int | None) -> None:
    options = [
        {"name": "Ahmed Al Mansoori", "email": "a@x", "detail": ""},
        {"name": "Ahmed Saleh", "email": "b@x", "detail": ""},
        {"name": "Ahmed Saleh Junior", "email": "c@x", "detail": ""},
    ]
    if answer in {"saleh"}:
        options = options[:2]  # "saleh" is in two names when the third is there
    assert find.match_answer(answer, options) == index


def test_people_with_the_same_name_are_told_apart_by_number() -> None:
    options = [{"name": "Yousef Darwish", "email": "a@x", "detail": ""}, {"name": "Yousef Darwish", "email": "b@x"}]
    assert find.match_answer("Yousef Darwish", options) is None
    assert find.match_answer("2", options) == 1


async def test_search_and_reply(graph: MockGraph, omar: UserContext) -> None:
    session = session_for(graph, omar)
    search, _ = await find.prepare(session, plan(people=["Hamad"], time_phrase="this week"), "en")
    results, some_words = await find.search(session, search)
    assert results and not some_words
    assert all(r["ref"].startswith("E") and r["link"].startswith("https://") for r in results)
    assert session.sources[results[0]["ref"]].kind == "email"
    text = find.results_text(results, search, "en", STYLE)
    assert text.startswith(f"{len(results)} emails found · from Hamad Al Ketbi · Mon 18 Jan – Sun 24 Jan\n\n1. ")
    arabic = find.results_text(results, search, "ar", STYLE.in_language("ar"))
    assert arabic.startswith("عثرت على") and "من Hamad Al Ketbi" in arabic and "يناير" in arabic


async def test_latest_is_newest_first(graph: MockGraph, omar: UserContext) -> None:
    session = session_for(graph, omar)
    search, _ = await find.prepare(session, plan(keywords=["proposal"], time_phrase="latest"), "en")
    results, _ = await find.search(session, search)
    assert len(results) > 1 and [r["when"] for r in results] == sorted((r["when"] for r in results), reverse=True)


def test_reply_with_no_results_keeps_the_notes() -> None:
    search = {"notes": ["A note."], "sender": None, "since": None, "until": None}
    assert find.results_text([], search, "en", STYLE) == f"A note.\n\n{replies.NO_RESULTS['en']}"


def test_reply_lines() -> None:
    result = {
        "ref": "E1",
        "title": "",
        "from": "Sara",
        "external": True,
        "when": "2027-01-20T09:10:00+00:00",
        "link": "",
    }
    search = {"notes": [], "sender": None, "since": "2027-01-20", "until": "2027-01-20"}
    assert find.results_text([result], search, "en", STYLE) == (
        "1 email found · Wed 20 Jan\n\n1. (no subject) — Sara · Wed 20 Jan, 13:10 · external"
    )
    assert replies.emails_found(2, "ar") == "عثرت على رسالتين" and replies.emails_found(11, "ar").endswith("رسالة")


async def test_when_no_email_has_every_word_any_word_may_match(graph: MockGraph, omar: UserContext) -> None:
    session = session_for(graph, omar)
    request = plan(people=["Sarah"], keywords=["delivery", "date", "PO", "7781", "purchase order"])
    search, _ = await find.prepare(session, request, "en")
    results, some_words = await find.search(session, search)
    assert some_words and results[0]["title"] == "Revised delivery date for PO 7781"
    single, _ = await find.prepare(session, plan(keywords=["nosuchwordanywhere"]), "en")
    assert await find.search(session, single) == ([], False)  # one word: nothing to loosen
    assert find.any_word_groups(["a b", "c b"]) == ["a", "b", "c"] and find.any_word_groups(["a"]) == []


async def test_latest_in_the_keywords_or_only_the_message(graph: MockGraph, omar: UserContext) -> None:
    session = session_for(graph, omar)
    keywords = plan(keywords=["latest", "proposal", "proposal", "latest proposal"])  # what the planner wrote
    search, _ = await find.prepare(session, keywords, "en", "Find the latest proposal")
    assert search["words"] == ["proposal"] and search["newest_first"] and search["notes"] == []
    dropped = plan(people=["Hamad"], keywords=[])  # "most recent" left out of the plan altogether
    search, _ = await find.prepare(session, dropped, "en", "Show me the most recent email from Hamad")
    assert search["newest_first"] and search["sender"]["name"] == "Hamad Al Ketbi"
    results, _ = await find.search(session, search)
    whens = [r["when"] for r in results]
    assert whens == sorted(whens, reverse=True)
    plain, _ = await find.prepare(session, plan(keywords=["forklift"]), "en", "Find the forklift emails")
    assert not plain["newest_first"]


# -- the find fast path ---------------------------------------------------------------------------------------------

FAST = [
    "Find the latest proposal from Ahmed",
    "Please find the PO-7781 invoice",
    "Hi, could you look up the fuel surcharge memo?",
    "Where’s Ahmed's email about the racking",
    "Show me emails from Khalid",
    "I'm looking for the cold storage proposal",
    "Find Khalid's reply about the racking",  # "reply" names the email, not a second action
    "ابحث لي عن عقد التخزين",
    "دو\u0651ر لي على فاتورة الشحن",  # with a shadda, which doesn't matter
    "وين ملف الميزانية؟",
    "أرني فاتورة Dune Packaging",
]
PLANNER = [
    "Can you find out when the contract expires?",
    "Find a time with Ahmed next week",
    "Look for a free slot on Sunday",
    "Show me my tasks",  # "show" needs a document
    "show me today's schedule",
    "Show me what I promised this week",
    "Find who hasn't replied to me",
    "Find what you remember about me",
    "Where is Ahmed?",
    "Where is the Excel training?",  # an event, not a file
    "Find it",  # only a pronoun
    "find the latest email",  # nothing to search for
    "find x",
    "Find the email from Sara and reply yes",
    "Find the invoice, forward it to finance",
    "find the contract and summarise it",
    "Find my meeting with Ahmed",
    "Search my calendar for the audit",
    "أين الاجتماع؟",
    "ابحث عن وقت مناسب لي ولنادية",
    "ابحث عن رسالة أحمد ورد عليها",
    "Find " + "the contract " * 20,  # too long to be sure
]


@pytest.mark.parametrize("text", FAST)
def test_clear_find_requests_take_the_fast_path(text: str) -> None:
    assert find.is_find_request(text)


@pytest.mark.parametrize("text", PLANNER)
def test_anything_less_clear_goes_to_the_planner(text: str) -> None:
    assert not find.is_find_request(text)


def test_the_planner_dataset_routes_exactly() -> None:
    """Every find request in the planner's dataset takes the fast path, and nothing else does."""
    cases = datasets.load_planner()
    assert [c.id for c in cases if find.is_find_request(c.text)] == [c.id for c in cases if c.intent == "find"]


@pytest.mark.parametrize(
    ("text", "sources"),
    [
        ("Find the proposal from Ahmed", ["mail"]),
        ("Look for the Excel file with the dispatch schedule", ["mail", "files"]),
        ("Find the chat where Tariq talked about truck 7", ["mail", "chats"]),
        ("ابحث عن الكتيب العربي الجديد", ["mail", "files"]),  # «الكتيب»: the article comes off
        ("ابحث عن المحادثة التي ذكر فيها حمد الجرد", ["mail", "chats"]),
    ],
)
def test_sources_named(text: str, sources: list[str]) -> None:
    assert find.sources_named(text) == sources


def test_the_find_plan_needs_every_field() -> None:
    """Ollama's schema then makes the model write each field: with them optional, it sometimes wrote only {}."""
    assert set(FindPlan.model_json_schema()["required"]) == {"people", "time_phrase", "keywords"}
    with pytest.raises(ValueError):
        FindPlan.model_validate_json("{}")


def test_a_find_plan_becomes_a_request_plan() -> None:
    found = FindPlan(people=["أحمد"], time_phrase="الشهر الماضي", keywords=["عرض", "proposal"])
    plan = find.as_plan(found, "ابحث عن ملف العرض من أحمد الشهر الماضي", "ar")
    assert plan == RequestPlan(
        intent="find",
        language="ar",
        people=["أحمد"],
        time_phrase="الشهر الماضي",
        sources=["mail", "files"],
        keywords=["عرض", "proposal"],
        target=None,
        confidence=0.9,
    )
