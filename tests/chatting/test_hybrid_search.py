"""Search by meaning and by words, joined by rank."""

import pytest

from application.services.rag.NLPService import NLPService, fuse_by_rank
from tests.support.db import FakeVectorRepository
from tests.support.llm import FakeEmbeddingClient


def hit(hit_id, score, asset="a"):
    return {"id": hit_id, "score": score, "text": f"text {hit_id}", "metadata": {"asset_id": asset}}


def ids(hits):
    return [h["id"] for h in hits]


@pytest.fixture
def store():
    repo = FakeVectorRepository(hits=[hit("v1", 0.8), hit("both", 0.7), hit("v3", 0.2)])
    repo.keyword_hits = [hit("w1", 14.0), hit("both", 9.0)]
    repo.collections["project_c1"] = {"embedding_size": 8}
    return repo


@pytest.fixture
def nlp(store):
    return NLPService(embedding_client=FakeEmbeddingClient(), vectordb_client=store)


def test_a_passage_both_searches_found_comes_first():
    fused = fuse_by_rank([hit("a", 0.9), hit("b", 0.8)], [hit("c", 20.0), hit("b", 5.0)])
    assert ids(fused)[0] == "b"
    assert set(ids(fused)) == {"a", "b", "c"}


def test_a_keyword_score_is_never_shown_as_a_similarity():
    fused = {h["id"]: h for h in fuse_by_rank([hit("a", 0.9), hit("b", 0.8)], [hit("c", 20.0), hit("b", 5.0)])}
    assert fused["b"]["score"] == 0.8
    assert fused["c"]["score"] is None


async def test_search_joins_both_and_keeps_the_limit(nlp):
    assert ids(await nlp.search("c1", "SKU-4471", limit=2)) == ["both", "v1"]


async def test_both_searches_keep_to_the_chosen_sources(nlp, store):
    await nlp.search("c1", "SKU-4471", limit=2, asset_ids=["a"])
    assert store.searched[-1]["asset_ids"] == store.keyword_searched[-1]["asset_ids"] == ["a"]


async def test_hybrid_off_is_vector_search_alone(nlp, store):
    hits = await nlp.search("c1", "SKU-4471", limit=3, hybrid=False)
    assert ids(hits) == ["v1", "both", "v3"]
    assert store.keyword_searched == []


async def test_a_failed_keyword_search_still_answers(nlp, store):
    async def broken(**_):
        raise RuntimeError("no such column")

    store.search_by_keywords = broken
    assert ids(await nlp.search("c1", "SKU-4471", limit=3)) == ["v1", "both", "v3"]


async def test_the_similarity_floor_does_not_drop_word_matches(nlp, monkeypatch):
    monkeypatch.setattr(nlp.settings, "RETRIEVAL_MIN_SCORE", 0.5)
    assert set(ids(await nlp.search("c1", "SKU-4471", limit=5))) == {"v1", "both", "w1"}
