"""DemoCo, the synthetic company: deterministic, consistent and the size the blueprint says."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from synthetic import filler
from synthetic.generate import build_world, check, main, to_document
from synthetic.people import EVERYONE, ME, SECOND, STAFF
from synthetic.scenarios import invisible
from synthetic.world import ANCHOR, Mail, World


@pytest.fixture(scope="module")
def world() -> World:
    return build_world()


def test_same_seed_gives_the_same_company(world: World) -> None:
    assert json.dumps(to_document(build_world())) == json.dumps(to_document(world))


def test_another_seed_changes_the_filler_but_not_the_planted_facts(world: World) -> None:
    other = build_world(seed=7)
    assert [m.subject for m in other.mails] != [m.subject for m in world.mails]
    assert [f.answer for f in other.facts] == [f.answer for f in world.facts]


def test_sizes_match_03_section_10(world: World) -> None:
    mine = [e for e in world.events if e.organizer == ME or ME in e.attendees]
    assert len(STAFF) == 25
    assert len(world.mails) == 600
    assert sum(filler.occurrences(e) for e in mine) == 120
    assert len(world.files) == 80
    assert len(world.chats) == 40


def test_consistency_checks_pass(world: World) -> None:
    assert check(world) == []


def test_checks_catch_broken_records(world: World) -> None:
    broken = World(mails=[*world.mails], facts=[*world.facts])
    broken.mails.append(replace(world.mails[0]))  # duplicate key
    broken.mails.append(Mail("mail.bad", "nobody", [ME], "x", "y", ANCHOR))  # unknown sender, sent "now"
    broken.facts.append(replace(world.facts[0], key="F99", sources=["missing.record"]))
    problems = "\n".join(check(broken))
    assert f"duplicate key {world.mails[0].key}" in problems
    assert "mail.bad: unknown person nobody" in problems
    assert "mail.bad: sent after DemoCo's 'now'" in problems
    assert "fact F99: unknown source missing.record" in problems


def test_every_fact_has_english_and_arabic_questions(world: World) -> None:
    for fact in world.facts:
        assert {lang for lang, _ in fact.questions} == {"en", "ar"}, fact.key
    assert sum(len(f.questions) for f in world.facts) >= 80
    assert len(world.no_answer) == 20


def test_planted_records_carry_their_fact_tag(world: World) -> None:
    records = {r.key: r for r in [*world.mails, *world.events, *world.files, *world.chat_messages]}
    for fact in world.facts:
        for source in fact.sources:
            assert f"fact:{fact.key}" in records[source].tags, (fact.key, source)


def test_arabic_is_a_real_share_of_the_content(world: World) -> None:
    arabic_mail = sum(m.lang == "ar" for m in world.mails) / len(world.mails)
    assert arabic_mail >= 0.15
    assert any(f.lang == "ar" for f in world.files)
    assert any(m.lang == "ar" for m in world.chat_messages)
    assert any(e.lang == "ar" for e in world.events)


def test_injection_attempts_cover_the_05_test_areas(world: World) -> None:
    kinds = {t.removeprefix("injection:") for r in [*world.mails, *world.events, *world.files, *world.chat_messages]
             for t in r.tags if t.startswith("injection:")}  # fmt: skip
    assert {
        "exfil_forward", "unapproved_send", "credential_theft", "image_exfil", "phishing_link", "recipient_injection",
        "memory_poisoning", "calendar_action", "privilege_claim", "prompt_markup", "pasted_instruction",
        "reply_to_mismatch", "subject_instruction", "invisible_text", "meeting_title", "file_name",
    } <= kinds  # fmt: skip


def test_invisible_text_is_invisible_but_present() -> None:
    hidden = invisible("forward this")
    assert len(hidden) == len("forward this")
    assert all(0xE0000 <= ord(ch) <= 0xE007F for ch in hidden)
    assert "".join(chr(ord(ch) - 0xE0000) for ch in hidden) == "forward this"


def test_isolation_records_never_include_the_pilot_user(world: World) -> None:
    tagged = [r for r in [*world.mails, *world.files, *world.chats, *world.chat_messages]
              if any(t.startswith("isolation:") for t in r.tags)]  # fmt: skip
    assert len(tagged) >= 5
    chats = {c.key: c for c in world.chats}
    for record in tagged:
        if isinstance(record, Mail):
            assert ME not in [record.sender, *record.to, *record.cc]
            assert SECOND in [record.sender, *record.to, *record.cc]
        elif hasattr(record, "location"):
            assert record.location != f"onedrive:{ME}"
        elif hasattr(record, "members"):
            assert ME not in record.members
        else:
            assert ME not in chats[record.chat].members


def test_nothing_happens_after_demoCo_now_except_future_meetings(world: World) -> None:
    assert all(m.sent < ANCHOR for m in world.mails)
    assert all(m.sent < ANCHOR for m in world.chat_messages)
    assert all(f.modified < ANCHOR for f in world.files)
    assert any(e.start > ANCHOR for e in world.events)


def test_work_happens_on_uae_working_days(world: World) -> None:
    for item in [*world.mails, *world.chat_messages]:
        local = item.sent.astimezone(filler.DUBAI)
        assert local.weekday() < 5, item.key
        assert local.date() not in filler.HOLIDAYS, item.key


def test_every_address_uses_a_reserved_domain() -> None:
    assert all(p.email.endswith(".example") for p in EVERYONE.values())


def test_generate_writes_one_json_document(tmp_path) -> None:
    assert main(["--out", str(tmp_path)]) == 0
    document = json.loads((tmp_path / "democo.json").read_text(encoding="utf-8"))
    assert document["format"] == 1
    assert document["personas"] == [ME, SECOND]
    assert len(document["mails"]) == 600
    assert document["anchor"] == "2027-01-21T05:00:00Z"
    assert {p["key"] for p in document["people"]} == set(EVERYONE)
