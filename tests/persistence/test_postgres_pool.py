"""The connection pool is sized from settings, and ping reports a lost database."""

import pytest

from data.repositories.postgres import provider as module
from data.repositories.postgres.provider import PostgresProvider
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
