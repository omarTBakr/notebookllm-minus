"""A slide deck: short bullets drawn from the notebook, then arranged into slides.

Built in two passes, like the report. Each batch of summaries yields
`SlidePoint`s -- one short bullet each, citing a chunk -- appended as they
arrive so the deck fills while it is read. When every batch is in, one call
sees every bullet at once and returns a `SlideOutline`: the deck's title, a
subtitle, which slide each bullet belongs on, and a few key takeaways.

The deck is meant to be plain: a title slide, one slide per topic, a closing
slide of takeaways. Short bullets are a schema limit, not only a prompt
request, because a slide with a paragraph on it is a report.

List fields are required, for the reason flashcard.py gives.
"""

from pydantic import BaseModel, Field, field_validator


class SlidePoint(BaseModel):
    """One bullet, and the chunk it came from."""

    bullet: str = Field(..., min_length=1, max_length=160)
    # Batch-local summary number, translated to the real chunk by the
    # controller -- see Flashcard.chunk_order.
    chunk_order: int = Field(..., ge=0)


class SlidePointSet(BaseModel):
    """What one batch of summaries is expected to yield."""

    points: list[SlidePoint] = Field(...)

    model_config = {
        "json_schema_extra": {
            "example": {
                "points": [
                    {"bullet": "EXAMPLE ONLY - one short idea from the summary", "chunk_order": 1},
                    {"bullet": "EXAMPLE ONLY - another short idea", "chunk_order": 2},
                ]
            }
        }
    }


#: Layouts a topic slide may ask for. Code checks each one fits its content
#: (see SlideDeckService.fit_layout) and falls back to "bullets" when not.
LAYOUTS = ("bullets", "stat", "image", "compare", "quote")


class SlideTopic(BaseModel):
    """One topic slide: its layout, a headline that states the point, its bullets.

    Only ``title`` and ``members`` are needed; everything else serves a layout
    and is empty when that layout is not used. Flat fields rather than nested
    objects, because a small model fills a flat object far more reliably.
    """

    title: str = Field(..., min_length=1, max_length=80)
    members: list[int] = Field(..., min_length=1)
    layout: str = "bullets"
    kicker: str = Field("", max_length=140)
    notes: str = Field("", max_length=600)
    # stat: one number and what it measures, taken from a member bullet.
    stat_value: str = Field("", max_length=16)
    stat_label: str = Field("", max_length=60)
    # compare: two labelled columns; `left` names the members in the first.
    left_label: str = Field("", max_length=40)
    right_label: str = Field("", max_length=40)
    left: list[int] = Field(default_factory=list)
    # quote: the member shown large, as a pull quote.
    quote_member: int = 0

    @field_validator("kicker", "notes", "stat_value", "stat_label", "left_label", "right_label", mode="before")
    @classmethod
    def _cut_to_fit(cls, value, info):
        # A kicker one word too long is not worth losing the whole outline.
        limit = cls.model_fields[info.field_name].metadata[0].max_length
        return str(value or "").strip()[:limit]

    @field_validator("left", mode="before")
    @classmethod
    def _members_only(cls, left):
        return [n for n in (left or []) if isinstance(n, int)]

    @field_validator("layout", mode="before")
    @classmethod
    def _known_layout(cls, layout):
        layout = str(layout or "").strip().lower()
        return layout if layout in LAYOUTS else "bullets"


class SlideOutline(BaseModel):
    """The deck's title and subtitle, its topic slides, and its takeaways."""

    title: str = Field(..., min_length=1, max_length=120)
    subtitle: str = Field(..., max_length=200)
    slides: list[SlideTopic] = Field(..., min_length=1)
    takeaways: list[str] = Field(..., min_length=1, max_length=5)

    @field_validator("slides")
    @classmethod
    def _titles_are_distinct(cls, slides):
        titles = [s.title.strip().casefold() for s in slides]
        if len(set(titles)) != len(titles):
            raise ValueError("slide titles must be distinct")
        return slides

    @field_validator("takeaways")
    @classmethod
    def _takeaways_are_short(cls, takeaways):
        kept = [t.strip() for t in takeaways if t.strip()]
        if not kept:
            raise ValueError("at least one takeaway is needed")
        if any(len(t) > 160 for t in kept):
            raise ValueError("each takeaway must be at most 160 characters")
        return kept

    model_config = {
        "json_schema_extra": {
            "example": {
                "title": "EXAMPLE ONLY - the deck's title",
                "subtitle": "EXAMPLE ONLY - one line on what the documents cover",
                "slides": [
                    {
                        "title": "EXAMPLE ONLY - a headline stating the point",
                        "kicker": "EXAMPLE ONLY - one line of context",
                        "layout": "bullets",
                        "members": [1, 3, 4],
                        "notes": "EXAMPLE ONLY - two sentences a presenter could say.",
                    },
                    {
                        "title": "EXAMPLE ONLY - another headline",
                        "kicker": "EXAMPLE ONLY - context",
                        "layout": "stat",
                        "members": [2, 5],
                        "stat_value": "40%",
                        "stat_label": "EXAMPLE ONLY - what the number measures",
                        "notes": "EXAMPLE ONLY - what to say.",
                    },
                ],
                "takeaways": [
                    "EXAMPLE ONLY - the most important point",
                    "EXAMPLE ONLY - the second most important point",
                    "EXAMPLE ONLY - the third",
                ],
            }
        }
    }


