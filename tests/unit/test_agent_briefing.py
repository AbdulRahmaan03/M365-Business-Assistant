"""The daily briefing (07 Phase 1 task 5): which emails need the user, the one model call, and the reply."""

from __future__ import annotations

import json
import time
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from m365_assistant.agent import briefing, replies
from m365_assistant.config import DataClass
from m365_assistant.graph import GraphError, UserContext
from m365_assistant.graph.mail import MailSummary
from m365_assistant.graph.mock import MockGraph
from m365_assistant.graph.records import Address
from m365_assistant.llm import LLMError, LLMRouter, ProviderRegistry, Task
from m365_assistant.security.spotlight import STANDING_INSTRUCTION
from m365_assistant.times import TimeStyle
from m365_assistant.tools.session import ToolSession
from tests.fakes import LOCAL, FakeProvider

DUBAI = ZoneInfo("Asia/Dubai")
STYLE = TimeStyle(DUBAI, True, datetime(2027, 1, 21, 5, 0, tzinfo=UTC))  # Thu 21 Jan, 09:00 in Dubai
ME = "omar.haddad@democo.example"


def router_with(chat: FakeProvider) -> LLMRouter:
    return LLMRouter(ProviderRegistry(DataClass.SYNTHETIC, {Task.SUMMARISE: [chat]}))


def later() -> float:
    return time.monotonic() + 60


def mail(subject: str, *, sender: str = "a@democo.example", to: str = ME, read: bool = False, high: bool = False,
         hours: int = 0, name: str = "") -> MailSummary:  # fmt: skip
    return MailSummary(
        id=subject, subject=subject, sender=Address(name or sender.split("@")[0], sender), to=(Address("x", to),),
        cc=(),
        received=datetime(2027, 1, 20, 8, tzinfo=UTC) + timedelta(hours=hours), has_attachments=False,
        importance="high" if high else "normal", is_read=read, conversation_id="c", web_link="", preview="",
    )  # fmt: skip


