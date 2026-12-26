"""Keyword search in both stores.

Qdrant runs embedded, so its half is the real thing. The Postgres half checks
what can be checked without a server: the literal that becomes a tsvector, and
that an old table is filled in before it is searched.
"""

import pytest

from data.repositories.mongo.vector_repository import QdrantVectorRepository
from data.repositories.postgres.vector_repository import PostgresVectorRepository
from tests.persistence.test_postgres_vector_index import _Recorder

PASSAGES = [
    "The warranty on the kettle lasts two years.",
    "Part SKU-4471 fits the kettle and the toaster.",
    "The kettle is boiled before every service of the kettle.",
    "يقع المرصد الفلكي في مدينة حلوان جنوب القاهرة.",
]


@pytest.fixture
async def qdrant(tmp_path):
    repo = QdrantVectorRepository(path=tmp_path / "qdrant")
    await repo.connect()
    await repo.create_collection("c", 2)
    await repo.insert_many(
        "c",
        PASSAGES,
        [[1.0, 0.0]] * 4,
        metadata=[{"asset_id": "en"}] * 3 + [{"asset_id": "ar"}],
        record_ids=["a:0", "a:1", "a:2", "b:0"],
    )
    yield repo
    await repo.disconnect()


async def test_an_exact_code_is_found(qdrant):
    assert (await qdrant.search_by_keywords("c", "what is sku-4471?"))[0]["text"] == PASSAGES[1]


async def test_an_arabic_name_is_found_however_it_is_spelled(qdrant):
    hits = await qdrant.search_by_keywords("c", "أين مَرْصَد القاهره")
    assert [h["text"] for h in hits] == [PASSAGES[3]]


async def test_a_rare_word_counts_for_more_than_a_common_one(qdrant):
    assert (await qdrant.search_by_keywords("c", "kettle warranty"))[0]["text"] == PASSAGES[0]


async def test_keyword_search_keeps_to_the_chosen_sources(qdrant):
    assert await qdrant.search_by_keywords("c", "kettle", asset_ids=["ar"]) == []


async def test_vector_search_still_works_beside_it(qdrant):
    assert len(await qdrant.search_by_vector("c", [1.0, 0.0], limit=10)) == 4


async def test_a_collection_made_before_keyword_search_still_works(tmp_path):
    from qdrant_client import models

    repo = QdrantVectorRepository(path=tmp_path / "old")
    await repo.connect()
    await repo.client.create_collection(
        "old", vectors_config=models.VectorParams(size=2, distance=models.Distance.COSINE)
    )
    await repo.insert_many("old", ["kettle"], [[1.0, 0.0]], record_ids=["a:0"])

    assert await repo.search_by_keywords("old", "kettle") == []
    assert len(await repo.search_by_vector("old", [1.0, 0.0])) == 1
    await repo.disconnect()


# --- Postgres ---------------------------------------------------------------------


def test_the_tsvector_literal_counts_and_escapes():
    literal = PostgresVectorRepository._tsvector_literal(["risk", "o'neil", "risk", "a\\b"])
    assert literal == r"'risk':1,3 'o''neil':2 'a\\b':4"


async def test_an_old_table_is_filled_in_once(monkeypatch):
    recorder = _Recorder(exists=False)
    repo = PostgresVectorRepository(recorder)

    await repo._ensure_keywords("c")
    assert recorder.sql_containing("ADD COLUMN IF NOT EXISTS keywords")
    assert recorder.sql_containing("keyword_count IS NULL")
    assert recorder.sql_containing("USING gin (keywords)")

    done = len(recorder.statements)
    await repo._ensure_keywords("c")
    assert len(recorder.statements) == done
