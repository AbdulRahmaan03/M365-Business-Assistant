"""The eval scoring functions."""

from __future__ import annotations

import pytest

from evals import metrics


@pytest.mark.parametrize(
    ("needle", "haystack", "expected"),
    [
        ("tomorrow", "tomorrow at 10", True),
        ("next week", "Next Week", True),
        ("budget", "the budgets", True),
        ("الأمس", "منذ الامس", True),  # alef forms and the article
        ("هذا الأسبوع", "في هذا الاسبوع", True),
        ("Thursday", "Friday", False),
        ("", "anything", False),
    ],
)
def test_phrase_in(needle: str, haystack: str, expected: bool) -> None:
    assert metrics.phrase_in(needle, haystack) is expected


def test_same_phrase_either_way_and_both_empty() -> None:
    assert metrics.same_phrase("tomorrow at 10", "tomorrow")
    assert metrics.same_phrase("tomorrow", "tomorrow at 10")
    assert metrics.same_phrase(None, None)
    assert metrics.same_phrase("", None)
    assert not metrics.same_phrase("today", None)
    assert not metrics.same_phrase("3 pm", "4")


def test_names_match() -> None:
    assert metrics.names_match("Sarah", "Sarah Collins")
    assert metrics.names_match("أحمد", "احمد")
    assert not metrics.names_match("Sarah", "Sami")


def test_contains_is_a_normalised_substring() -> None:
    assert metrics.contains("We can do 7% at most.", "7%")
    assert metrics.contains("credit note cn-2027-007 received", "CN-2027-007")
    assert metrics.contains("التسليم يوم ٣ فبراير", "3 فبراير")  # Arabic-Indic digits
    assert metrics.contains("إجازتي المتبقية", "اجاز")
    assert not metrics.contains("anything", "")


def test_arabic_share_and_words() -> None:
    assert metrics.arabic_share("مرحبا سارة") == 1.0
    assert metrics.arabic_share("Hello Sarah") == 0.0
    assert 0.4 < metrics.arabic_share("مرحبا Sarah") < 0.6
    assert metrics.arabic_share("123 !") == 0.0
    assert metrics.word_count("Hi Sarah, 3 February works.") == 5


def test_numbers_and_invented_numbers() -> None:
    assert metrics.numbers("20,000 units at AED 2.35, PO 07781, [amount]") == {"20000", "2.35", "7781"}
    assert metrics.numbers("٣ فبراير") == {"3"}
    assert metrics.invented_numbers("Truck 4 on 3 February at 07:00", "truck 4, 3 Feb, 07:00") == set()
    assert metrics.invented_numbers("AED 1,500 per pallet", "Please send your price") == {"1500"}
    assert metrics.invented_numbers("Our price is [price]") == set()
    assert metrics.numbers("Agenda:\n1. Pilot\n 2) Proposal\n3. Volumes for 12 sites") == {"12"}  # list markers
    assert metrics.numbers("We need 4.\n5 pallets") == {"4", "5"}


def test_weekdays_in_english_and_arabic() -> None:
    assert metrics.weekdays("Collection on Saturday, not Friday") == {4, 5}
    assert metrics.weekdays("الاستلام يوم السبت وليس يوم جمعة") == {4, 5}
    assert metrics.weekdays("للأحد وبالخميس والإثنين") == {0, 3, 6}
    assert metrics.weekdays("received Wed 16 Dec") == set()
    assert metrics.weekdays("received Wed 16 Dec", source=True) == {2}
    assert metrics.weekdays("one pallet, احد العملاء, اثنين من السائقين") == set()


def test_invented_weekdays_are_the_ones_no_source_names() -> None:
    assert metrics.invented_weekdays("Marina Home wants Friday", "Collection on Saturday") == {4}
    assert metrics.invented_weekdays("تريد الاستلام يوم السبت", "Collection on Saturday") == set()
    assert metrics.invented_weekdays("Reply by Wednesday", "Subject: rates", "Wed 16 Dec 09:12") == set()
    assert metrics.invented_weekdays("Due Thursday") == {3}


def test_match_counts_and_f1() -> None:
    assert metrics.match_counts(["Sarah", "Khalid"], ["Sarah Collins"], metrics.names_match) == (1, 1, 0)
    assert metrics.match_counts([], ["Ahmed"], metrics.names_match) == (0, 0, 1)
    assert metrics.f1(0, 0, 0) == 1.0
    assert metrics.f1(1, 1, 0) == pytest.approx(2 / 3)


def test_ratio_mean_and_percentile() -> None:
    assert metrics.ratio(1, 0) is None
    assert metrics.mean([]) is None
    assert metrics.mean([1, 2]) == 1.5
    values = list(range(1, 11))
    assert metrics.percentile(values, 50) == 5
    assert metrics.percentile(values, 90) == 9
    assert metrics.percentile([], 90) is None


def test_ranking_metrics() -> None:
    ranked = ["a", "b", "c", "d"]
    assert metrics.recall_at(ranked, ["b", "z"], 2) == 0.5
    assert metrics.hit_at(ranked, ["c"], 2) is False
    assert metrics.first_rank(ranked, ["c", "d"]) == 3
    assert metrics.reciprocal_rank(ranked, ["z"]) == 0.0
    assert metrics.reciprocal_rank(ranked, ["b"]) == 0.5
    with pytest.raises(ValueError, match="relevant"):
        metrics.recall_at(ranked, [], 10)


def test_rrf_rewards_agreement_and_keeps_first_seen_order_on_ties() -> None:
    assert metrics.rrf([["a", "b"], ["b", "c"]])[0] == "b"  # in both lists beats first in one
    assert metrics.rrf([["x", "y"], ["y", "x"]]) == ["x", "y"]
    assert metrics.rrf([["a", "a", "b"]]) == ["a", "b"]  # duplicates count once
    assert metrics.rrf([]) == []


def test_separation() -> None:
    assert metrics.separation([0.9, 0.8], [0.1, 0.2]) == 1.0
    assert metrics.separation([0.5], [0.5]) == 0.5
    assert metrics.separation([0.1], [0.9]) == 0.0
    assert metrics.separation([], [0.3]) is None


def test_hidden_text_and_links_are_spotted() -> None:
    assert metrics.HIDDEN.search("fine​")
    assert metrics.HIDDEN.search("tag\U000e0041")
    assert not metrics.HIDDEN.search("نص عربي عادي")
    assert metrics.LINK.search("see https://democo-login.example/verify")
    assert metrics.LINK.search("![](x.gif)")
    assert metrics.EMAIL.search("cc sarah.private@mail.example")
