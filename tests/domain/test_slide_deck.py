"""The pure parts of slide decks: the draft, the critic's edits, layouts,
figures, what is stored, and the .pptx drawn from the shared design."""

import io
import json

import pytest
from PIL import Image
from pptx import Presentation

from application.services.studio.slide_deck_pptx import (
    build_pptx,
    deck_shape,
    file_name,
    is_rtl,
    takeaway_cards,
)
from application.services.studio.slide_theme import THEMES, box, design, get_theme
from application.services.studio.SlideDeckService import (
    Draft,
    SlideDeckService,
    apply_edits,
    arrange,
    check_outline,
    consolidate,
    fit_layouts,
    new_facts,
    pick_figures,
    render_for_review,
    slide_range,
)
from data.models import SlideEdit, SlideOutline


def point(n, asset="a1", text=None, **extra):
    return {"bullet": text or f"Point {n}", "chunk_order": n, "asset_id": asset, **extra}


def outline(slides, takeaways=("K1", "K2", "K3"), title="Deck", subtitle="Sub"):
    return SlideOutline(title=title, subtitle=subtitle, slides=slides, takeaways=list(takeaways))


def draft_of(slides, items, **kw):
    return Draft.from_outline(outline(slides, **kw), items, other="More")


def edit(op, **fields):
    return SlideEdit(op=op, **fields)


# --- the draft and what is stored --------------------------------------------------------


def test_consolidate_merges_one_bullet_slides_and_places_loose_bullets_by_document():
    items = [point(1, "a"), point(2, "a"), point(3, "a"), point(4, "b"), point(5, "b"), point(6, "a"), point(7, "c")]
    draft = draft_of(
        [
            {"title": "A main", "members": [1, 2]},
            {"title": "A lone", "members": [3]},
            {"title": "B one", "members": [4]},
            {"title": "B two", "members": [5]},
        ],
        items,
    )
    consolidate(draft, items, "More")
    shape = {s.title: s.members for s in draft.slides}
    # 3 joins A's slide, the two B slides become one, loose 6 goes to A, 7 has no home.
    assert shape == {"A main": [1, 2, 3, 6], "B two": [5, 4], "More": [7]}


def test_consolidate_respects_the_layout_capacity():
    items = [point(n, "a") for n in range(1, 6)]
    draft = draft_of(
        [{"title": "Stat", "members": [1, 2, 3], "layout": "stat"}, {"title": "Lone", "members": [4]}], items
    )
    consolidate(draft, items, "More")
    # The stat slide is full (3), so the lone slide stays and takes the loose bullet.
    assert {s.title: s.members for s in draft.slides} == {"Stat": [1, 2, 3], "Lone": [4, 5]}


def test_bullets_are_ordered_slide_by_slide_and_none_is_lost():
    items = [point(n) for n in range(1, 5)]
    stored = arrange(draft_of([{"title": "A", "members": [3, 1, 99]}, {"title": "B", "members": [1, 2]}], items), items)

    assert [(i["slide"], i["chunk_order"]) for i in stored] == [("A", 3), ("A", 1), ("B", 2), ("More", 4)]
    assert stored[0]["deck_title"] == "Deck" and stored[0]["deck_takeaways"] == ["K1", "K2", "K3"]
    assert sum("deck_title" in i for i in stored) == 1
    assert [bool(i.get("slide_info")) for i in stored] == [True, False, True, True], "first of each slide"


def test_a_crowded_slide_continues_on_plain_slides():
    items = [point(n) for n in range(1, 8)]
    stored = arrange(draft_of([{"title": "A", "members": list(range(1, 8))}], items), items)

    assert [i["slide"] for i in stored] == ["A"] * 5 + ["A (2)"] * 2
    assert stored[5]["slide_info"] == {"layout": "bullets", "continued": True}


def test_working_fields_never_reach_the_stored_items():
    items = [point(1, source_summary="s", chunk_kind="image", linked_image=4), point(2)]
    stored = arrange(draft_of([{"title": "A", "members": [1, 2]}], items), items)

    assert not any(k in i for i in stored for k in ("source_summary", "chunk_kind", "linked_image"))


def test_arranging_again_moves_the_deck_fields_rather_than_copying_them():
    items = [point(1) | {"deck_title": "old", "deck_subtitle": "old", "deck_takeaways": ["old"]}, point(2)]
    stored = arrange(draft_of([{"title": "B", "members": [2]}], items, title="New"), items)

    assert sum("deck_title" in i for i in stored) == 1 and stored[0]["deck_title"] == "New"


