"""A document's digest: made from its chunk summaries, window by window,
every point citing the chunk it came from."""

import importlib
import json
from types import SimpleNamespace

import pytest

from application.services.studio.DigestService import (
    as_chunks,
    build_digest,
    evenly,
    point_of,
    shares,
)


def chunk(n, summary=None, **metadata):
    return SimpleNamespace(
        chunk_order=n, summary=f"summary {n}" if summary is None else summary, chunk_metadata=metadata
    )


class Parser:
    lang = "en"

    def get(self, group, key, vars=None):
        module = importlib.import_module(f"application.prompts.locales.en.{group}")
        return getattr(module, key).format(**(vars or {}))


class ScriptedClient:
    """Answers each digest window from a function of the window's numbers."""

    def __init__(self, answer):
        self.answer, self.prompts = answer, []

    async def generate_text(self, prompt, **_):
        self.prompts.append(prompt)
        numbers = [int(line.split()[-1]) for line in prompt.splitlines() if line.startswith("### Summary")]
        count = int(prompt.split("Write at most ")[1].split()[0])
        return self.answer(numbers, count)


def every_other(numbers, count):
    return json.dumps({"points": [{"text": f"point {n}", "chunk_order": n} for n in numbers[::2][:count]]})


@pytest.mark.parametrize(
    "total, target, expected",
    [(120, 40, [14, 13, 13]), (100, 40, [16, 16, 8]), (41, 40, [39, 2]), (1000, 10, [2] * 25)],
)
def test_shares_sum_to_the_target_by_window_size(total, target, expected):
    assert shares(total, target) == expected


def test_evenly_spreads_across_the_window():
    assert evenly(list(range(10)), 3) == [0, 4, 9]
    assert evenly([1, 2], 5) == [1, 2]


async def test_a_short_document_keeps_its_summaries_with_no_call():
    client = ScriptedClient(every_other)
    chunks = [chunk(n) for n in range(30)] + [chunk(30, summary="")]

    points = await build_digest(client, Parser(), chunks, target=40)

    assert not client.prompts
    assert [p["chunk_order"] for p in points] == list(range(30)), "an unsummarised chunk is left out"


async def test_a_long_document_is_read_in_windows_and_points_cite_real_chunks():
    client = ScriptedClient(every_other)
    chunks = [chunk(n + 100) for n in range(100)]

    points = await build_digest(client, Parser(), chunks, target=40)

    assert len(client.prompts) == 3
    assert "Write at most 16 points." in client.prompts[0]
    assert len(points) == 40
    # Window two's batch-local 1 is chunk 140: numbers are mapped back.
    assert {"text": "point 1", "chunk_order": 140} in points
    assert [p["chunk_order"] for p in points] == sorted(p["chunk_order"] for p in points)


async def test_a_number_outside_the_window_is_dropped():
    client = ScriptedClient(
        lambda numbers, count: json.dumps(
            {"points": [{"text": "x", "chunk_order": 99}, {"text": "y", "chunk_order": 2}]}
        )
    )

    points = await build_digest(client, Parser(), [chunk(n) for n in range(12)], target=10)

    assert points == [{"text": "y", "chunk_order": 1}]


async def test_a_failed_window_keeps_evenly_spread_summaries():
    client = ScriptedClient(lambda numbers, count: "not json")

    points = await build_digest(client, Parser(), [chunk(n) for n in range(50)], target=10)

    assert [p["text"] for p in points][:2] == ["summary 0", "summary 6"]  # 8 of window one, step 39/7
    assert len(points) == 10


def test_points_keep_the_figure_and_read_back_as_chunks():
    image = point_of(chunk(3, kind="image"))
    linked = point_of(chunk(4, linked_images=[7, 8]))
    assert image == {"text": "summary 3", "chunk_order": 3, "chunk_kind": "image"}
    assert linked["linked_image"] == 7

    back = as_chunks([image, linked], "a1")
    assert back[0].summary == "summary 3" and back[0].asset_id == "a1"
    assert back[0].chunk_metadata == {"kind": "image"}
    assert back[1].chunk_metadata == {"linked_images": [7]}
