from typing import Any

from motor.motor_asyncio import AsyncIOMotorClient  # ty: ignore[unresolved-import]
from pymongo.errors import PyMongoError  # ty: ignore[unresolved-import]

from data.models.project import utcnow
from shared.enums import DatabaseCollection
from shared.exceptions import DbError

from ..interfaces.app_settings_repository import AppSettingsRepository
from .base_model import BaseModel


class MongoAppSettingsRepository(AppSettingsRepository, BaseModel):
    """App-wide settings, one document per key (the key is the _id)."""

    def __init__(self, db: AsyncIOMotorClient):
        super().__init__(db, DatabaseCollection.APP_SETTINGS)

    async def get(self, key: str) -> Any | None:
        try:
            document = await self.collection.find_one({"_id": key})
        except PyMongoError as exc:
            raise DbError(f"Could not read app setting {key!r}") from exc
        return document.get("value") if document is not None else None

    async def set(self, key: str, value: Any, user_id: str | None = None) -> None:
        try:
            await self.collection.update_one(
                {"_id": key},
                {"$set": {"value": value, "updated_by": user_id, "updated_at": utcnow()}},
                upsert=True,
            )
        except PyMongoError as exc:
            raise DbError(f"Could not store app setting {key!r}") from exc