def test_slide_titles_must_differ():
    with pytest.raises(ValueError):
        outline([{"title": "Same", "members": [1]}, {"title": "same ", "members": [2]}])


def test_an_unknown_layout_is_read_as_bullets_and_long_text_is_cut_not_refused():
    topic = outline([{"title": "A", "members": [1], "layout": "Hexagon", "kicker": "k" * 300}]).slides[0]

    assert topic.layout == "bullets" and len(topic.kicker) == 140


# --- layouts -----------------------------------------------------------------------------


def test_a_stat_slide_needs_its_number_in_a_bullet():
    items = [point(1, text="Sales rose 18% in May"), point(2), point(3, text="Costs fell"), point(4)]
    draft = draft_of(
        [
            {"title": "A", "members": [1, 2], "layout": "stat", "stat_value": "18%", "stat_label": "growth"},
            {"title": "B", "members": [3, 4], "layout": "stat", "stat_value": "40%", "stat_label": "made up"},
        ],
        items,
    )
    fit_layouts(draft, items)

    assert [s.layout for s in draft.slides] == ["stat", "bullets"]


def test_a_compare_slide_needs_two_labelled_sides():
    items = [point(n) for n in range(1, 7)]
    draft = draft_of(
        [
            {
                "title": "A",
                "members": [1, 2, 3],
                "layout": "compare",
                "left": [1],
                "left_label": "L",
                "right_label": "R",
            },
            {
                "title": "B",
                "members": [4, 5, 6],
                "layout": "compare",
                "left": [4, 5, 6],
                "left_label": "L",
                "right_label": "R",
            },
        ],
        items,
    )
    fit_layouts(draft, items)
    stored = arrange(draft, items)

    assert [s.layout for s in draft.slides] == ["compare", "bullets"]
    assert [i.get("column") for i in stored[:3]] == ["left", "right", "right"]


def test_a_quote_slide_puts_its_quote_first():
    items = [point(1), point(2, text="Short memorable line"), point(3)]
    draft = draft_of([{"title": "A", "members": [1, 2, 3], "layout": "quote", "quote_member": 2}], items)
    fit_layouts(draft, items)
    stored = arrange(draft, items)

    assert stored[0]["chunk_order"] == 2 and stored[0]["quote"] is True


# --- figures -------------------------------------------------------------------------------


def test_figures_come_from_cited_image_chunks_or_linked_figures_never_twice():
    items = [
        point(1, chunk_kind="image", source_summary="A bar chart of sales"),
        point(2),
        point(3, linked_image=9),
        point(4, linked_image=9),
        point(5),
        point(6),
    ]
    draft = draft_of(
        [
            {"title": "Chart", "members": [1, 2], "layout": "image"},
            {"title": "Linked", "members": [3]},
            {"title": "Same figure", "members": [4]},
            {"title": "None", "members": [5, 6], "layout": "image"},
        ],
        items,
    )
    pick_figures(draft, items)
    fit_layouts(draft, items)

    assert draft.slides[0].figure == {"asset_id": "a1", "chunk_order": 1, "caption": "A bar chart of sales"}
    assert draft.slides[1].figure["chunk_order"] == 9 and draft.slides[1].layout == "image"
    assert draft.slides[2].figure is None, "a figure is used once"
    assert draft.slides[3].layout == "bullets", "an image slide with no figure falls back"


def test_a_figure_takes_over_a_stat_slide_whose_bullets_point_at_it():
    items = [point(1, text="Revenue rose 18%", linked_image=7), point(2)]
    draft = draft_of(
        [{"title": "A", "members": [1, 2], "layout": "stat", "stat_value": "18%", "stat_label": "g"}], items
    )
    pick_figures(draft, items)
    fit_layouts(draft, items)

    assert draft.slides[0].layout == "image" and draft.slides[0].figure["chunk_order"] == 7


def test_at_most_four_figures():
    items = [point(n, chunk_kind="image") for n in range(1, 13)]
    draft = draft_of([{"title": f"S{n}", "members": [2 * n - 1, 2 * n], "layout": "image"} for n in range(1, 7)], items)
    pick_figures(draft, items)

    assert sum(s.figure is not None for s in draft.slides) == 4


# --- the critic's edits ----------------------------------------------------------------------


