"""How evals/answer_eval.py goes through its questions: order, resuming, limits."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "evals"))

from answer_eval import MAX_REFUSALS, each, in_order, read_done  # noqa: E402

ROWS = [{"id": f"q{number}"} for number in range(20)]
REFUSED = {"error": "NVIDIA streaming failed: Error code: 429 - Too Many Requests"}


def test_a_seed_gives_one_mixed_order_whatever_order_the_rows_come_in():
    mixed = in_order(ROWS, 7)

    assert mixed != ROWS and sorted(row["id"] for row in mixed) == sorted(row["id"] for row in ROWS)
    assert in_order(ROWS[::-1], 7) == mixed != in_order(ROWS, 8)
    assert in_order(ROWS, None) == ROWS


@pytest.mark.parametrize("workers", [1, 4])
def test_a_limit_stops_the_run_instead_of_hammering_the_provider(tmp_path, workers):
    asked = []

    def work(row):
        asked.append(row["id"])
        return REFUSED

    assert each(ROWS, work, tmp_path / "a.jsonl", workers) is False
    # Those already on their way when the last refusal came back still count.
    assert len(asked) <= MAX_REFUSALS + workers - 1


def test_after_a_pause_one_question_is_tried_and_then_the_rest(tmp_path):
    path, asked, waits = tmp_path / "a.jsonl", [], []

    def work(row):
        asked.append(row["id"])
        # Refused from the sixth request until the second wait is over.
        return REFUSED if len(asked) > 5 and len(waits) < 2 else {"answer": "yes"}

    assert each(ROWS, work, path, 1, pause=60, sleep=waits.append) is True
    assert waits == [60, 60]
    assert len(read_done(path)) == len(ROWS)
    # Five answers, three refusals, one refused try, then the fifteen left.
    assert len(asked) == 5 + MAX_REFUSALS + 1 + 15


def test_other_errors_do_not_stop_the_run(tmp_path):
    asked = []

    def work(row):
        asked.append(row["id"])
        return {"error": "empty answer"}

    assert each(ROWS, work, tmp_path / "a.jsonl", 1) is True
    assert len(asked) == len(ROWS)
