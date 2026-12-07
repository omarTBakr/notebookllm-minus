"""The pure parts of infographics: which blocks the facts can carry, what code
checks in the words, the one repair round, and what is stored."""

import importlib
import json

import pytest

from application.services.studio.InfographicService import (
    InfographicService,
    arrange,
    check_poster,
    fit_blocks,
    number_of,
    settle,
    year_of,
)
from application.services.studio.text_checks import unit_of
from data.models import InfographicOutline


def fact(n, text=None, kind="point", value="", label="", date="", asset="a1"):
    return {
        "text": text or f"Fact number {n}",
        "kind": kind,
        "value": value,
        "label": label,
        "date": date,
        "chunk_order": n,
        "asset_id": asset,
    }


def block(type, members, heading=None, left_label="", right_label="", left_members=()):
    return {
        "type": type,
        "heading": heading or type.title(),
        "members": list(members),
        "left_label": left_label,
        "right_label": right_label,
        "left_members": list(left_members),
    }


def outline(blocks, title="Sales grew fast", subtitle="What the reports cover", takeaway="Growth came from online"):
    return InfographicOutline(title=title, subtitle=subtitle, takeaway=takeaway, blocks=blocks)


STATS = [
    fact(1, "Revenue grew 18% in a year", "stat", "18%", "revenue growth"),
    fact(2, "Online share reached 40%", "stat", "40%", "online share"),
    fact(3, "Returns fell to 7%", "stat", "7%", "returns"),
    fact(4, "Profit was $549k", "stat", "$549k", "profit"),
]


# --- what a fact holds ------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, unit",
    [("18%", "percent"), ("٢٠٪", "percent"), ("$549k", "usd"), ("3 million euros", "eur"), ("120 stores", "count")],
)
def test_unit_of(text, unit):
    assert unit_of(text) == unit


def test_number_of_scales_and_skips_bare_years():
    assert number_of(fact(1, value="$549k")) == (549000.0, "usd")
    assert number_of(fact(1, value="1998")) is None, "a year is a date, not a quantity"
    assert number_of(fact(1, "Stores rose to 120", kind="stat")) == (120.0, "count")
    assert number_of(fact(1, "Stores rose to 120", kind="point")) is None


def test_year_of_reads_the_date_or_a_dated_fact():
    assert year_of(fact(1, date="March 2021")) == 2021
    assert year_of(fact(1, "Founded in ١٩٩٨", kind="date")) == 1998
    assert year_of(fact(1, "Founded in 1998", kind="point")) is None


# --- which blocks the facts can carry -----------------------------------------------------


def test_stats_keep_only_facts_with_a_number_and_at_most_one_block():
    items = STATS + [fact(5), fact(6, "Margin 12%", "stat", "12%")]
    fit = fit_blocks(outline([block("stats", [1, 5, 2]), block("stats", [3, 6])]), items)

    assert [(b.type, b.members) for b in fit.blocks] == [("stats", [1, 2]), ("points", [3, 6])]
    assert "already has its stats" in fit.refused[0]
    assert 5 in fit.leftover, "a fact without a number goes back to the pool"


def test_a_chart_needs_three_numbers_in_one_unit():
    fit = fit_blocks(outline([block("chart", [1, 2, 4])]), STATS)
    assert fit.blocks[0].type == "points", "two percentages and a dollar amount are not one axis"
    assert "same unit" in fit.refused[0]

    fit = fit_blocks(outline([block("chart", [1, 2, 3, 4])]), STATS)
    assert (fit.blocks[0].type, fit.blocks[0].members) == ("chart", [1, 2, 3])
    assert fit.leftover == [4]


def test_a_timeline_is_sorted_and_needs_three_years():
    items = [fact(1, date="2010"), fact(2, date="1998"), fact(3, date="2004"), fact(4)]
    fit = fit_blocks(outline([block("timeline", [1, 2, 3, 4])]), items)
    assert (fit.blocks[0].type, fit.blocks[0].members) == ("timeline", [2, 3, 1])

    fit = fit_blocks(outline([block("timeline", [1, 4])]), items)
    assert fit.blocks[0].type == "points" and "1 of its facts have a year" in fit.refused[0]