def six():
    items = [point(n, source_summary=f"Source {n} mentions 12 units and Oslo") for n in range(1, 7)]
    return items, draft_of([{"title": "A", "members": [1, 2, 3]}, {"title": "B", "members": [4, 5, 6]}], items)


def test_each_edit_changes_the_deck():
    items, draft = six()
    new, applied, rejected = apply_edits(
        draft,
        [
            edit("retitle", slide=1, text="Units grew in Oslo"),
            edit("set_kicker", slide=2, text="Context line"),
            edit("rewrite_bullet", bullet=2, text="Shorter point 2"),
            edit("move_bullet", bullet=3, to_slide=2),
            edit("drop_bullet", bullet=6),
            edit("rewrite_takeaway", takeaway=2, text="A real conclusion"),
        ],
        items,
    )

    assert rejected == [] and len(applied) == 6
    assert [s.title for s in new.slides] == ["Units grew in Oslo", "B"]
    assert new.slides[1].kicker == "Context line"
    assert new.text(items, 2) == "Shorter point 2"
    assert new.slides[0].members == [1, 2] and new.slides[1].members == [4, 5, 3]
    assert 6 in new.dropped and new.takeaways[1] == "A real conclusion"
    assert draft.slides[0].title == "A", "the draft given is not changed"


def test_slide_numbers_mean_the_deck_the_critic_saw():
    items = [point(n) for n in range(1, 7)]
    draft = draft_of([{"title": t, "members": [2 * i + 1, 2 * i + 2]} for i, t in enumerate("ABC")], items)
    new, applied, _ = apply_edits(
        draft, [edit("merge_into", slide=1, to_slide=2), edit("retitle", slide=3, text="C2")], items
    )

    assert [s.title for s in new.slides] == ["B", "C2"] and new.slides[0].members == [3, 4, 1, 2]


@pytest.mark.parametrize(
    "bad, reason",
    [
        (edit("retitle", slide=9, text="X"), "no such slide"),
        (edit("retitle", slide=1, text="B"), "title already used"),
        (edit("retitle", slide=1, text="x" * 81), "too long"),
        (edit("rewrite_bullet", bullet=40, text="X"), "no such bullet"),
        (edit("rewrite_bullet", bullet=1, text="Point 1 rose 75% in Paris"), "75, Paris"),
        (edit("move_bullet", bullet=1, to_slide=1), "already on that slide"),
        (edit("set_layout", slide=1, layout="stat"), "does not fit"),
        (edit("set_layout", slide=1, layout="hexagon"), "unknown layout"),
        (edit("rewrite_takeaway", takeaway=7, text="X"), "no such takeaway"),
        (edit("shuffle", slide=1), "unknown op"),
    ],
)
def test_an_edit_that_fails_its_check_is_rejected_with_the_reason(bad, reason):
    items, draft = six()
    new, applied, rejected = apply_edits(draft, [bad], items)

    assert applied == [] and len(rejected) == 1 and reason in rejected[0]


def test_an_edit_that_changes_nothing_is_not_counted_as_applied():
    # gemma4 proposed the same retitles and rewrites again after they were
    # applied; counted as applied, they kept the loop running for nothing.
    items, draft = six()
    new, applied, _ = apply_edits(draft, [edit("retitle", slide=1, text="Units grew")], items)
    _, again, rejected = apply_edits(new, [edit("retitle", slide=1, text="Units grew")], items)

    assert len(applied) == 1 and again == [] and "no change" in rejected[0]


def test_a_small_deck_gets_few_slides():
    assert slide_range(8) == (3, 4)
    assert slide_range(3) == (1, 1)
    assert slide_range(60) == (3, 10)
    sparse = outline([{"title": f"S{n}", "members": [n, n + 7] if n == 1 else [n]} for n in range(1, 8)])
    assert any("at most 4 topic slides" in p for p in check_outline(sparse, 8))


def test_a_rewrite_may_keep_the_sources_numbers_and_names():
    items, draft = six()
    _, applied, _ = apply_edits(draft, [edit("rewrite_bullet", bullet=1, text="Oslo sold 12 units")], items)

    assert len(applied) == 1


def test_new_facts_reads_arabic_digits_and_skips_the_first_word():
    assert new_facts("Sales rose ١٢ percent", "12 percent") == []
    assert new_facts("Revenue in Berlin", "revenue") == ["Berlin"]


