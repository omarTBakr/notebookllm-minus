"""Generating study material from a notebook: the Studio panel's tiles.

`ArtifactService` holds what every generated kind shares — numbering
summaries within a batch, calling the model, translating what comes back into
citations that point at real chunks, and dropping what cannot be placed. Each
kind is a subclass declaring the three things that actually differ: the schema
to fill, the prompt to ask with, and the field the items arrive under.

A new generated tile belongs here as another subclass, not as another branch
in the task that drives the batching.
"""

from .ArtifactService import ITEMS_PER_BATCH, ArtifactService
from .DataTableService import DataTableService
from .DigestService import PointChunk, as_chunks, build_digest
from .FlashcardService import FlashcardService
from .InfographicService import InfographicService
from .MindMapService import MindMapService
from .QuizService import QuizService
from .ReportService import ReportService
from .SlideDeckService import SlideDeckService
from .StudioService import StartedGeneration, StudioService
from .SummaryService import SUMMARY_BATCH, summarise_chunks

__all__ = [
    "ITEMS_PER_BATCH",
    "ArtifactService",
    "DataTableService",
    "PointChunk",
    "as_chunks",
    "build_digest",
    "FlashcardService",
    "InfographicService",
    "MindMapService",
    "QuizService",
    "ReportService",
    "SlideDeckService",
    "StartedGeneration",
    "StudioService",
    "SUMMARY_BATCH",
    "summarise_chunks",
]
