from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from data.models.digest import DigestStatus, DocumentDigest
from shared.exceptions import DbError

from ..interfaces.digest_repository import DigestRepository
from .base_repository import AssetDigestRow, PostgresBaseRepository


class PostgresDigestRepository(PostgresBaseRepository, DigestRepository):
    """PostgreSQL implementation of DigestRepository."""

    async def get(self, asset_id: str) -> DocumentDigest | None:
        statement = select(AssetDigestRow).where(AssetDigestRow.asset_id == asset_id)
        try:
            async with self.session_factory() as db:
                row = (await db.execute(statement)).scalar_one_or_none()
                return self._record_to_model(row, DocumentDigest) if row else None
        except SQLAlchemyError as exc:
            raise DbError(f"Failed to read digest: {exc}") from exc

    async def claim(self, asset_id: str, project_id: str) -> bool:
        statement = (
            insert(AssetDigestRow)
            .values(
                id=self._generate_id(),
                asset_id=asset_id,
                project_id=project_id,
                status=DigestStatus.BUILDING,
                points=[],
            )
            .on_conflict_do_nothing(index_elements=[AssetDigestRow.asset_id])
            .returning(AssetDigestRow.asset_id)
        )
        try:
            async with self.session_factory.begin() as db:
                return (await db.scalar(statement)) is not None
        except SQLAlchemyError as exc:
            raise DbError(f"Failed to claim digest: {exc}") from exc

    async def save(self, digest: DocumentDigest) -> None:
        values = {
            "project_id": digest.project_id,
            "language": digest.language,
            "chunk_count": digest.chunk_count,
            "status": digest.status,
            "points": self._scrub(digest.points),
        }
        statement = (
            insert(AssetDigestRow)
            .values(id=self._generate_id(), asset_id=digest.asset_id, **values)
            .on_conflict_do_update(index_elements=[AssetDigestRow.asset_id], set_=values)
        )
        try:
            async with self.session_factory.begin() as db:
                await db.execute(statement)
        except SQLAlchemyError as exc:
            raise DbError(f"Failed to save digest: {exc}") from exc

    async def delete_for_asset(self, asset_id: str) -> int:
        return await self._delete(AssetDigestRow.asset_id == asset_id)

    async def delete_for_project(self, project_id: str) -> int:
        return await self._delete(AssetDigestRow.project_id == project_id)

    async def _delete(self, condition) -> int:
        try:
            async with self.session_factory.begin() as db:
                result = await db.execute(delete(AssetDigestRow).where(condition))
                return result.rowcount or 0
        except SQLAlchemyError as exc:
            raise DbError(f"Failed to delete digests: {exc}") from exc