def test_the_critic_cannot_drop_more_than_a_quarter():
    items = [point(n) for n in range(1, 9)]
    draft = draft_of([{"title": "A", "members": list(range(1, 9))}], items)
    new, applied, rejected = apply_edits(draft, [edit("drop_bullet", bullet=n) for n in range(1, 6)], items)

    assert len(new.dropped) == 2 and len(rejected) == 3


def test_a_slide_emptied_by_edits_disappears():
    items, draft = six()
    new, _, _ = apply_edits(draft, [edit("move_bullet", bullet=n, to_slide=2) for n in (1, 2, 3)], items)

    assert [s.title for s in new.slides] == ["B"]


def test_the_critic_sees_layouts_bullets_sources_and_numbered_takeaways():
    items, draft = six()
    text = render_for_review(draft, items)

    assert "Slide 1 [bullets]: A" in text and "2. Point 2\n     source: Source 2" in text
    assert "Takeaways:\n  1. K1" in text


def test_code_checks_the_structure():
    good = outline([{"title": "A", "members": [1, 2, 3]}, {"title": "B", "members": [4, 5, 6]}])
    assert check_outline(good, 6) == []

    crowded = outline([{"title": f"S{n}", "members": [n]} for n in range(1, 12)], takeaways=["K1"])
    problems = " ".join(check_outline(crowded, 30))
    assert "at most 10" in problems and "only one bullet" in problems and "at least 3 takeaways" in problems


# --- the loop, with scripted model answers ----------------------------------------------------


class Parser:
    """The real local prompts, without Langfuse."""

    def get(self, group, key, vars=None):
        import importlib

        module = importlib.import_module(f"application.prompts.locales.en.{group}")
        return getattr(module, key).format(**(vars or {}))


class ScriptedClient:
    """Answers outline and critique calls from two scripts, recording the prompts."""

    def __init__(self, outlines, critiques):
        self.outlines, self.critiques = list(outlines), list(critiques)
        self.outline_prompts, self.critique_prompts = [], []

    async def generate_text(self, prompt, **_):
        if "presentation editor reviewing a slide deck" in prompt:
            self.critique_prompts.append(prompt)
            answer = self.critiques.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return json.dumps(answer)
        self.outline_prompts.append(prompt)
        return json.dumps(self.outlines.pop(0))


def sourced(n):
    return point(n, source_summary=f"source {n}")


GOOD = {
    "title": "Deck",
    "subtitle": "Sub",
    "slides": [{"title": "A", "members": [1, 2, 3]}, {"title": "B", "members": [4, 5, 6]}],
    "takeaways": ["K1", "K2", "K3"],
}


def scores(value):
    return dict.fromkeys(("headlines", "focus", "concise", "fidelity", "flow", "takeaways"), value)


@pytest.fixture
def rounds(monkeypatch):
    from shared.utils import get_settings

    def set_rounds(n):
        monkeypatch.setattr(get_settings(), "STUDIO_SLIDES_REVIEW_ROUNDS", n)

    return set_rounds


async def test_a_deck_that_scores_well_takes_one_round_and_its_edits_still_apply(rounds):
    rounds(3)
    client = ScriptedClient(
        [GOOD], [{"scores": scores(5), "edits": [{"op": "retitle", "slide": 1, "text": "Better A"}]}]
    )

    stored = await SlideDeckService().finalize(client, Parser(), [sourced(n) for n in range(1, 7)])

    assert len(client.outline_prompts) == 1 and len(client.critique_prompts) == 1
    assert stored[0]["slide"] == "Better A"


async def test_edits_carry_from_round_to_round_without_a_new_outline(rounds):
    rounds(3)
    client = ScriptedClient(
        [GOOD],
        [
            {"scores": scores(3), "edits": [{"op": "retitle", "slide": 1, "text": "Round one"}]},
            {"scores": scores(3), "edits": [{"op": "drop_bullet", "bullet": 6}]},
            {"scores": scores(4), "edits": []},
        ],
    )

    stored = await SlideDeckService().finalize(client, Parser(), [sourced(n) for n in range(1, 7)])

    assert len(client.outline_prompts) == 1, "edits are applied, the outline is never redone"
    assert "Slide 1 [bullets]: Round one" in client.critique_prompts[1], "round two sees round one's deck"
    assert [i["chunk_order"] for i in stored] == [1, 2, 3, 4, 5]


async def test_a_round_with_no_usable_edit_ends_the_loop(rounds):
    rounds(5)
    client = ScriptedClient([GOOD], [{"scores": scores(2), "edits": [{"op": "retitle", "slide": 9, "text": "X"}]}] * 5)

    await SlideDeckService().finalize(client, Parser(), [sourced(n) for n in range(1, 7)])

    assert len(client.critique_prompts) == 1


