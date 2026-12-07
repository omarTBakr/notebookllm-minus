"""An infographic: facts drawn from the notebook, then laid out as one tall poster.

Built in two passes, like the report. Each batch of summaries yields
`InfoFact`s -- one short fact each, citing a chunk, with the number or date it
turns on kept apart -- appended as they arrive so the poster fills while it is
read. When every batch is in, one call sees every fact at once and returns an
`InfographicOutline`: a title, a subtitle, a takeaway, and blocks (stats, a
chart, a timeline, steps, a comparison, points) naming their facts by number.

Code decides which blocks the facts can actually carry (see
InfographicService.fit_blocks): the model proposes a chart, code keeps it only
when three or more of its facts hold a number in the same unit, and the bar
lengths are computed from those numbers -- the model never gives a bar value.

Flat, required fields throughout, for the reason flashcard.py gives: a small
model fills a flat object far more reliably, and a defaulted list field is one
it may leave out.
"""

from pydantic import BaseModel, Field, field_validator

#: What a fact is, as the batch call labels it.
FACT_KINDS = ("stat", "date", "step", "point")

#: Blocks a poster may hold.
BLOCK_TYPES = ("stats", "chart", "timeline", "steps", "compare", "points")


class InfoFact(BaseModel):
    """One short fact, the number or date it turns on, and the chunk it came from."""

    text: str = Field(..., min_length=1, max_length=160)
    kind: str = Field(...)
    # The number exactly as the source writes it ("18%", "$549k"), or "".
    value: str = Field(..., max_length=40)
    # What the number measures, in a few words, or "".
    label: str = Field(..., max_length=60)
    # The year or date as the source writes it, or "".
    date: str = Field(..., max_length=40)
    # Batch-local summary number, translated to the real chunk by the
    # controller -- see Flashcard.chunk_order.
    chunk_order: int = Field(..., ge=0)

    @field_validator("kind")
    @classmethod
    def _known_kind(cls, kind: str) -> str:
        kind = kind.strip().lower()
        return kind if kind in FACT_KINDS else "point"


class InfoFactSet(BaseModel):
    """What one batch of summaries is expected to yield."""

    facts: list[InfoFact] = Field(...)

    model_config = {
        "json_schema_extra": {
            "example": {
                "facts": [
                    {
                        "text": "EXAMPLE ONLY - a fact that turns on a number",
                        "kind": "stat",
                        "value": "EXAMPLE ONLY - 40%",
                        "label": "EXAMPLE ONLY - what the number measures",
                        "date": "",
                        "chunk_order": 1,
                    },
                    {
                        "text": "EXAMPLE ONLY - something that happened at a date",
                        "kind": "date",
                        "value": "",
                        "label": "",
                        "date": "EXAMPLE ONLY - 1999",
                        "chunk_order": 2,
                    },
                ]
            }
        }
    }


class InfoBlock(BaseModel):
    """One block of the poster, naming its facts by number."""

    type: str = Field(...)
    heading: str = Field(..., min_length=1, max_length=80)
    members: list[int] = Field(..., min_length=1)
    # Only for "compare"; empty otherwise.
    left_label: str = Field(..., max_length=40)
    right_label: str = Field(..., max_length=40)
    left_members: list[int] = Field(...)

    @field_validator("type")
    @classmethod
    def _known_type(cls, kind: str) -> str:
        kind = kind.strip().lower()
        return kind if kind in BLOCK_TYPES else "points"


class InfographicOutline(BaseModel):
    """The poster's title, subtitle, takeaway and blocks."""

    title: str = Field(..., min_length=1, max_length=90)
    subtitle: str = Field(..., max_length=180)
    takeaway: str = Field(..., max_length=220)
    blocks: list[InfoBlock] = Field(..., min_length=1)

    model_config = {
        "json_schema_extra": {
            "example": {
                "title": "EXAMPLE ONLY - a headline stating the main point",
                "subtitle": "EXAMPLE ONLY - one line on what the documents cover",
                "takeaway": "EXAMPLE ONLY - the one conclusion to remember",
                "blocks": [
                    {
                        "type": "stats",
                        "heading": "EXAMPLE ONLY - block heading",
                        "members": [1, 4],
                        "left_label": "",
                        "right_label": "",
                        "left_members": [],
                    },
                    {
                        "type": "compare",
                        "heading": "EXAMPLE ONLY - another heading",
                        "members": [2, 3, 5, 6],
                        "left_label": "EXAMPLE ONLY - before",
                        "right_label": "EXAMPLE ONLY - after",
                        "left_members": [2, 3],
                    },
                ],
            }
        }
    }
