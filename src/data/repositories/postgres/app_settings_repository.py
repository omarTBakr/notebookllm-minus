from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from data.models.project import utcnow
from shared.exceptions import DbError

from ..interfaces.app_settings_repository import AppSettingsRepository
from .base_repository import AppSettingRow, PostgresBaseRepository


class PostgresAppSettingsRepository(PostgresBaseRepository, AppSettingsRepository):
    """App-wide settings, one row per key."""

    async def get(self, key: str) -> Any | None:
        try:
            async with self.session_factory() as db:
                row = await db.scalar(select(AppSettingRow).where(AppSettingRow.key == key))
        except SQLAlchemyError as exc:
            raise DbError(f"Failed to read app setting {key!r}: {exc}") from exc
        return row.value if row is not None else None

    async def set(self, key: str, value: Any, user_id: str | None = None) -> None:
        now = utcnow()
        statement = insert(AppSettingRow).values(key=key, value=value, updated_by=user_id, updated_at=now)
        statement = statement.on_conflict_do_update(
            index_elements=[AppSettingRow.key],
            set_={"value": value, "updated_by": user_id, "updated_at": now},
        )
        try:
            async with self.session_factory.begin() as db:
                await db.execute(statement)
        except SQLAlchemyError as exc:
            raise DbError(f"Failed to store app setting {key!r}: {exc}") from exc
