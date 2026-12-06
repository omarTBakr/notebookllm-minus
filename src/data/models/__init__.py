from .artifact import (
    Artifact,
    ChunkSummary,
    Flashcard,
    FlashcardSet,
    InfoFactSet,
    InfographicOutline,
    MindMapBranch,
    MindMapNode,
    MindMapNodeSet,
    MindMapOutline,
    QuizQuestion,
    QuizSet,
    ReportOutline,
    ReportPointSet,
    SlideCritique,
    SlideEdit,
    SlideOutline,
    SlidePointSet,
    SummarySet,
    TableColumns,
    TableFactSet,
)
from .asset import Asset
from .conversation import AuthSession, Chat, Message, PersonalUserInfo, Session, User
from .data_chunk import DataChunk
from .digest import DigestPointSet, DigestStatus, DocumentDigest
from .ingest import IngestBatch, IngestRun
from .project import Project
from .task_execution import TaskExecution, summarize_result


def ArtifactModel(db):
    """Study material generated from a notebook's documents."""
    return db.artifacts()


def DigestModel(db):
    """Each document's digest: its key points, made once, read by Studio."""
    return db.digests()


def AssetModel(db):
    return db.assets()


def ChunkModel(db):
    return db.chunks()


def ChatModel(db):
    return db.chats()


def MessageModel(db):
    return db.messages()


def SessionModel(db):
    return db.sessions()


def UserModel(db):
    return db.users()


def ProjectModel(db):
    return db.projects()


def IngestBatchModel(db):
    """Parsed pages held between the stages of one ingestion."""
    return db.ingest_batches()


def TaskModel(db):
    return db.tasks()


__all__ = [
    "AuthSession",
    "ArtifactModel",
    "AssetModel",
    "DigestModel",
    "DigestPointSet",
    "DigestStatus",
    "DocumentDigest",
    "ChunkModel",
    "ChatModel",
    "MessageModel",
    "SessionModel",
    "UserModel",
    "ProjectModel",
    "IngestBatchModel",
    "TaskModel",
    "Artifact",
    "Asset",
    "Chat",
    "ChunkSummary",
    "DataChunk",
    "Flashcard",
    "FlashcardSet",
    "MindMapBranch",
    "MindMapNode",
    "MindMapNodeSet",
    "MindMapOutline",
    "Message",
    "PersonalUserInfo",
    "Project",
    "QuizQuestion",
    "QuizSet",
    "InfoFactSet",
    "InfographicOutline",
    "ReportOutline",
    "ReportPointSet",
    "SlideOutline",
    "SlidePointSet",
    "SlideCritique",
    "SlideEdit",
    "Session",
    "TableColumns",
    "TableFactSet",
    "SummarySet",
    "TaskExecution",
    "IngestBatch",
    "IngestRun",
    "User",
    "summarize_result",
]
