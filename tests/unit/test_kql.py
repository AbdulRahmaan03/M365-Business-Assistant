"""The mock's KQL subset: parsing, matching and hit summaries."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from m365_assistant.graph.mock import kql


def doc(text: str, **fields: str) -> kql.Doc:
    return kql.Doc(text, fields=fields, dates={"received": datetime(2027, 1, 20, 21, 30, tzinfo=UTC)})


def matches(query: str, document: kql.Doc) -> bool:
    return kql.parse(query).matches(document)


def test_all_words_must_match() -> None:
    d = doc("Damaged pallets on shipment GRP-4471")
    assert matches("damaged pallets", d)
    assert not matches("damaged trucks", d)


def test_light_stemming_matches_word_forms() -> None:
    d = doc("Damaged pallets were shipped")
    assert matches("damage", d)
    assert matches("pallet", d)
    assert matches("ship", d)
    assert kql.stem("deliveries") == kql.stem("delivery")


def test_or_not_and_negation() -> None:
    d = doc("Falcon contract renewal")
    assert matches("falcon OR eagle", d)
    assert matches("eagle OR falcon", d)
    assert not matches("falcon NOT renewal", d)
    assert not matches("falcon -contract", d)
    assert matches("falcon -invoice", d)


def test_phrases_and_prefixes() -> None:
    d = doc("The warehouse expansion plan")
    assert matches('"expansion plan"', d)
    assert not matches('"plan expansion"', d)
    assert matches("ware*", d)
    assert not matches("house*", d)


def test_property_restrictions() -> None:
    d = doc("Body text", subject="Budget review", **{"from": "Ahmed Al Mansoori ahmed.almansoori@democo.example"})
    assert matches("subject:budget", d)
    assert matches('from:"Ahmed Al Mansoori"', d)
    assert not matches("subject:invoice", d)
    assert not matches("unknownproperty:budget", d)  # a badly built query finds nothing


def test_dates_compare_in_the_users_time_zone() -> None:
    d = doc("x")
    d.tz = ZoneInfo("Asia/Dubai")  # 21:30 UTC on the 20th is 01:30 on the 21st in Dubai
    assert matches("received:2027-01-21", d)
    assert matches("received>=2027-01-21", d)
    assert not matches("received<2027-01-21", d)


def test_arabic_ignores_diacritics_letter_variants_and_the_article() -> None:
    d = doc("تحديث أمني عاجل للموظفين")
    assert matches("تَحْديث", d)  # with diacritics
    assert matches("امني", d)  # alef without hamza
    assert matches("التحديث", d)  # with the definite article


def test_summary_marks_hits_and_gaps() -> None:
    text = " ".join(f"word{i}" for i in range(40)) + " budget " + " ".join(f"tail{i}" for i in range(40))
    out = kql.summary(text, kql.parse("budget").highlights())
    assert "<c0>budget</c0>" in out
    assert out.startswith("<ddd/>")
    assert out.endswith("<ddd/>")