def test_steps_need_three():
    items = [fact(n) for n in range(1, 4)]
    assert fit_blocks(outline([block("steps", [1, 2, 3])]), items).blocks[0].type == "steps"
    assert fit_blocks(outline([block("steps", [1, 2])]), items).blocks[0].type == "points"


def test_a_comparison_needs_labels_and_two_facts_a_side():
    items = [fact(n) for n in range(1, 6)]
    good = block("compare", [1, 2, 3, 4], left_label="Before", right_label="After", left_members=[1, 2])
    fit = fit_blocks(outline([good]), items)
    assert fit.blocks[0].type == "compare" and fit.blocks[0].left == {1, 2}

    lopsided = good | {"left_members": [1]}
    assert fit_blocks(outline([lopsided]), items).blocks[0].type == "points"
    unlabelled = good | {"right_label": ""}
    assert fit_blocks(outline([unlabelled]), items).blocks[0].type == "points"


def test_a_fact_sits_in_its_first_block_and_numbers_out_of_range_are_ignored():
    items = [fact(n) for n in range(1, 6)]
    fit = fit_blocks(outline([block("points", [1, 2, 9]), block("points", [2, 3])]), items)
    assert [b.members for b in fit.blocks] == [[1, 2], [3]]
    assert fit.leftover == [4, 5]


def test_a_poster_holds_at_most_six_blocks():
    items = [fact(n) for n in range(1, 9)]
    fit = fit_blocks(outline([block("points", [n], heading=f"H{n}") for n in range(1, 9)]), items)
    assert len(fit.blocks) == 6 and fit.leftover == [7, 8]


# --- what code checks in the words -------------------------------------------------------


def test_the_checks_find_wrong_language_invented_numbers_and_long_titles():
    items = STATS
    poster = outline(
        [block("stats", [1, 2]), block("points", [3, 4])],
        title="Revenue grew because online sales grew",
        takeaway="الأرباح تضاعفت ثلاث مرات بنسبة 300%",
    )
    found = check_poster(poster, fit_blocks(poster, items), items, "ar")

    assert any("title is not in Arabic" in line for line in found)
    assert any("300%" in line for line in found), "a number no fact gives"
    assert not any("takeaway is not in" in line for line in found)


def test_a_good_poster_has_no_problems():
    poster = outline([block("stats", [1, 2]), block("points", [3, 4])])
    assert check_poster(poster, fit_blocks(poster, STATS), STATS, "en") == []


def test_settle_replaces_a_bad_title_and_drops_a_bad_takeaway():
    poster = outline([block("stats", [1, 2], heading="Key numbers")], title="Sales up 90%", takeaway="Profit hit $2M")
    header = settle(poster, fit_blocks(poster, STATS), STATS, "en")
    assert header == {"title": "Key numbers", "subtitle": "What the reports cover", "takeaway": ""}


# --- what is stored ----------------------------------------------------------------------


def test_arrange_stamps_blocks_numbers_sides_and_the_header():
    items = STATS + [fact(5), fact(6), fact(7), fact(8), fact(9)]
    poster = outline(
        [
            block("chart", [1, 2, 3], heading="Rates"),
            block("compare", [5, 6, 7, 8], left_label="Old", right_label="New", left_members=[5, 6]),
        ]
    )
    fit = fit_blocks(poster, items)
    stored = arrange(items, fit, settle(poster, fit, items, "en"), "en", "More")

    assert [(i["chunk_order"], i["block"], i["block_type"]) for i in stored] == [
        (1, 0, "chart"),
        (2, 0, "chart"),
        (3, 0, "chart"),
        (5, 1, "compare"),
        (6, 1, "compare"),
        (7, 1, "compare"),
        (8, 1, "compare"),
        (4, 2, "points"),
        (9, 2, "points"),
    ]
    assert (stored[0]["number"], stored[0]["unit"]) == (18.0, "percent")
    assert [i["side"] for i in stored[3:7]] == ["left", "left", "right", "right"]
    assert stored[0]["info_title"] == "Sales grew fast" and stored[0]["info_language"] == "en"
    assert [b["heading"] for b in stored[0]["info_blocks"]] == ["Rates", "Compare", "More"]
    assert "info_title" not in stored[1]