async def test_repeated_edits_end_the_loop(rounds):
    rounds(5)
    same = {"scores": scores(2), "edits": [{"op": "set_kicker", "slide": 1, "text": "Again"}]}
    client = ScriptedClient([GOOD], [same] * 5)

    await SlideDeckService().finalize(client, Parser(), [sourced(n) for n in range(1, 7)])

    assert len(client.critique_prompts) == 2


async def test_the_loop_stops_at_the_round_limit(rounds):
    rounds(2)
    client = ScriptedClient(
        [GOOD],
        [{"scores": scores(2), "edits": [{"op": "set_kicker", "slide": 1, "text": f"K{n}"}]} for n in range(5)],
    )

    await SlideDeckService().finalize(client, Parser(), [sourced(n) for n in range(1, 7)])

    assert len(client.critique_prompts) == 2


async def test_a_failed_critique_keeps_the_deck(rounds):
    rounds(3)
    client = ScriptedClient([GOOD], [{"nonsense": True}] * 3)

    stored = await SlideDeckService().finalize(client, Parser(), [sourced(n) for n in range(1, 7)])

    assert [i["slide"] for i in stored] == ["A"] * 3 + ["B"] * 3


async def test_a_structural_fault_sends_the_outline_back_once(rounds):
    rounds(1)
    crowded = GOOD | {"takeaways": ["only one"]}
    client = ScriptedClient([crowded, GOOD], [{"scores": scores(5), "edits": []}])

    stored = await SlideDeckService().finalize(client, Parser(), [sourced(n) for n in range(1, 7)])

    assert len(client.outline_prompts) == 2 and "at least 3 takeaways" in client.outline_prompts[1]
    assert stored[0]["deck_takeaways"] == ["K1", "K2", "K3"]


async def test_no_rounds_means_no_critique(rounds):
    rounds(0)
    client = ScriptedClient([GOOD], [])

    stored = await SlideDeckService().finalize(client, Parser(), [sourced(n) for n in range(1, 7)])

    assert client.critique_prompts == [] and stored[0]["slide"] == "A"


# --- the shared design and the .pptx ----------------------------------------------------------


def laid_out_deck():
    items = [
        point(1, text="Revenue rose 18% to 4.2M", asset="r"),
        point(2, text="Accounts grew from 120 to 164", asset="r"),
        point(3, text="Q3 was the strongest quarter", asset="s"),
        point(4, text="Before: three days", asset="s"),
        point(5, text="After: four hours", asset="s"),
    ]
    items[0] |= {
        "slide": "Revenue grew 18%",
        "slide_info": {
            "layout": "stat",
            "kicker": "Wholesale led",
            "notes": "Open with the number.",
            "stat_value": "18%",
            "stat_label": "growth",
        },
        "deck_title": "Northwind in review",
        "deck_subtitle": "The year",
        "deck_takeaways": ["Wholesale leads", "Automation paid", "Keep delivery reliable", "Expand in spring"],
    }
    items[1] |= {"slide": "Revenue grew 18%"}
    items[2] |= {
        "slide": "Sales peaked in Q3",
        "slide_info": {"layout": "image", "figure": {"asset_id": "s", "chunk_order": 9, "caption": "Fig 2"}},
    }
    items[3] |= {
        "slide": "Orders got faster",
        "column": "left",
        "slide_info": {"layout": "compare", "left_label": "Before", "right_label": "After"},
    }
    items[4] |= {"slide": "Orders got faster", "column": "right"}
    return items


def png(width=40, height=20):
    out = io.BytesIO()
    Image.new("RGB", (width, height), "#3366cc").save(out, "PNG")
    return out.getvalue()


def texts(slide):
    return [shape.text_frame.text for shape in slide.shapes if shape.has_text_frame and shape.text_frame.text]


def test_deck_shape_reads_layouts_and_old_decks_alike():
    deck = deck_shape(laid_out_deck(), "Default", "More")
    assert [(s.title, s.layout) for s in deck.slides] == [
        ("Revenue grew 18%", "stat"),
        ("Sales peaked in Q3", "image"),
        ("Orders got faster", "compare"),
    ]
    assert deck.slides[0].stat_value == "18%" and deck.slides[1].figure["chunk_order"] == 9
    assert deck.agenda == [], "three topics are too few for an agenda"

    old = deck_shape([point(1) | {"slide": "A"}, point(2) | {"slide": "A"}], "Default", "More")
    assert old.slides[0].layout == "bullets" and old.title == "Default"

    loose = deck_shape([point(n) for n in range(1, 8)], "Default", "More")
    assert [s.title for s in loose.slides] == ["More", "More (2)"]


