"""A document's digest: its key points, each citing the chunk it came from.

Built once per document (DigestService): at ingest by the last summary batch,
or by Studio for a document that has none. Every Studio tile generates from
the digests instead of walking every chunk summary, so a 694-chunk book costs
a few generation calls per tile rather than seventy.

Two shapes live here, for the reason data/models/artifact gives:

- `DigestPoint` / `DigestPointSet` are the contract with the model: one map
  call over a window of chunk summaries returns them. Fields are required, as
  flashcard.py explains.
- `DocumentDigest` is the row: the points with their real chunk numbers and
  the figure each cited chunk is or links to, so a slide can still show it.
"""

from datetime import datetime
from typing import Optional

from bson.objectid import ObjectId
from pydantic import BaseModel, ConfigDict, Field

from .project import utcnow


class DigestPoint(BaseModel):
    """One key point, and the summary (by its batch-local number) it came from."""

    text: str = Field(..., min_length=1, max_length=300)
    chunk_order: int = Field(..., ge=0)


class DigestPointSet(BaseModel):
    """What one window of chunk summaries is expected to yield."""

    points: list[DigestPoint] = Field(...)

    model_config = {
        "json_schema_extra": {
            "example": {
                "points": [
                    {"text": "EXAMPLE ONLY - one key fact, with its numbers and names", "chunk_order": 1},
                    {"text": "EXAMPLE ONLY - another key fact", "chunk_order": 4},
                ]
            }
        }
    }


class DigestStatus:
    BUILDING = "building"
    READY = "ready"


class DocumentDigest(BaseModel):
    """The stored digest of one document."""

    model_config = ConfigDict(arbitrary_types_allowed=True, populate_by_name=True)

    id: Optional[ObjectId] = Field(default_factory=ObjectId, alias="_id")

    asset_id: str = Field(..., max_length=200)
    # The notebook's business id (the chat id), as Artifact.chat_id holds.
    project_id: str = Field(..., max_length=200)
    language: str = Field(default="", max_length=10)
    # How many chunks the document had when the digest was made: a different
    # count means the document changed and the digest is stale.
    chunk_count: int = Field(default=0, ge=0)
    status: str = Field(default=DigestStatus.BUILDING, max_length=20)
    # [{text, chunk_order, chunk_kind, linked_image}], in chunk order.
    points: list[dict] = Field(default_factory=list)

    created_at: datetime = Field(default_factory=utcnow)

    def ready_for(self, chunk_count: int) -> bool:
        return self.status == DigestStatus.READY and self.chunk_count == chunk_count and bool(self.points)
