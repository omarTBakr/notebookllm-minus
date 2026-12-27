"""MongoDB + Qdrant implementation of DbProvider.

Document repositories are backed by MongoDB via Motor.
The vector repository is backed by Qdrant (embedded or server).
"""

from motor.motor_asyncio import AsyncIOMotorClient

from shared.enums import DistanceMethod, IndexType
from shared.exceptions import DbConnectionError
from shared.utils import get_logger
from shared.utils.config import Settings

from ..interfaces.app_settings_repository import AppSettingsRepository
from ..interfaces.artifact_repository import ArtifactRepository
from ..interfaces.asset_repository import AssetRepository
from ..interfaces.auth_session_repository import AuthSessionRepository
from ..interfaces.chat_repository import ChatRepository
from ..interfaces.chunk_repository import ChunkRepository
from ..interfaces.digest_repository import DigestRepository
from ..interfaces.ingest_batch_repository import IngestBatchRepository
from ..interfaces.message_repository import MessageRepository
from ..interfaces.project_repository import ProjectRepository
from ..interfaces.provider import DbProvider
from ..interfaces.session_repository import SessionRepository
from ..interfaces.task_repository import TaskRepository
from ..interfaces.user_repository import UserRepository
from ..interfaces.vector_repository import VectorRepository
from .app_settings_repository import MongoAppSettingsRepository
from .artifact_repository import MongoArtifactRepository
from .asset_repository import MongoAssetRepository
from .auth_session_repository import MongoAuthSessionRepository
from .chat_repository import MongoChatRepository
from .chunk_repository import MongoChunkRepository
from .digest_repository import MongoDigestRepository
from .ingest_batch_repository import MongoIngestBatchRepository
from .message_repository import MongoMessageRepository
from .project_repository import MongoProjectRepository
from .session_repository import MongoSessionRepository
from .task_repository import MongoTaskRepository
from .user_repository import MongoUserRepository
from .vector_repository import QdrantVectorRepository