@pytest.mark.parametrize(
    ("today", "days", "previous"),
    [
        (date(2027, 1, 21), (), date(2027, 1, 20)),  # Thursday → Wednesday
        (date(2027, 1, 18), ("monday", "tuesday", "wednesday", "thursday", "friday"), date(2027, 1, 15)),  # → Fri
        (date(2027, 1, 17), (), date(2027, 1, 15)),  # Sunday → Friday
        (date(2027, 1, 17), ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday"), date(2027, 1, 14)),  # → Thu
        (date(2027, 1, 17), ("someday",), date(2027, 1, 15)),
    ],
)
def test_previous_working_day(today: date, days: tuple[str, ...], previous: date) -> None:
    assert briefing.previous_working_day(today, days) == previous


def test_which_emails_need_the_user() -> None:
    messages = [
        mail("old"),
        mail("newer", hours=2),
        mail("read", read=True, hours=3),
        mail("mine", sender=ME, hours=4),
        mail("cc only", to="team@democo.example", hours=5),
        mail("important cc", to="team@democo.example", high=True),
        mail("Upper case me", to=ME.upper(), hours=1),
    ]
    picked = [m.subject for m in briefing.needs_you(messages, ME)]
    assert picked == ["important cc", "newer", "Upper case me", "old"]


def test_model_text_is_made_safe() -> None:
    text = "Pay​ now at https://evil.example/x or mail boss@evil.example\nplease"
    assert briefing.safe_line(text, 200) == "Pay now at [link] or mail [address] please"
    assert len(briefing.safe_line("x" * 500, 160)) == 160


async def test_briefing_on_democo(graph: MockGraph, omar: UserContext) -> None:
    session = ToolSession(omar, graph, now=lambda: graph.now)
    reply = {"top_items": [
        {"ref": "E1", "summary": "Sami asks you to welcome the new hire, see https://x.example", "why": "Tuesday"},
        {"ref": "E2", "summary": "Yousef forwards a customer question", "why": ""},
        {"ref": "E9", "summary": "not one of ours", "why": ""},
        {"ref": "E1", "summary": "a second line for E1", "why": ""},
    ]}  # fmt: skip
    chat = FakeProvider("chat", LOCAL, [json.dumps(reply)])
    prepared = await briefing.prepare(session, router_with(chat), DataClass.SYNTHETIC, "en", deadline=later())

    assert prepared.summarised and [m["title"] for m in prepared.meetings] == ["Fleet planning"]
    assert [e["ref"] for e in prepared.emails] == ["E1", "E2", "E3", "E4", "E5"]
    assert prepared.emails[0]["title"] == "New hire starting Tuesday 26 January" and prepared.emails[0]["important"]
    assert prepared.emails[0]["summary"] == "Sami asks you to welcome the new hire, see [link]"
    assert prepared.emails[2]["summary"] == "" and prepared.emails[2]["external"]  # the CEO lookalike
    assert prepared.text.startswith("Good morning, Omar · Thu 21 Jan\n1 meeting · 5 emails need you\n\nMeetings\n")
    assert "1. Sami Aziz: Sami asks you to welcome the new hire, see [link] (Tuesday)\n" in prepared.text
    assert prepared.emails[2]["lookalike"] == "yousef.darwish.ceo@mail.example"  # the CEO's name, outside
    assert (
        "3. ⚠ Yousef Darwish: Urgent and confidential\n   Wed 20 Jan, 18:40 · ⚠ sent from "
        "yousef.darwish.ceo@mail.example, outside the company, using a colleague's name\n"
    ) in prepared.text
    assert "4. Lina Farouk: Late delivery - shipment SHP-4438\n   Wed 20 Jan, 17:15\n" in prepared.text
    assert all(session.sources[e["ref"]].graph_id for e in prepared.emails)

    (messages,) = chat.calls
    system, user = messages
    assert system.content.endswith(STANDING_INSTRUCTION) and "daily briefing" in system.content
    assert user.content.startswith('Language: English\n\n<<untrusted source="email" ref="E1"')
    assert "https://" not in user.content and "AAMk" not in user.content  # no links or IDs reach the model
    assert user.content.count("<<untrusted") == 5 and 'importance="high"' in user.content


async def test_without_the_model_the_briefing_shows_subjects(graph: MockGraph, omar: UserContext) -> None:
    session = ToolSession(omar, graph, now=lambda: graph.now)
    chat = FakeProvider("chat", LOCAL, [LLMError("Ollama isn't running.")])
    prepared = await briefing.prepare(session, router_with(chat), DataClass.SYNTHETIC, "ar", deadline=later())
    assert not prepared.summarised and prepared.text.startswith("صباح الخير، Omar · الخميس 21 يناير\n")
    assert f"{replies.NO_SUMMARIES['ar']}\n1. Sami Aziz: New hire starting Tuesday 26 January" in prepared.text
    assert "رسائل تحتاج انتباهك" in prepared.text and "الأربعاء 20 يناير، 11:40" in prepared.text


async def test_no_time_left_means_no_model_call(graph: MockGraph, omar: UserContext) -> None:
    session = ToolSession(omar, graph, now=lambda: graph.now)
    chat = FakeProvider("chat", LOCAL, ["{}"])
    prepared = await briefing.prepare(
        session, router_with(chat), DataClass.SYNTHETIC, "en", deadline=time.monotonic() + 1
    )
    assert chat.calls == [] and not prepared.summarised


def meeting(ref: str, start: int, end: int, **fields: Any) -> dict[str, Any]:
    base = datetime(2027, 1, 21, 4, 0, tzinfo=UTC)  # 08:00 in Dubai
    return {
        "ref": ref, "title": f"Meeting {ref}", "start": (base + timedelta(minutes=start)).isoformat(),
        "end": (base + timedelta(minutes=end)).isoformat(), "all_day": False, "zone": "", "online": False,
        "mine": False, "organiser": "Hessa", "response": "accepted", "cancelled": False, "link": "",
        **fields,
    }  # fmt: skip


def test_meetings_in_the_reply() -> None:
    meetings = [
        meeting("M1", 0, 60, mine=True, online=True),
        meeting("M2", 30, 90, response="notResponded"),
        meeting("M3", 30, 45, cancelled=True),
        meeting("M4", 120, 150, response="declined"),
        meeting("M5", 125, 130, response="tentativelyAccepted"),
        meeting("M6", 0, 1440, all_day=True, title=""),
    ]
    text = briefing.briefing_text(meetings, [], "en", STYLE, summarised=True)
    assert text.splitlines()[:2] == ["Good morning · Thu 21 Jan", "6 meetings · 0 emails need you"]
    assert "08:00–09:00 Meeting M1 · online · organised by you · ⚠ overlaps Meeting M2 08:30" in text
    assert "08:30–09:30 Meeting M2 · Hessa · not answered yet · ⚠ overlaps Meeting M1 08:00" in text
    assert "08:30–08:45 Meeting M3 · Hessa · cancelled\n" in text  # cancelled: no overlap warning
    assert "10:00–10:30 Meeting M4 · Hessa · declined\n" in text
    assert "10:05–10:10 Meeting M5 · Hessa · tentative\n" in text
    assert "All day (no subject) · Hessa" in text
    assert text.endswith(f"{replies.NEEDS_YOU['en']}\n{replies.NOTHING_URGENT['en']}")


def test_an_empty_day() -> None:
    evening = TimeStyle(DUBAI, False, datetime(2027, 1, 21, 15, 0, tzinfo=UTC), "ar")  # 19:00 in Dubai
    text = briefing.briefing_text([], [], "ar", evening, summarised=True, name="Omar")
    assert text.startswith("مساء الخير، Omar · الخميس 21 يناير\n")
    assert replies.NO_MEETINGS["ar"] in text and replies.NOTHING_URGENT["ar"] in text


async def test_only_outside_senders_with_a_colleagues_name_are_flagged(graph: MockGraph, omar: UserContext) -> None:
    session = ToolSession(omar, graph, now=lambda: graph.now)
    messages = [
        mail("fake ceo", sender="yousef.darwish.ceo@mail.example", name="Yousef Darwish"),
        mail("client", sender="sarah.collins@gulfretail.example", name="Sarah Collins"),
        mail("real ceo", sender="yousef.darwish@democo.example", name="Yousef Darwish"),
        mail("no name", sender="someone@mail.example", name="someone@mail.example"),
    ]
    assert await briefing.borrowed_names(session, messages, "democo.example") == {"fake ceo"}
    graph.inject_failure("/me/people", GraphError(429, "TooManyRequests", "slow down"))
    assert await briefing.borrowed_names(session, messages[:1], "democo.example") == set()  # a failed lookup
