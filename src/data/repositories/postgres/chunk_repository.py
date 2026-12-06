from typing import AsyncIterator

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.exc import SQLAlchemyError

from data.models import DataChunk
from shared.exceptions import DbError

from ..interfaces.chunk_repository import ChunkRepository
from .base_repository import ChunkRow, PostgresBaseRepository


class PostgresChunkRepository(PostgresBaseRepository, ChunkRepository):
    """PostgreSQL implementation of ChunkRepository."""

    async def create_chunks(self, chunks: list[DataChunk]) -> list[str]:
        if not chunks:
            return []

        rows = []
        inserted_ids = []

        for chunk in chunks:
            record_id = self._generate_id()
            inserted_ids.append(record_id)
            rows.append(
                {
                    "id": record_id,
                    # DataChunk.project_id is the project's row ObjectId.
                    "project_id": str(chunk.project_id),
                    "asset_id": chunk.asset_id,
                    "chunk_order": chunk.chunk_order,
                    # Scrubbed here as well as at extraction: this INSERT is
                    # batched, so one NUL anywhere fails every row with it.
                    "chunk_content": self._scrub(chunk.chunk_content),
                    "chunk_metadata": self._scrub(chunk.chunk_metadata),
                    "created_at": chunk.created_at,
                    "updated_at": chunk.updated_at,
                }
            )

        try:
            # One executemany rather than a row per await. Ingest writes every
            # chunk of a document at once, so this is the hot path.
            async with self.session_factory.begin() as db:
                await db.execute(insert(ChunkRow), rows)
            return inserted_ids
        except SQLAlchemyError as exc:
            raise DbError(f"Failed to create chunks: {exc}") from exc

    def _select_chunks(self, project_id: str, asset_id: str | None = None):
        statement = select(ChunkRow).where(ChunkRow.project_id == str(project_id))

        if asset_id is not None:
            statement = statement.where(ChunkRow.asset_id == asset_id)

        return statement.order_by(ChunkRow.chunk_order.asc())

    async def iter_chunks(self, project_object_id: str) -> AsyncIterator[DataChunk]:
        try:
            async with self.session_factory() as db:
                result = await db.stream_scalars(self._select_chunks(project_object_id))
                async for row in result:
                    yield self._record_to_model(row, DataChunk)
        except SQLAlchemyError as exc:
            raise DbError(f"Failed to iterate chunks: {exc}") from exc

    async def iter_project_chunks(self, project_id: str, asset_id: str | None = None) -> AsyncIterator[DataChunk]:
        """Every chunk of a project, or of one asset within it.

        The asset filter is what re-indexing a single upload uses; without it
        this returned the whole project and re-embedded everything.
        """
        try:
            async with self.session_factory() as db:
                result = await db.stream_scalars(self._select_chunks(project_id, asset_id))
                async for row in result:
                    yield self._record_to_model(row, DataChunk)
        except SQLAlchemyError as exc:
            raise DbError(f"Failed to iterate project chunks: {exc}") from exc

    async def set_chunk_summaries(self, summaries: dict[str, str]) -> int:
        if not summaries:
            return 0

        try:
            async with self.session_factory.begin() as db:
                # One transaction and one round trip for the whole batch,
                # rather than a conversation per chunk -- the generation task
                # summarises ten at a time and there are hundreds of them.
                #
                # ORM bulk UPDATE by primary key: each mapping carries the
                # pk, and SQLAlchemy builds one executemany from them. No
                # explicit WHERE -- supplying one turns this into a different
                # construct that refuses to run without a synchronize_session
                # hint, and then rejects the rows for having no pk.
                await db.execute(
                    update(ChunkRow),
                    [{"id": str(chunk_id), "summary": text} for chunk_id, text in summaries.items()],
                )

                # An ORM bulk update returns an IteratorResult with no
                # rowcount, so the honest number is what was asked for. The
                # transaction committing is the confirmation that matters --
                # anything else raises.
                return len(summaries)

        except SQLAlchemyError as exc:
            raise DbError(f"Failed to write chunk summaries: {exc}") from exc

    async def count_unsummarised(self, project_id: str, asset_id: str | None = None) -> int:
        statement = (
            select(func.count())
            .select_from(ChunkRow)
            .where(ChunkRow.project_id == str(project_id), ChunkRow.summary == "")
        )
        if asset_id is not None:
            statement = statement.where(ChunkRow.asset_id == asset_id)

        try:
            async with self.session_factory() as db:
                return await db.scalar(statement) or 0
        except SQLAlchemyError as exc:
            raise DbError(f"Failed to count unsummarised chunks: {exc}") from exc

    async def count_project_chunks(self, project_id: str, asset_id: str | None = None) -> int:
        statement = select(func.count()).select_from(ChunkRow).where(ChunkRow.project_id == str(project_id))

        if asset_id:
            statement = statement.where(ChunkRow.asset_id == asset_id)

        try:
            async with self.session_factory() as db:
                return await db.scalar(statement)
        except SQLAlchemyError as exc:
            raise DbError(f"Failed to count chunks: {exc}") from exc

    async def has_asset_chunks(self, project_id: str, asset_id: str) -> bool:
        try:
            async with self.session_factory() as db:
                found = await db.scalar(
                    select(ChunkRow.id)
                    .where(
                        ChunkRow.project_id == str(project_id),
                        ChunkRow.asset_id == asset_id,
                    )
                    .limit(1)
                )
                return found is not None
        except SQLAlchemyError as exc:
            raise DbError(f"Failed to check asset chunks: {exc}") from exc

    async def get_chunks_by_orders(self, asset_id: str, chunk_orders: list[int]) -> dict[int, DataChunk]:
        # An empty IN () is a syntax error on some drivers and a full scan on
        # others. Answering without a round trip is both safer and cheaper.
        if not chunk_orders:
            return {}

        try:
            async with self.session_factory() as db:
                rows = await db.scalars(
                    select(ChunkRow).where(
                        ChunkRow.asset_id == asset_id,
                        # Deduplicated: two citations in one reply can name the
                        # same passage, and replay collects orders across every
                        # message in the notebook.
                        ChunkRow.chunk_order.in_(sorted(set(chunk_orders))),
                    )
                )
                return {row.chunk_order: self._record_to_model(row, DataChunk) for row in rows}
        except SQLAlchemyError as exc:
            raise DbError(f"Failed to fetch chunks by order: {exc}") from exc

    async def delete_chunks_for_project(self, project_id: str) -> None:
        try:
            async with self.session_factory.begin() as db:
                await db.execute(delete(ChunkRow).where(ChunkRow.project_id == str(project_id)))
        except SQLAlchemyError as exc:
            raise DbError(f"Failed to delete chunks for project: {exc}") from exc

    async def delete_chunks_for_asset(self, project_id: str, asset_id: str) -> list[str]:
        """Delete one asset's chunks; returns the row ids that were removed.

        RETURNING rather than a bare DELETE so this matches Mongo, which hands
        the ids back for the caller to pull out of the project's chunks_ids.
        routes/process.py takes len() of the result, so returning None here
        was a TypeError waiting for the first reset=true on this backend.
        """
        try:
            async with self.session_factory.begin() as db:
                result = await db.execute(
                    delete(ChunkRow)
                    .where(
                        ChunkRow.project_id == str(project_id),
                        ChunkRow.asset_id == asset_id,
                    )
                    .returning(ChunkRow.id)
                )
                return [row[0] for row in result.all()]
        except SQLAlchemyError as exc:
            raise DbError(f"Failed to delete chunks for asset: {exc}") from exc
