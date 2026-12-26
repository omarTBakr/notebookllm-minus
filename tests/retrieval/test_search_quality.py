"""Does search still find the right passage?

The real search code over twenty invented passages, half the questions worded
unlike their answer and half naming a code, a number or a name. The store is
an embedded Qdrant and the embeddings were made once (make_embeddings.py), so
this runs anywhere, the same way each time. It is an alarm for a change that
breaks search, not a measure of quality: that is evals/retrieval_eval.py.
"""

import base64
import json
import struct
from pathlib import Path

import pytest

from application.services.rag.NLPService import NLPService
from data.repositories.mongo.vector_repository import QdrantVectorRepository

HERE = Path(__file__).parent
CORPUS = json.loads((HERE / "corpus.json").read_text())
STORED = json.loads((HERE / "embeddings.json").read_text())["vectors"]


def vector(text: str) -> list[float]:
    raw = base64.b64decode(STORED[text])
    return list(struct.unpack(f"<{len(raw) // 2}e", raw))


class StoredEmbeddings:
    async def embed(self, texts, input_type=None):
        texts = [texts] if isinstance(texts, str) else texts
        return [vector(text) for text in texts]


@pytest.fixture
async def search(tmp_path):
    store = QdrantVectorRepository(path=tmp_path / "qdrant")
    await store.connect()
    nlp = NLPService(embedding_client=StoredEmbeddings(), vectordb_client=store)

    passages = CORPUS["passages"]
    name = nlp.collection_name("check")
    texts = [p["text"] for p in passages]
    await store.create_collection(name, len(vector(texts[0])))
    await store.insert_many(
        name,
        texts,
        [vector(text) for text in texts],
        metadata=[{"asset_id": "a", "passage": p["id"]} for p in passages],
        record_ids=[p["id"] for p in passages],
    )

    async def found(question: str, limit: int, hybrid: bool = True) -> list[str]:
        hits = await nlp.search("check", question, limit=limit, hybrid=hybrid)
        return [hit["metadata"]["passage"] for hit in hits]

    yield found
    await store.disconnect()


async def test_the_right_passage_is_in_the_first_three(search):
    missed = [q["text"] for q in CORPUS["questions"] if q["answer"] not in await search(q["text"], 3)]
    assert not missed


async def test_the_right_passage_usually_comes_first(search):
    first = sum([q["answer"] in await search(q["text"], 1) for q in CORPUS["questions"]])
    assert first >= 17, f"only {first} of {len(CORPUS['questions'])}"


@pytest.mark.parametrize(
    ("code", "passage"), [("E-17", "pump-3"), ("E-71", "pump-4"), ("KX-3380", "pump-5"), ("م-2047", "ar-7")]
)
async def test_a_code_alone_finds_its_passage(search, code, passage):
    question = next(q["text"] for q in CORPUS["questions"] if code in q["text"])
    assert (await search(question, 1))[0] == passage
