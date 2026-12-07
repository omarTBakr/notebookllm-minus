from motor.motor_asyncio import AsyncIOMotorClient  # ty: ignore[unresolved-import]
from pymongo.errors import (  # ty: ignore[unresolved-import]
    DuplicateKeyError,
    PyMongoError,
)

from data.models.digest import DigestStatus, DocumentDigest
from data.models.project import utcnow
from shared.enums import DatabaseCollection
from shared.exceptions import DbError

from ..interfaces.digest_repository import DigestRepository
from .base_model import BaseModel


class MongoDigestRepository(DigestRepository, BaseModel):
    """Data access for the asset_digests collection (unique on asset_id)."""

    def __init__(self, db: AsyncIOMotorClient):
        super().__init__(db, DatabaseCollection.ASSET_DIGESTS)

    async def get(self, asset_id: str) -> DocumentDigest | None:
        try:
            document = await self.collection.find_one({"asset_id": asset_id})
            return DocumentDigest(**document) if document else None
        except PyMongoError as exc:
            raise DbError(f"Failed to read digest: {exc}") from exc

    async def claim(self, asset_id: str, project_id: str) -> bool:
        # The unique index on asset_id makes the second insert fail: exactly
        # one of a document's summary batches builds its digest.
        try:
            await self.collection.insert_one(
                DocumentDigest(asset_id=asset_id, project_id=project_id, status=DigestStatus.BUILDING).model_dump(
                    by_alias=True
                )
            )
            return True
        except DuplicateKeyError:
            return False
        except PyMongoError as exc:
            raise DbError(f"Failed to claim digest: {exc}") from exc

    async def save(self, digest: DocumentDigest) -> None:
        try:
            await self.collection.update_one(
                {"asset_id": digest.asset_id},
                {
                    "$set": {
                        "project_id": digest.project_id,
                        "language": digest.language,
                        "chunk_count": digest.chunk_count,
                        "status": digest.status,
                        "points": digest.points,
                    },
                    "$setOnInsert": {"created_at": utcnow()},
                },
                upsert=True,
            )
        except PyMongoError as exc:
            raise DbError(f"Failed to save digest: {exc}") from exc

    async def delete_for_asset(self, asset_id: str) -> int:
        return await self._delete({"asset_id": asset_id})

    async def delete_for_project(self, project_id: str) -> int:
        return await self._delete({"project_id": project_id})

    async def _delete(self, query: dict) -> int:
        try:
            return (await self.collection.delete_many(query)).deleted_count
        except PyMongoError as exc:
            raise DbError(f"Failed to delete digests: {exc}") from exc
