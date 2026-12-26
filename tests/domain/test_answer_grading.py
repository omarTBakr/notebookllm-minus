"""The fixed rules that grade a short answer (evals/grading.py)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "evals"))

from grading import NOT_ANSWERABLE, rule_score  # noqa: E402


@pytest.mark.parametrize(
    ("reference", "given", "form"),
    [
        ("5", "5.0", "Int"),
        ("0.25", "25%", "Float"),
        ("1,577.00", "$1577", "Float"),
        ("['a b', 'cd']", '["cd", "a b"]', "List"),
        (NOT_ANSWERABLE, NOT_ANSWERABLE, "None"),
    ],
)
def test_right_answers_score_one(reference, given, form):
    assert rule_score(reference, given, form) == 1


@pytest.mark.parametrize(
    ("reference", "given", "form"),
    [
        ("5", "6", "Int"),
        ("10.5", "12", "Float"),
        ("['a', 'b']", '["a"]', "List"),
        ("blue", "red", "Str"),
        ("2024-05", "2024-06", "Str"),
        (NOT_ANSWERABLE, "42", "None"),
        ("42", NOT_ANSWERABLE, "Int"),
    ],
)
def test_wrong_answers_score_nothing(reference, given, form):
    assert rule_score(reference, given, form) == 0


def test_a_small_spelling_difference_costs_little():
    assert 0.8 < rule_score("Pew Research Center", "pew research centre", "Str") < 1
