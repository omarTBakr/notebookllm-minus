"""A data table: facts drawn from the notebook, then pivoted into columns.

Each batch yields `TableFact`s -- one value of one attribute of one subject,
citing a chunk -- appended as they arrive, so a long-format table fills while it
is read. When every batch is in, one call sees every attribute name at once and
returns `TableColumns`: which names mean the same thing, under one column
heading. The pivot to rows by columns is done in code, so every cell keeps the
citation of the fact it came from.

List fields are required, for the reason flashcard.py gives.
"""

from pydantic import BaseModel, Field, field_validator


class TableFact(BaseModel):
    """One value of one attribute of one subject, and the chunk it came from."""

    subject: str = Field(..., min_length=1, max_length=120)
    attribute: str = Field(..., min_length=1, max_length=80)
    value: str = Field(..., min_length=1, max_length=300)
    chunk_order: int = Field(..., ge=0)


class TableFactSet(BaseModel):
    """What one batch of summaries is expected to yield."""

    facts: list[TableFact] = Field(...)

    model_config = {
        "json_schema_extra": {
            "example": {
                "facts": [
                    {
                        "subject": "EXAMPLE ONLY - the thing the row is about",
                        "attribute": "EXAMPLE ONLY - what is measured or stated",
                        "value": "EXAMPLE ONLY - the value, as the source gives it",
                        "chunk_order": 1,
                    }
                ]
            }
        }
    }


class TableColumn(BaseModel):
    """One column heading, and the attribute names (by number) it gathers."""

    heading: str = Field(..., min_length=1, max_length=60)
    members: list[int] = Field(..., min_length=1)


class TableColumns(BaseModel):
    """Which attribute names become which columns. Names left out are dropped."""

    columns: list[TableColumn] = Field(..., min_length=1, max_length=12)

    @field_validator("columns")
    @classmethod
    def _headings_are_distinct(cls, columns):
        headings = [c.heading.strip().casefold() for c in columns]
        if len(set(headings)) != len(headings):
            raise ValueError("column headings must be distinct")
        return columns

    model_config = {
        "json_schema_extra": {
            "example": {
                "columns": [
                    {"heading": "EXAMPLE ONLY - column heading", "members": [1, 4]},
                    {"heading": "EXAMPLE ONLY - another column", "members": [2]},
                ]
            }
        }
    }