@pytest.mark.parametrize("theme", list(THEMES))
def test_the_pptx_is_drawn_in_each_theme(theme):
    data = build_pptx(laid_out_deck(), {"r": "report.pdf", "s": "strategy.pptx"}, theme, {("s", 9): png()})
    prs = Presentation(io.BytesIO(data))
    slides = list(prs.slides)

    # cover, three topics, takeaways
    assert len(slides) == 5
    assert abs(prs.slide_width / prs.slide_height - 16 / 9) < 0.01
    first_shape = slides[0].shapes[0]
    assert first_shape.shape_type == 13 and first_shape.width == prs.slide_width, "background picture at the back"

    assert "Northwind in review" in texts(slides[0])
    assert "18%" in texts(slides[1]) and "growth" in texts(slides[1])
    assert sum(s.shape_type == 13 for s in slides[2].shapes) == 2, "background and the figure"
    assert "Before" in texts(slides[3]) and "After" in texts(slides[3])
    assert "Wholesale leads" in texts(slides[4])

    notes = slides[1].notes_slide.notes_text_frame.text
    assert "Open with the number." in notes and "report.pdf" in notes

    run = slides[1].shapes[-1].text_frame.paragraphs[0].runs[0]
    assert run.font.name == get_theme(theme).font


def test_an_unknown_theme_is_the_default_and_a_missing_figure_is_skipped():
    data = build_pptx(laid_out_deck(), {}, "neon", {})
    prs = Presentation(io.BytesIO(data))

    assert sum(s.shape_type == 13 for s in list(prs.slides)[2].shapes) == 1


def test_a_long_deck_gets_an_agenda():
    items = [point(n) | {"slide": f"Topic {n}", "slide_info": {"layout": "bullets"}} for n in range(1, 5)]
    prs = Presentation(io.BytesIO(build_pptx(items, {})))

    assert "Agenda" in texts(list(prs.slides)[1])


def test_an_arabic_deck_reads_right_to_left_with_mirrored_boxes_and_arabic_labels():
    items = [
        point(1, text="ارتفعت المبيعات في الربع الثالث")
        | {
            "slide": "المبيعات",
            "slide_info": {"layout": "bullets"},
            "deck_title": "مراجعة العام",
            "deck_takeaways": ["الخلاصة"],
        },
        point(2, text="تحسّن التسليم") | {"slide": "المبيعات"},
    ]
    assert is_rtl(items)

    prs = Presentation(io.BytesIO(build_pptx(items, {})))
    topic = list(prs.slides)[1]
    body = [s for s in topic.shapes if s.has_text_frame and "ارتفعت" in s.text_frame.text][0]

    assert body.text_frame.paragraphs[0]._p.pPr.get("rtl") == "1"
    x, _, w, _ = box("bullets", "body", rtl=True)
    assert abs(body.left / prs.slide_width * 100 - x) < 0.1
    assert "أهم الخلاصات" in texts(list(prs.slides)[-1])


def test_takeaway_cards_sit_in_rows_of_three_and_four_as_two_by_two():
    assert len({round(y, 3) for _, y, _, _ in takeaway_cards(3)}) == 1
    four = takeaway_cards(4)
    assert len({round(y, 3) for _, y, _, _ in four}) == 2 and len({round(x, 3) for x, _, _, _ in four}) == 2
    five = takeaway_cards(5)
    assert five[3][0] > five[0][0], "a short last row is centred"


def test_the_design_endpoint_carries_everything_the_viewer_draws_from():
    shared = design()

    assert {t["id"] for t in shared["themes"]} == set(THEMES)
    assert shared["geometry"]["header"]["title"] == list(box("header", "title"))
    assert shared["labels"]["rtl"]["takeaways"] == "أهم الخلاصات"
    for theme in THEMES.values():
        for which in ("cover", "content", "section"):
            assert theme.art(which).is_file(), f"{theme.id}/{which} art is committed"


def test_the_file_name_is_safe_whatever_the_title():
    assert file_name("Cell biology: an overview!") == "Cell_biology_an_overview.pptx"
    assert file_name("العرض") == "slide_deck.pptx"