class MongoProvider(DbProvider):
    """DbProvider: documents in MongoDB, vectors in Qdrant."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.client: AsyncIOMotorClient | None = None
        self.db = None
        self.logger = get_logger(type(self).__module__)

        self._vector_repo = QdrantVectorRepository(
            # Embedded mode is not configurable (VECTOR_DB_PATH is not a setting);
            # Qdrant is reached by url.
            path=None,
            url=settings.vector_db_url,
            api_key=settings.VECTOR_DB_API_KEY,
            distance_method=DistanceMethod(settings.VECTOR_DB_DISTANCE_METHOD),
            index_type=IndexType(settings.VECTOR_DB_INDEX_TYPE),
        )

    # --- lifecycle -----------------------------------------------------------

    async def connect(self) -> None:
        if self.client is not None:
            return
        try:
            self.client = AsyncIOMotorClient(self.settings.mongo_uri)
            self.db = self.client[self.settings.MONGO_DB_NAME]
            await self.client.admin.command("ping")
            self.logger.info("Connected to MongoDB (database=%s)", self.settings.MONGO_DB_NAME)
        except Exception as exc:
            self.client = None
            self.db = None
            raise DbConnectionError(f"MongoDB connection failed: {exc}") from exc

        await self._vector_repo.connect()

    async def ping(self) -> None:
        if self.client is None:
            raise DbConnectionError("MongoDB is not connected")
        try:
            await self.client.admin.command("ping")
        except Exception as exc:
            raise DbConnectionError(f"MongoDB did not answer: {exc}") from exc

    async def disconnect(self) -> None:
        await self._vector_repo.disconnect()
        if self.client:
            self.client.close()
            self.client = None
            self.db = None
            self.logger.info("Closed MongoDB connection")

    async def setup_indexes(self) -> None:
        if self.db is None:
            raise DbConnectionError("Cannot setup indexes; not connected")

        await MongoProjectRepository(self.db).create_index([("project_id", 1)], unique=True)

        chunk_repo = MongoChunkRepository(self.db)
        await chunk_repo.create_index([("project_id", 1), ("created_at", -1)])
        await chunk_repo.create_index([("project_id", 1), ("asset_id", 1)])
        await chunk_repo.create_index([("project_id", 1), ("asset_id", 1), ("chunk_order", 1)])
        # Deliberately not led by project_id: a citation resolves a search hit
        # back to its page by (asset_id, chunk_order), and the hit carries no
        # project id to lead with. Mirrors idx_chunks_asset_order on Postgres.
        await chunk_repo.create_index([("asset_id", 1), ("chunk_order", 1)])

        asset_repo = MongoAssetRepository(self.db)
        await asset_repo.create_index([("project_id", 1), ("created_at", -1)])
        # One copy of a document per notebook. Partial, so the assets written
        # before content_hash existed do not all collide on "".
        await asset_repo.create_index(
            [("project_id", 1), ("content_hash", 1)],
            unique=True,
            partialFilterExpression={"content_hash": {"$gt": ""}},
        )
        user_repo = MongoUserRepository(self.db)
        await user_repo.create_index([("user_id", 1)], unique=True)
        # Sparse: profiles from before accounts have no email, and a plain
        # unique index would make every one of them collide on null.
        await user_repo.create_index([("email", 1)], unique=True, sparse=True)

        auth_repo = MongoAuthSessionRepository(self.db)
        await auth_repo.create_index([("token_hash", 1)], unique=True)
        await auth_repo.create_index([("user_id", 1)])
        await auth_repo.create_index([("expires_at", 1)])

        session_repo = MongoSessionRepository(self.db)
        await session_repo.create_index([("session_id", 1)], unique=True)
        await session_repo.create_index([("user_id", 1), ("created_at", -1)])

        chat_repo = MongoChatRepository(self.db)
        await chat_repo.create_index([("chat_id", 1)], unique=True)
        await chat_repo.create_index([("session_id", 1), ("created_at", -1)])
        # Listing a user's notebooks and checking who owns one.
        await chat_repo.create_index([("user_id", 1), ("created_at", -1)])

        await MongoMessageRepository(self.db).create_index([("chat_id", 1), ("created_at", 1)])

        task_repo = MongoTaskRepository(self.db)
        await task_repo.create_index([("task_id", 1)], unique=True)
        # The progress poll, and the idempotency lookup. Mirrors
        # idx_tasks_project_created / idx_tasks_name_hash_status on Postgres.
        await task_repo.create_index([("project_id", 1), ("created_at", -1)])
        await task_repo.create_index([("task_name", 1), ("args_hash", 1), ("status", 1)])

        artifact_repo = MongoArtifactRepository(self.db)
        await artifact_repo.create_index([("artifact_id", 1)], unique=True)
        # One current set per notebook per kind, mirroring uq_artifacts_chat_kind
        # on Postgres. Unique because regenerating replaces, and two rows for the
        # same pair would make "the deck for this book" ambiguous.
        await artifact_repo.create_index([("chat_id", 1), ("kind", 1)], unique=True)

        # One digest per document; the unique index is what makes claim()
        # single-winner, as the primary key does on Postgres.
        digest_repo = MongoDigestRepository(self.db)
        await digest_repo.create_index([("asset_id", 1)], unique=True)
        await digest_repo.create_index([("project_id", 1)])

        batch_repo = MongoIngestBatchRepository(self.db)
        # One row per batch of an asset, mirroring uq_ingest_batches_asset_index
        # on Postgres. Unique because it is what makes the completion count
        # honest: a redelivered parse task must overwrite its own row rather
        # than add a second and let the collector fire early.
        await batch_repo.create_index([("asset_id", 1), ("batch_index", 1)], unique=True)
        await batch_repo.create_index([("asset_id", 1), ("status", 1)])

        self.logger.info("MongoDB indexes ensured")

    # --- document repositories -----------------------------------------------

    def users(self) -> UserRepository:
        return MongoUserRepository(self.db)

    def auth_sessions(self) -> AuthSessionRepository:
        return MongoAuthSessionRepository(self.db)

    def app_settings(self) -> AppSettingsRepository:
        return MongoAppSettingsRepository(self.db)

    def sessions(self) -> SessionRepository:
        return MongoSessionRepository(self.db)

    def chats(self) -> ChatRepository:
        return MongoChatRepository(self.db)

    def messages(self) -> MessageRepository:
        return MongoMessageRepository(self.db)

    def projects(self) -> ProjectRepository:
        return MongoProjectRepository(self.db)

    def assets(self) -> AssetRepository:
        return MongoAssetRepository(self.db)

    def artifacts(self) -> ArtifactRepository:
        return MongoArtifactRepository(self.db)

    def chunks(self) -> ChunkRepository:
        return MongoChunkRepository(self.db)

    def digests(self) -> DigestRepository:
        return MongoDigestRepository(self.db)

    def ingest_batches(self) -> IngestBatchRepository:
        return MongoIngestBatchRepository(self.db)

    def tasks(self) -> TaskRepository:
        return MongoTaskRepository(self.db)

    # --- vector repository ---------------------------------------------------

    def vectors(self) -> VectorRepository:
        return self._vector_repo
