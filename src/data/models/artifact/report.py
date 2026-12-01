"""A briefing report: points drawn from the notebook, then arranged into sections.

Built in two passes, like the mind map. Each batch of summaries yields
`ReportPoint`s, each citing a chunk, appended as they arrive so the report fills
while it is read. When every batch is in, one call sees all the points at once
and returns a `ReportOutline`: a title, an executive summary, and which section
each point belongs to. Only that pass sees the whole notebook.

List fields are required, for the reason flashcard.py gives.
"""

from pydantic import BaseModel, Field, field_validator


class ReportPoint(BaseModel):
    """One finding, and the chunk it came from."""

    heading: str = Field(..., min_length=1, max_length=120)
    text: str = Field(..., min_length=1, max_length=1200)
    # Batch-local summary number, translated to the real chunk by the
    # controller -- see Flashcard.chunk_order.
    chunk_order: int = Field(..., ge=0)


class ReportPointSet(BaseModel):
    """What one batch of summaries is expected to yield."""

    points: list[ReportPoint] = Field(...)

    model_config = {
        "json_schema_extra": {
            "example": {
                "points": [
                    {
                        "heading": "EXAMPLE ONLY - a short heading for the finding",
                        "text": "EXAMPLE ONLY - two or three sentences stating the finding itself",
                        "chunk_order": 1,
                    }
                ]
            }
        }
    }


class ReportSection(BaseModel):
    """One section of the report, naming its points by number."""

    heading: str = Field(..., min_length=1, max_length=100)
    members: list[int] = Field(..., min_length=1)


class ReportOutline(BaseModel):
    """The report's title, its summary, and how every point is grouped."""

    title: str = Field(..., min_length=1, max_length=160)
    summary: str = Field(..., min_length=1, max_length=1500)
    sections: list[ReportSection] = Field(..., min_length=1)

    @field_validator("sections")
    @classmethod
    def _headings_are_distinct(cls, sections):
        headings = [s.heading.strip().casefold() for s in sections]
        if len(set(headings)) != len(headings):
            raise ValueError("section headings must be distinct")
        return sections

    model_config = {
        "json_schema_extra": {
            "example": {
                "title": "EXAMPLE ONLY - the report's title",
                "summary": "EXAMPLE ONLY - three to five sentences on what the document establishes",
                "sections": [
                    {"heading": "EXAMPLE ONLY - section heading", "members": [1, 3, 4]},
                    {"heading": "EXAMPLE ONLY - another section", "members": [2, 5]},
                ],
            }
        }
    }
