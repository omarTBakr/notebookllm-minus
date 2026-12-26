"""The one word splitter behind keyword search, in both databases."""

import pytest

from shared.utils.keywords import keywords


@pytest.mark.parametrize(
    ("written", "asked"),
    [
        ("returns", "return"),
        ("companies", "company"),
        ("saved", "saving"),
        ("stopped", "stop"),
        ("losses", "loss"),
        ("$1,577.00", "1577"),
        ("١٬٥٧٧", "1577"),
        ("المراصد", "مراصد"),
        ("مَرْصَدٌ", "مرصد"),
        ("القاهرة", "القاهره"),
        ("إيرادات", "الايرادات"),
        ("ﬁnance", "finance"),
    ],
)
def test_two_spellings_of_a_word_meet(written, asked):
    assert set(keywords(written)) & set(keywords(asked))


def test_different_words_stay_apart():
    assert not set(keywords("business")) & set(keywords("busy"))
    assert not set(keywords("1577")) & set(keywords("1578"))


def test_a_code_is_kept_whole_and_in_parts():
    assert keywords("SKU-4471") == ["sku-4471", "sku", "4471"]


def test_a_decimal_is_one_number():
    assert keywords("3.10 and 3.1") == ["3.1", "3.1"]


def test_words_without_meaning_are_dropped_but_digits_are_not():
    assert keywords("What is the total of phase 3?") == ["total", "phas", "3"]
    assert keywords("ما هي الايرادات في") == keywords("الايرادات")


def test_repeats_are_kept_because_ranking_counts_them():
    assert keywords("risk Risk RISK") == ["risk"] * 3


def test_nothing_in_nothing_out():
    assert keywords(None) == keywords("") == keywords("؟!  --") == []