# --- the outline and the one repair round ---------------------------------------------------


class Parser:
    """The real local prompts, without Langfuse."""

    def __init__(self, lang="en"):
        self.lang = lang

    def get(self, group, key, vars=None):
        module = importlib.import_module(f"application.prompts.locales.{self.lang}.{group}")
        return getattr(module, key).format(**(vars or {}))


class ScriptedClient:
    def __init__(self, *answers):
        self.answers, self.prompts = list(answers), []

    async def generate_text(self, prompt, **_):
        self.prompts.append(prompt)
        return json.dumps(self.answers.pop(0))


GOOD = {
    "title": "Sales grew fast",
    "subtitle": "What the reports cover",
    "takeaway": "Growth came from online",
    "blocks": [block("stats", [1, 2], heading="Key numbers"), block("points", [3, 4], heading="Details")],
}


async def test_a_clean_outline_is_asked_for_once():
    client = ScriptedClient(GOOD)
    stored = await InfographicService().finalize(client, Parser(), STATS)

    assert len(client.prompts) == 1
    assert "(stat) Revenue grew 18% in a year" in client.prompts[0]
    assert stored[0]["info_blocks"][0]["type"] == "stats"


async def test_problems_are_sent_back_once_and_the_better_outline_kept():
    bad = GOOD | {"title": "Sales grew 95% in one year"}
    client = ScriptedClient(bad, GOOD)
    stored = await InfographicService().finalize(client, Parser(), STATS)

    assert len(client.prompts) == 2
    assert "95%" in client.prompts[1] and "fix every one" in client.prompts[1]
    assert stored[0]["info_title"] == "Sales grew fast"


async def test_a_worse_repair_keeps_the_first_outline_and_code_settles_the_rest():
    bad = GOOD | {"title": "Sales grew 95% in one year"}
    worse = bad | {"takeaway": "Profit tripled to $9M", "blocks": [block("chart", [1, 4])]}
    client = ScriptedClient(bad, worse)
    stored = await InfographicService().finalize(client, Parser(), STATS)

    assert len(client.prompts) == 2
    assert stored[0]["info_title"] == "Key numbers", "the invented number gives way to a heading"
    assert stored[0]["info_takeaway"] == "Growth came from online"


async def test_a_failed_outline_keeps_the_facts():
    client = ScriptedClient(*[{"nonsense": True}] * 5)
    assert await InfographicService().finalize(client, Parser(), STATS) is None


async def test_an_arabic_poster_is_asked_for_and_checked_in_arabic():
    items = [
        fact(1, "نمت الإيرادات 18%", "stat", "18%"),
        fact(2, "بلغت الحصة 40%", "stat", "40%"),
        fact(3, "افتتاح متجر Kelby", date="1998"),
    ]
    english = {
        "title": "Revenue grew strongly",
        "subtitle": "",
        "takeaway": "",
        "blocks": [block("stats", [1, 2], heading="أهم الأرقام")],
    }
    arabic = english | {"title": "نمو قوي في الإيرادات"}
    client = ScriptedClient(english, arabic)

    stored = await InfographicService().finalize(client, Parser("ar"), items)

    assert "رتّبها في ملصق" in client.prompts[0]
    assert "not in Arabic" in client.prompts[1]
    assert stored[0]["info_title"] == "نمو قوي في الإيرادات" and stored[0]["info_language"] == "ar"