#: What a reviewer's edit may do. Each is applied by code (apply_edits), after
#: checks, so a review changes the deck directly instead of asking for a new one.
EDIT_OPS = (
    "retitle",
    "set_kicker",
    "rewrite_bullet",
    "move_bullet",
    "drop_bullet",
    "merge_into",
    "set_layout",
    "rewrite_takeaway",
)


class CritiqueScores(BaseModel):
    """The reviewer's rubric, each 1 (poor) to 5 (nothing to fix).

    One score per area of the blueprint (SlideDeckService.BLUEPRINT).
    """

    headlines: int
    focus: int
    concise: int
    fidelity: int
    flow: int
    takeaways: int
    language: int

    @field_validator("*", mode="before")
    @classmethod
    def _one_to_five(cls, score):
        # A 0 or a 10 is a scale misread, not a reason to lose the review.
        try:
            return max(1, min(5, round(float(score))))
        except (TypeError, ValueError):
            return 3

    def average(self) -> float:
        values = list(self.model_dump().values())
        return sum(values) / len(values)


def _rule_id(value) -> str:
    """'b1', ' B1 ', 'B1 (concise)' -> 'B1'."""
    text = str(value or "").strip().upper()
    return text[:2] if len(text) >= 2 and text[0].isalpha() and text[1].isdigit() else text[:8]


class Finding(BaseModel):
    """One blueprint rule the deck breaks, as the critic (or code) sees it."""

    rule: str
    slide: int = 0
    problem: str = ""

    @field_validator("rule", mode="before")
    @classmethod
    def _clean_rule(cls, value):
        return _rule_id(value)

    @field_validator("problem", mode="before")
    @classmethod
    def _short(cls, value):
        return str(value or "")[:200]


class SlideEdit(BaseModel):
    """One change to the deck. Which fields matter depends on ``op``:

    - retitle / set_kicker: slide, text
    - rewrite_bullet: bullet, text
    - move_bullet: bullet, to_slide
    - drop_bullet: bullet
    - merge_into: slide (removed), to_slide (receives its bullets)
    - set_layout: slide, layout
    - rewrite_takeaway: takeaway, text
    """

    op: str
    rule: str
    # Every field is required, 0 or "" where the op does not use it: a field
    # with a default is one gemma4 leaves out, and an edit without its bullet
    # number cannot be applied.
    slide: int
    bullet: int
    takeaway: int
    to_slide: int
    text: str
    layout: str

    @field_validator("rule", mode="before")
    @classmethod
    def _clean_rule(cls, value):
        return _rule_id(value)


class SlideCritique(BaseModel):
    """A reviewer's verdict against the blueprint: the rules broken, scores per
    area, and the edits to make, each naming the rule it fixes."""

    findings: list[Finding] = Field(...)
    scores: CritiqueScores
    edits: list[SlideEdit] = Field(...)

    model_config = {
        "json_schema_extra": {
            "example": {
                "findings": [
                    {"rule": "S1", "slide": 2, "problem": "EXAMPLE ONLY - the title is a topic, not a claim"},
                    {"rule": "B1", "slide": 3, "problem": "EXAMPLE ONLY - bullet 7 has 19 words"},
                ],
                "scores": {
                    "headlines": 3,
                    "focus": 4,
                    "concise": 3,
                    "fidelity": 5,
                    "flow": 4,
                    "takeaways": 3,
                    "language": 5,
                },
                "edits": [
                    {
                        "op": "retitle",
                        "rule": "S1",
                        "slide": 2,
                        "bullet": 0,
                        "takeaway": 0,
                        "to_slide": 0,
                        "text": "EXAMPLE ONLY - a headline stating the point",
                        "layout": "",
                    },
                    {
                        "op": "rewrite_bullet",
                        "rule": "B1",
                        "slide": 3,
                        "bullet": 7,
                        "takeaway": 0,
                        "to_slide": 0,
                        "text": "EXAMPLE ONLY - a shorter bullet",
                        "layout": "",
                    },
                    {
                        "op": "move_bullet",
                        "rule": "S3",
                        "slide": 3,
                        "bullet": 4,
                        "takeaway": 0,
                        "to_slide": 5,
                        "text": "",
                        "layout": "",
                    },
                ],
            }
        }
    }
