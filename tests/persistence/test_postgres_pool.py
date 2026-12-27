"""The connection pool is sized from settings, and ping reports a lost database."""

import asyncio
from contextlib import asynccontextmanager

import pytest

from data.repositories.postgres import provider as module
from data.repositories.postgres.provider import PostgresProvider
from data.repositories.postgres.vector_repository import PostgresVectorRepository
from shared.exceptions import DbConnectionError


async def test_the_pool_is_sized_from_settings(settings, monkeypatch):
    seen = {}

    class Stop(Exception):
        pass

    def engine(url, **kwargs):
        seen.update(kwargs)
        raise Stop

    monkeypatch.setattr(module, "create_async_engine", engine)
    sized = settings.model_copy(update={"POSTGRES_POOL_SIZE": 2, "POSTGRES_MAX_OVERFLOW": 3})

    with pytest.raises(Stop):
        await PostgresProvider(sized).connect()

    assert (seen["pool_size"], seen["max_overflow"]) == (2, 3)


def test_the_defaults_are_unchanged(settings):
    assert (settings.POSTGRES_POOL_SIZE, settings.POSTGRES_MAX_OVERFLOW) == (5, 15)


async def test_ping_before_connect_is_an_error(settings):
    with pytest.raises(DbConnectionError):
        await PostgresProvider(settings).ping()


class _Engine:
    """Enough of an engine for connect() to succeed."""

    @asynccontextmanager
    async def connect(self):
        yield self

    async def execute(self, statement):
        return None

    async def dispose(self):
        return None


@pytest.fixture
async def connected(settings, monkeypatch):
    monkeypatch.setattr(module, "create_async_engine", lambda url, **kwargs: _Engine())
    provider = PostgresProvider(settings)
    await provider.connect()
    return provider


async def test_every_caller_gets_the_same_vector_repository(connected):
    first = connected.vectors()
    assert connected.vectors() is first

    await connected.disconnect()
    with pytest.raises(DbConnectionError):
        connected.vectors()

    await connected.connect()
    assert connected.vectors() is not first


async def test_searches_arriving_together_prepare_a_table_once(connected, monkeypatch):
    """Each caller had a repository, and so a lock, of its own. Every search then
    held one connection while it waited for another, until none were left."""
    holding, most, fills = 0, 0, 0

    class Guard:
        async def execute(self, *args):
            return None

    class Sessions:
        @asynccontextmanager
        async def begin(self):
            nonlocal holding, most
            holding += 1
            most = max(most, holding)
            yield Guard()
            holding -= 1

    async def fill(self, collection_name):
        nonlocal fills
        fills += 1
        await asyncio.sleep(0.01)
        return 0

    monkeypatch.setattr(PostgresVectorRepository, "_fill_keywords", fill)
    connected.vectors().session_factory = Sessions()

    await asyncio.gather(*(connected.vectors()._ensure_keywords("project_c1") for _ in range(20)))

    assert (most, fills) == (1, 1)
