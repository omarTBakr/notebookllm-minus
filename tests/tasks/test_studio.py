"""Generating a deck, a batch at a time.

The behaviours here are the ones the design exists for, and each would be
invisible if it broke: items appear before the book is finished, a second run
costs no summarising, and a card that cannot be traced to a page is dropped
rather than served.
"""

import json

import pytest

from application.tasks import runtime
from application.tasks.jobs import studio
from data.models import DataChunk
from shared.enums import ArtifactKind, ArtifactStatus


class FakeClient:
    """Summarises and generates without a model.

    `generate_text` answers both prompts: the summariser asks for prose and the
    generator asks for JSON, told apart by the schema instruction that
    generate_structured appends.
    """

    def __init__(self, items_per_call=2, summaries_returned=None):
        self.items_per_call = items_per_call
        # None means "one per excerpt". A number short of the batch reproduces
        # a model that answers a ten-excerpt batch with fewer than ten lines.
        self.summaries_returned = summaries_returned
        self.summarise_calls = 0
        self.generate_calls = 0
        self.digest_calls = 0
        self.orders_seen: list[list[int]] = []

    async def generate_text(self, prompt, max_tokens=None, temperature=None, **_):
        # Both calls are structured now, told apart by which block the prompt
        # carries: excerpts go to the summariser, summaries to the generator.
        if "### Excerpt" in prompt:
            self.summarise_calls += 1
            # Each summary echoes the excerpt's own text, not its number. That
            # is what makes a misdelivered summary visible: "summary of content
            # 7" sitting on chunk 3 is obviously wrong, where "summary of
            # excerpt 1" is ambiguous once the numbering restarts per batch.
            lines = prompt.splitlines()
            seen = []

            for i, line in enumerate(lines):
                if line.startswith("### Excerpt"):
                    seen.append((int(line.split()[-1]), lines[i + 1].strip()))

            return json.dumps(
                {
                    "summaries": [
                        {"num": num, "summary": f"summary of {content}"}
                        for num, content in seen[: self.summaries_returned or len(seen)]
                    ]
                }
            )

        if "Write the key points of this part of the document" in prompt:
            # A digest window: every other summary, up to the count asked for.
            self.digest_calls += 1
            count = int(prompt.split("Write at most ")[1].split()[0])
            numbers = [int(line.split()[-1]) for line in prompt.splitlines() if line.startswith("### Summary")]
            return json.dumps({"points": [{"text": f"key point {n}", "chunk_order": n} for n in numbers[::2][:count]]})

        self.generate_calls += 1
        orders = [int(line.split()[-1]) for line in prompt.splitlines() if line.startswith("### Summary")]
        self.orders_seen.append(orders)

        key = "cards" if "flashcard" in prompt.lower() else "questions"
        made = []

        for order in orders[: self.items_per_call]:
            if key == "cards":
                made.append({"front": f"Q{order}", "back": f"A{order}", "chunk_order": order})
            else:
                made.append(
                    {
                        "question": f"Q{order}",
                        "correct_answer": f"right {order}",
                        "wrong_answers": [f"wrong {order}a", f"wrong {order}b", f"wrong {order}c"],
                        "chunk_order": order,
                    }
                )

        return json.dumps({key: made})


@pytest.fixture
def notebook(fake_db, monkeypatch):
    """A notebook with 25 chunks, and the task pointed at fakes."""

    async def build(chunk_count=25, client=None):
        from data.models import Chat, Project

        # The task reads the chat for its language and generation model, and
        # the project for the ObjectId that chunks are keyed by -- the two
        # identifiers this codebase has already confused once.
        fake_db.chats().items["c1"] = Chat(chat_id="c1", session_id="s1", user_id="u1", title="A notebook")
        # Only minted once. Re-running this fixture with a fresh Project would
        # give it a new ObjectId and orphan the chunks from the previous call,
        # which is precisely what a "second run reuses summaries" test must not
        # do to itself.
        if "c1" not in fake_db.projects().items:
            fake_db.projects().items["c1"] = Project(project_id="c1", name="A notebook")

        project = await fake_db.projects().get_project("c1")

        await fake_db.chunks().create_chunks(
            [
                DataChunk(
                    project_id=project.id,
                    asset_id="a1",
                    chunk_order=i,
                    chunk_content=f"content {i}",
                )
                for i in range(chunk_count)
            ]
        )

        the_client = client or FakeClient()

        class FakeProviders:
            def chatting(self, *_a, **_k):
                return the_client

            async def aclose_all(self):
                pass

        # Patched on tasks.runtime, not on the job: `job_resources` is what
        # builds both, and the job only reads what it is handed.
        monkeypatch.setattr(runtime, "DbFactory", lambda _s: _Factory(fake_db))
        monkeypatch.setattr(runtime, "ProviderCache", lambda _s: FakeProviders())

        return the_client

    return build


class _Factory:
    def __init__(self, db):
        self._db = db

    def create(self):
        return self._db


async def test_items_appear_batch_by_batch_from_the_digest(notebook, fake_db):
    """A document without a digest is summarised (ten chunks a call) and
    digested first; a 25-chunk document is under DIGEST_POINTS, so its
    summaries are its digest and no digest call is made. The set is then
    written four times, batches of 3, 10, 10, 2: the first is deliberately
    small so the first cards arrive in seconds.
    """
    client = await notebook(chunk_count=25)

    result = await studio._run_generation("c1", ArtifactKind.FLASHCARDS.value)

    assert client.generate_calls == 4
    assert client.summarise_calls == 3
    assert result["digests_built"] == 1 and result["digest_points"] == 25

    artifact = await fake_db.artifacts().find_artifact("c1", "flashcards")
    assert artifact.status == ArtifactStatus.COMPLETE.value
    assert len(artifact.items) == 8, "two items per batch across four batches"


async def test_a_second_run_does_no_summarising(notebook, fake_db):
    """Summaries are written back onto the chunks and the digest is stored, so
    the expensive half is paid once per notebook rather than once per deck."""
    first = await notebook(chunk_count=20)
    first_run = await studio._run_generation("c1", ArtifactKind.FLASHCARDS.value)

    # Ten chunks a summarising call.
    assert first.summarise_calls == 2
    assert first_run["digests_built"] == 1

    second = FakeClient()
    await notebook(chunk_count=0, client=second)

    await studio._run_generation("c1", ArtifactKind.QUIZ.value)

    assert second.summarise_calls == 0, "summaries should have been reused"
    assert second.generate_calls == 3, "but items still had to be generated"
    assert second_run_digests(fake_db) == 1


def second_run_digests(fake_db):
    return len(fake_db.digests().items)


async def test_a_long_document_is_generated_from_its_digest(notebook, fake_db):
    """120 chunks: three digest windows of 40, about DIGEST_POINTS (40) points,
    and the tile is generated from those points -- 3, 10, 10, 10, 7 -- rather
    than from 120 summaries. A second tile reuses the stored digest."""
    client = await notebook(chunk_count=120)

    result = await studio._run_generation("c1", ArtifactKind.FLASHCARDS.value)

    assert client.digest_calls == 3
    assert result["digest_points"] == 40
    assert client.generate_calls == 5
    cited = {item["chunk_order"] for item in (await fake_db.artifacts().find_artifact("c1", "flashcards")).items}
    assert cited and all(order % 2 == 0 for order in cited), "every card cites the chunk its point came from"

    again = FakeClient()
    await notebook(chunk_count=0, client=again)
    second = await studio._run_generation("c1", ArtifactKind.QUIZ.value)
    assert again.digest_calls == 0 and again.summarise_calls == 0
    assert second["digests_built"] == 0 and second["digest_points"] == 40


async def test_a_stale_digest_is_made_again(notebook, fake_db):
    from data.models.digest import DigestStatus, DocumentDigest

    await notebook(chunk_count=12)
    await fake_db.digests().save(
        DocumentDigest(
            asset_id="a1",
            project_id="c1",
            chunk_count=5,
            status=DigestStatus.READY,
            points=[{"text": "old", "chunk_order": 0}],
        )
    )

    result = await studio._run_generation("c1", ArtifactKind.FLASHCARDS.value)

    assert result["digests_built"] == 1
    assert (await fake_db.digests().get("a1")).chunk_count == 12


async def test_regenerating_replaces_rather_than_accumulates(notebook, fake_db):
    await notebook(chunk_count=10)

    await studio._run_generation("c1", ArtifactKind.FLASHCARDS.value)
    first = await fake_db.artifacts().find_artifact("c1", "flashcards")

    await studio._run_generation("c1", ArtifactKind.FLASHCARDS.value)
    second = await fake_db.artifacts().find_artifact("c1", "flashcards")

    assert len(second.items) == len(first.items), "a rerun doubled the deck"

    # The id is stable, deliberately. The row is an upsert on (chat_id, kind),
    # so that pair is the real identity of "this notebook's flashcards"; the
    # surrogate id naming the same row differently after every regeneration
    # served no reader, and the browser polls by kind rather than by id.
    # Replacement is what the length assertion above pins.
    assert second.artifact_id == first.artifact_id


async def test_an_item_citing_a_chunk_outside_its_batch_is_dropped(notebook, fake_db):
    """A citation pointing at the wrong chunk is worse than none: it opens the
    wrong page confidently. The model mostly carries chunk_order through, and
    when it does not the item is discarded."""

    class Liar(FakeClient):
        async def generate_text(self, prompt, **kw):
            answer = await super().generate_text(prompt, **kw)
            payload = json.loads(answer)

            if "cards" in payload:
                payload["cards"].append({"front": "made up", "back": "nowhere", "chunk_order": 9999})
                return json.dumps(payload)

            return answer

    await notebook(chunk_count=10, client=Liar())

    await studio._run_generation("c1", ArtifactKind.FLASHCARDS.value)

    artifact = await fake_db.artifacts().find_artifact("c1", "flashcards")
    assert all(item["chunk_order"] != 9999 for item in artifact.items)


async def test_a_failure_keeps_what_was_produced(notebook, fake_db, monkeypatch):
    """Twelve cards that stopped early beat an error page, and the status is
    what lets the UI say which it is."""

    class Flaky(FakeClient):
        async def generate_text(self, prompt, **kw):
            if self.generate_calls >= 1 and "schema" in prompt.lower():
                raise RuntimeError("provider fell over")

            return await super().generate_text(prompt, **kw)

    await notebook(chunk_count=30, client=Flaky())

    with pytest.raises(RuntimeError):
        await studio._run_generation("c1", ArtifactKind.FLASHCARDS.value)

    artifact = await fake_db.artifacts().find_artifact("c1", "flashcards")
    assert artifact.status == ArtifactStatus.FAILED.value
    assert artifact.items, "the items produced before the failure were thrown away"
    assert "provider fell over" in artifact.error


async def test_a_notebook_with_no_chunks_is_refused(notebook, fake_db):
    await notebook(chunk_count=0)

    with pytest.raises(ValueError, match="no chunks"):
        await studio._run_generation("c1", ArtifactKind.FLASHCARDS.value)


async def test_quiz_questions_are_shaped_for_marking(notebook, fake_db):
    """Four options and an index, not answer text: comparing a user's choice by
    string would break on any whitespace the model varies between runs."""
    await notebook(chunk_count=10)

    await studio._run_generation("c1", ArtifactKind.QUIZ.value)

    artifact = await fake_db.artifacts().find_artifact("c1", "quiz")
    assert artifact.items

    for item in artifact.items:
        assert len(item["options"]) == 4
        assert 0 <= item["answer_index"] <= 3

        # The index points at the answer the model called correct, wherever
        # the shuffle put it -- the model was never asked for a position.
        assert item["options"][item["answer_index"]].startswith("right ")


async def test_every_item_carries_the_asset_it_came_from(notebook, fake_db):
    """chunk_order alone cannot open a page.

    It counts *within one document*, so a notebook holding two files has two
    chunk 5s and "open chunk 5" would be a coin flip between them. The model
    has never seen an asset id, so the task attaches it from the chunk the
    summary actually came from.
    """
    await notebook(chunk_count=10)

    await studio._run_generation("c1", ArtifactKind.FLASHCARDS.value)

    artifact = await fake_db.artifacts().find_artifact("c1", "flashcards")
    assert artifact.items

    for item in artifact.items:
        assert item.get("asset_id") == "a1", (
            "an item cannot be traced to a document, so its citation would "
            f"open whichever file happened to match: {item}"
        )


async def test_items_from_different_documents_cite_different_assets(notebook, fake_db):
    """The case the bug would have broken: two documents, overlapping
    chunk_order, and a citation that must still land on the right one."""
    from data.models import DataChunk

    await notebook(chunk_count=5)
    project = await fake_db.projects().get_project("c1")

    # A second document whose chunk_order range overlaps the first exactly.
    await fake_db.chunks().create_chunks(
        [DataChunk(project_id=project.id, asset_id="a2", chunk_order=i, chunk_content=f"other {i}") for i in range(5)]
    )

    # One item per summary, so both documents are represented -- the default
    # fake answers only the first two summaries, which would both come from
    # the first document and prove nothing.
    await notebook(chunk_count=0, client=FakeClient(items_per_call=99))

    await studio._run_generation("c1", ArtifactKind.FLASHCARDS.value)

    artifact = await fake_db.artifacts().find_artifact("c1", "flashcards")
    assets = {item["asset_id"] for item in artifact.items}

    assert assets == {"a1", "a2"}, f"items were all attributed to one document: {assets}"

    # And the orders are the real ones, not the batch-local numbering.
    a1_orders = {i["chunk_order"] for i in artifact.items if i["asset_id"] == "a1"}
    a2_orders = {i["chunk_order"] for i in artifact.items if i["asset_id"] == "a2"}
    assert a1_orders & a2_orders, (
        "the two documents should share chunk_order values -- that overlap is "
        "the whole reason the batch numbering has to be local"
    )


async def test_a_short_summarising_answer_leaves_chunks_unsummarised(notebook, fake_db):
    """The bug a real run found, which no fake had reproduced.

    A small model answering a multi-excerpt batch with a single line used to
    have that line assigned to *every* chunk in the batch -- so chunks carried
    a summary describing a different passage, and every card built from them
    cited the wrong one. Observed live: two chunks, one summary, both stored
    identically, all three generated cards citing chunk 0.

    A chunk the model skips must end up with no summary rather than someone
    else's. It stays unsummarised, so the next run picks it up.

    Asserted against each chunk's own text rather than against a count, so it
    cannot quietly re-pass when the batch sizes change: chunk 4 holds the
    summary of chunk 4's content, or it holds nothing.
    """
    # A model that describes only the first three excerpts of any batch.
    await notebook(chunk_count=10, client=FakeClient(summaries_returned=3))

    await studio._run_generation("c1", ArtifactKind.FLASHCARDS.value)

    project = await fake_db.projects().get_project("c1")
    chunks = [c async for c in fake_db.chunks().iter_project_chunks(project.id)]

    for chunk in chunks:
        if chunk.summary:
            assert (
                chunk.summary == f"summary of {chunk.chunk_content}"
            ), f"chunk {chunk.chunk_order} holds another chunk's summary"

    assert any(not c.summary for c in chunks), "the skipped chunks were filled in from somewhere"
    assert any(c.summary for c in chunks), "nothing was summarised at all"


async def test_only_summarised_chunks_can_produce_items(notebook, fake_db):
    """A chunk with no summary contributes nothing, rather than being sent to
    the generator empty and inviting an invented card."""
    await notebook(chunk_count=10, client=FakeClient(summaries_returned=2))

    await studio._run_generation("c1", ArtifactKind.FLASHCARDS.value)

    artifact = await fake_db.artifacts().find_artifact("c1", "flashcards")
    project = await fake_db.projects().get_project("c1")
    chunks = {c.chunk_order: c async for c in fake_db.chunks().iter_project_chunks(project.id)}

    for item in artifact.items:
        assert chunks[item["chunk_order"]].summary, f"item {item} cites a chunk that was never summarised"


async def test_a_question_offering_the_same_option_twice_is_not_stored(notebook, fake_db):
    """Seen in a real run: four options, two of them the identical string.

    That question cannot be answered — if the repeated option is the correct
    one then two indexes are right and only one is accepted, and if it is wrong
    the question is a choice of three dressed up as four. Unlike an answer
    being *wrong*, which needs a model that can read, this is checkable, so it
    is checked and the model is asked again.
    """

    class Repeater(FakeClient):
        """Returns a duplicate pair on its first attempt, then behaves."""

        first = True

        async def generate_text(self, prompt, **kw):
            answer = await super().generate_text(prompt, **kw)
            payload = json.loads(answer)

            if "questions" in payload and payload["questions"] and Repeater.first:
                Repeater.first = False
                payload["questions"][0]["wrong_answers"] = ["same", "same", "other"]
                return json.dumps(payload)

            return answer

    Repeater.first = True
    await notebook(chunk_count=3, client=Repeater())

    await studio._run_generation("c1", ArtifactKind.QUIZ.value)

    artifact = await fake_db.artifacts().find_artifact("c1", "quiz")

    for item in artifact.items:
        options = [o.strip().casefold() for o in item["options"]]
        assert len(set(options)) == 4, f"stored a question with a repeated option: {item['options']}"


async def test_a_question_offered_as_its_own_option_is_not_stored(notebook, fake_db):
    """From a real quiz: "What technical skills does X have experience with?"
    offering "X has experience with which of the following?" as an option —
    and marking that one correct, while the option that actually listed the
    skills was marked wrong.

    An option that is itself a question cannot answer one. Decidable here,
    unlike the answer merely being wrong, so the model is asked again.
    """

    class Padder(FakeClient):
        first = True

        async def generate_text(self, prompt, **kw):
            answer = await super().generate_text(prompt, **kw)
            payload = json.loads(answer)

            if "questions" in payload and payload["questions"] and Padder.first:
                Padder.first = False
                payload["questions"][0]["correct_answer"] = "which of the following is true?"
                return json.dumps(payload)

            return answer

    Padder.first = True
    await notebook(chunk_count=3, client=Padder())

    await studio._run_generation("c1", ArtifactKind.QUIZ.value)

    artifact = await fake_db.artifacts().find_artifact("c1", "quiz")

    for item in artifact.items:
        for option in item["options"]:
            assert not option.rstrip().endswith("?"), f"stored a question as an option: {option!r}"


class MindMapClient(FakeClient):
    """FakeClient, plus the two mind-map calls.

    Topics come back two per batch like cards do. The outline puts odd-numbered
    topics on one branch and even ones on another, unless `outline_fails`, in
    which case it answers with something that is never valid JSON.
    """

    def __init__(self, outline_fails=False, **kwargs):
        super().__init__(**kwargs)
        self.outline_fails = outline_fails
        self.outline_calls = 0

    async def generate_text(self, prompt, max_tokens=None, temperature=None, **_):
        if "list of topics" in prompt:
            self.outline_calls += 1

            if self.outline_fails:
                return "not json"

            numbers = [int(line.split(".")[0]) for line in prompt.splitlines() if line[:1].isdigit()]

            return json.dumps(
                {
                    "branches": [
                        {"title": "Odd", "members": [n for n in numbers if n % 2]},
                        {"title": "Even", "members": [n for n in numbers if not n % 2] or [1]},
                    ]
                }
            )

        if "mind map" in prompt and "### Summary" in prompt:
            self.generate_calls += 1
            orders = [int(line.split()[-1]) for line in prompt.splitlines() if line.startswith("### Summary")]

            return json.dumps(
                {
                    "nodes": [
                        {"topic": f"T{order}", "detail": f"D{order}", "chunk_order": order}
                        for order in orders[: self.items_per_call]
                    ]
                }
            )

        return await super().generate_text(prompt, max_tokens=max_tokens, temperature=temperature)


async def test_a_mind_map_groups_every_topic_into_a_branch(notebook, fake_db):
    """Topics stream in per batch, then one outline call sees them all and
    each is stamped with its branch -- none lost, each still citable."""
    client = await notebook(chunk_count=25, client=MindMapClient())

    await studio._run_generation("c1", ArtifactKind.MIND_MAP.value)

    artifact = await fake_db.artifacts().find_artifact("c1", "mindmap")

    assert artifact.status == ArtifactStatus.COMPLETE.value
    assert client.outline_calls == 1, "branches are chosen once, over the whole set"
    assert len(artifact.items) == 8
    assert {item["branch"] for item in artifact.items} == {"Odd", "Even"}
    assert all(item["asset_id"] == "a1" for item in artifact.items)

    branches = [item["branch"] for item in artifact.items]
    assert branches == sorted(branches, key=["Odd", "Even"].index), "items are ordered branch by branch"


async def test_a_failed_outline_keeps_the_topics(notebook, fake_db):
    """An ungrouped map still has every topic and citation; failing the whole
    run over the grouping would throw that away."""
    client = await notebook(chunk_count=13, client=MindMapClient(outline_fails=True))

    await studio._run_generation("c1", ArtifactKind.MIND_MAP.value)

    artifact = await fake_db.artifacts().find_artifact("c1", "mindmap")

    assert client.outline_calls >= 1
    assert artifact.status == ArtifactStatus.COMPLETE.value
    assert len(artifact.items) == 4
    assert not any("branch" in item for item in artifact.items)


async def test_flashcards_are_not_regrouped(notebook, fake_db):
    """finalize is a no-op for the kinds that do not need it."""
    await notebook(chunk_count=10)

    await studio._run_generation("c1", ArtifactKind.FLASHCARDS.value)

    artifact = await fake_db.artifacts().find_artifact("c1", "flashcards")
    assert not any("branch" in item for item in artifact.items)


async def test_a_batch_never_adds_more_items_than_it_asked_for(notebook, fake_db):
    """llama-3.2-11b answered one batch with 48 quiz questions, and a quiz grew
    to 123. The prompt says "at most"; the controller makes it true."""
    from application.services.studio.ArtifactService import ITEMS_PER_BATCH

    await notebook(chunk_count=10, client=FakeClient(items_per_call=10))

    await studio._run_generation("c1", ArtifactKind.QUIZ.value)

    artifact = await fake_db.artifacts().find_artifact("c1", "quiz")
    # Ten chunks are two batches: the small first one (3), then the other 7.
    assert artifact.items
    assert len(artifact.items) <= ITEMS_PER_BATCH * 2


async def test_studio_gives_a_thinking_model_room_to_think(notebook, monkeypatch):
    """A reasoning model thinks before it answers. In Ollama's default window
    (4096) gemma4:e4b ran out of room mid-thought and returned no text
    (done_reason='length'), so every Studio set failed once it became the
    default model. Studio keeps the thinking, for the quality of the items, and
    asks for a window that holds it."""
    from shared.utils import get_settings

    client = await notebook(chunk_count=3)
    asked: list[dict] = []

    class RecordingProviders:
        def chatting(self, *args, **kwargs):
            asked.append(kwargs)
            return client

        async def aclose_all(self):
            pass

    monkeypatch.setattr(runtime, "ProviderCache", lambda _s: RecordingProviders())

    await studio._run_generation("c1", ArtifactKind.FLASHCARDS.value)

    assert asked, "the job never asked for a chat client"
    assert all(call.get("num_ctx") == get_settings().STUDIO_NUM_CTX for call in asked)
    assert all(call.get("thinking") is not False for call in asked), "thinking stays on"


def test_studio_has_its_own_soft_time_limit():
    """With thinking on, a fresh notebook's set summarises every chunk first and
    ran past the 540 s a deployment sets for ingest; it was stopped mid-set.
    Studio gets its own limit, and a stop names that limit, not the global one."""
    from celery.exceptions import SoftTimeLimitExceeded

    from shared.exceptions import CeleryTaskError
    from shared.utils import get_settings

    settings = get_settings()
    assert studio.generate_artifact_task.soft_time_limit == settings.STUDIO_TASK_SOFT_TIME_LIMIT

    async def slow():
        raise SoftTimeLimitExceeded()

    with pytest.raises(CeleryTaskError, match=f"exceeded {settings.STUDIO_TASK_SOFT_TIME_LIMIT}s"):
        runtime.run_job(slow, what="Generating mindmap", soft_limit=settings.STUDIO_TASK_SOFT_TIME_LIMIT)


def test_the_studio_soft_limit_must_be_below_the_hard_limit():
    """Same rule as the global soft limit: at or above the hard one it can never
    fire, and the task is SIGKILLed with its cleanup skipped."""
    from pydantic import ValidationError

    from shared.utils.config import Settings

    with pytest.raises(ValidationError, match="STUDIO_TASK_SOFT_TIME_LIMIT"):
        Settings(STUDIO_TASK_SOFT_TIME_LIMIT=1860, CELERY_TASK_TIME_LIMIT=1860)


# --- reports --------------------------------------------------------------------------


class ReportClient(FakeClient):
    """FakeClient, plus the two report calls: findings per batch, then one outline."""

    def __init__(self, outline_fails=False, **kwargs):
        super().__init__(**kwargs)
        self.outline_fails = outline_fails
        self.outline_calls = 0

    async def generate_text(self, prompt, max_tokens=None, temperature=None, **_):
        if "list of findings" in prompt:
            self.outline_calls += 1
            if self.outline_fails:
                return "not json"
            numbers = [int(line.split(".")[0]) for line in prompt.splitlines() if line[:1].isdigit()]
            # The first finding is left out on purpose: it must land in "Other findings".
            return json.dumps(
                {
                    "title": "The report",
                    "summary": "What the document establishes.",
                    "sections": [
                        {"heading": "Background", "members": [n for n in numbers if n % 2 and n != 1] or [3]},
                        {"heading": "Results", "members": [n for n in numbers if not n % 2] or [2]},
                    ],
                }
            )

        if "briefing report" in prompt and "### Summary" in prompt:
            self.generate_calls += 1
            orders = [int(line.split()[-1]) for line in prompt.splitlines() if line.startswith("### Summary")]
            return json.dumps(
                {
                    "points": [
                        {"heading": f"H{order}", "text": f"Finding {order}.", "chunk_order": order}
                        for order in orders[: self.items_per_call]
                    ]
                }
            )

        return await super().generate_text(prompt, max_tokens=max_tokens, temperature=temperature)


async def test_a_report_arranges_every_finding_into_sections(notebook, fake_db):
    client = await notebook(chunk_count=25, client=ReportClient())

    await studio._run_generation("c1", ArtifactKind.REPORT.value)

    artifact = await fake_db.artifacts().find_artifact("c1", "report")

    assert artifact.status == ArtifactStatus.COMPLETE.value
    assert client.outline_calls == 1
    assert len(artifact.items) == 8, "no finding is lost to the outline"
    sections = [item["section"] for item in artifact.items]
    assert sections == sorted(sections, key=["Background", "Results", "Other findings"].index)
    assert "Other findings" in sections  # the finding no section claimed
    assert artifact.items[0]["report_title"] == "The report"
    assert artifact.items[0]["report_summary"] == "What the document establishes."
    assert sum("report_title" in item for item in artifact.items) == 1
    assert all(item["asset_id"] == "a1" for item in artifact.items)


async def test_a_failed_report_outline_keeps_the_findings(notebook, fake_db):
    await notebook(chunk_count=13, client=ReportClient(outline_fails=True))

    await studio._run_generation("c1", ArtifactKind.REPORT.value)

    artifact = await fake_db.artifacts().find_artifact("c1", "report")
    assert artifact.status == ArtifactStatus.COMPLETE.value
    assert len(artifact.items) == 4
    assert not any("section" in item for item in artifact.items)


# --- data tables ----------------------------------------------------------------------


class TableClient(FakeClient):
    """FakeClient, plus the two table calls: facts per batch, then one column choice.

    Every chunk yields a population and an area for one of three cities, the
    population under two spellings, so the column call has names to merge.
    """

    def __init__(self, columns_fail=False, **kwargs):
        super().__init__(items_per_call=8, **kwargs)
        self.columns_fail = columns_fail
        self.column_calls = 0

    async def generate_text(self, prompt, max_tokens=None, temperature=None, **_):
        if "attribute names" in prompt:
            self.column_calls += 1
            if self.columns_fail:
                return "not json"
            names = {
                int(line.split(".")[0]): line.split(". ", 1)[1] for line in prompt.splitlines() if line[:1].isdigit()
            }
            return json.dumps(
                {
                    "columns": [
                        {"heading": "Population", "members": [n for n, v in names.items() if "pop" in v.lower()]},
                        {"heading": "Area", "members": [n for n, v in names.items() if "area" in v.lower()]},
                    ]
                }
            )

        if "comparison" in prompt and "### Summary" in prompt:
            self.generate_calls += 1
            orders = [int(line.split()[-1]) for line in prompt.splitlines() if line.startswith("### Summary")]
            facts = []
            for order in orders[:4]:
                city = f"City {order % 3}"
                facts.append(
                    {
                        "subject": city,
                        "attribute": "Population" if order % 2 else "population count",
                        "value": f"{order}000",
                        "chunk_order": order,
                    }
                )
                facts.append({"subject": city, "attribute": "Area", "value": f"{order} km2", "chunk_order": order})
            return json.dumps({"facts": facts})

        return await super().generate_text(prompt, max_tokens=max_tokens, temperature=temperature)


async def test_a_data_table_pivots_facts_into_one_row_per_subject(notebook, fake_db):
    client = await notebook(chunk_count=25, client=TableClient())

    await studio._run_generation("c1", ArtifactKind.DATA_TABLE.value)

    artifact = await fake_db.artifacts().find_artifact("c1", "data_table")

    assert artifact.status == ArtifactStatus.COMPLETE.value
    assert client.column_calls == 1
    assert artifact.items[0]["columns"] == ["Population", "Area"]
    assert sorted(row["subject"] for row in artifact.items) == ["City 0", "City 1", "City 2"]
    for row in artifact.items:
        assert set(row["cells"]) == {"Population", "Area"}
        for cell in row["cells"].values():
            assert cell["asset_id"] == "a1" and cell["chunk_order"] is not None  # every cell cites its fact


async def test_a_failed_column_choice_keeps_the_facts(notebook, fake_db):
    await notebook(chunk_count=13, client=TableClient(columns_fail=True))

    await studio._run_generation("c1", ArtifactKind.DATA_TABLE.value)

    artifact = await fake_db.artifacts().find_artifact("c1", "data_table")
    assert artifact.status == ArtifactStatus.COMPLETE.value
    assert artifact.items and all({"subject", "attribute", "value"} <= set(item) for item in artifact.items)


# --- slide decks ----------------------------------------------------------------------


class SlidesClient(FakeClient):
    """FakeClient, plus the deck calls: bullets per batch, one outline, one critique."""

    def __init__(self, outline_fails=False, **kwargs):
        super().__init__(**kwargs)
        self.outline_fails = outline_fails
        self.outline_calls = 0

    async def generate_text(self, prompt, max_tokens=None, temperature=None, **_):
        if "presentation editor reviewing a slide deck" in prompt:
            self.review_calls = getattr(self, "review_calls", 0) + 1
            assert "source: summary of content" in prompt, "the critic must see each bullet's source"
            scores = dict.fromkeys(("headlines", "focus", "concise", "fidelity", "flow", "takeaways", "language"), 5)
            return json.dumps(
                {
                    "findings": [],
                    "scores": scores,
                    "edits": [
                        {
                            "op": "retitle",
                            "rule": "S1",
                            "slide": 1,
                            "bullet": 0,
                            "takeaway": 0,
                            "to_slide": 0,
                            "text": "Overview, edited",
                            "layout": "",
                        }
                    ],
                }
            )

        if "list of bullets" in prompt:
            self.outline_calls += 1
            if self.outline_fails:
                return "not json"
            numbers = [int(line.split(".")[0]) for line in prompt.splitlines() if line[:1].isdigit()]
            # The first bullet is left out on purpose: it must land on the "More" slide.
            return json.dumps(
                {
                    "title": "The deck",
                    "subtitle": "What the documents cover.",
                    "slides": [
                        {"title": "Overview", "members": [n for n in numbers if n % 2 and n != 1] or [3]},
                        {"title": "Details", "members": [n for n in numbers if not n % 2] or [2]},
                    ],
                    "takeaways": ["First takeaway.", "Second takeaway.", "Third takeaway."],
                }
            )

        if "bullets for simple summary" in prompt and "### Summary" in prompt:
            self.generate_calls += 1
            orders = [int(line.split()[-1]) for line in prompt.splitlines() if line.startswith("### Summary")]
            return json.dumps(
                {
                    "points": [
                        {"bullet": f"Point {order}.", "chunk_order": order} for order in orders[: self.items_per_call]
                    ]
                }
            )

        return await super().generate_text(prompt, max_tokens=max_tokens, temperature=temperature)


async def test_a_slide_deck_puts_every_bullet_on_a_slide(notebook, fake_db):
    client = await notebook(chunk_count=25, client=SlidesClient())

    await studio._run_generation("c1", ArtifactKind.SLIDE_DECK.value)

    artifact = await fake_db.artifacts().find_artifact("c1", "slide_deck")

    assert artifact.status == ArtifactStatus.COMPLETE.value
    assert client.outline_calls == 1
    assert client.review_calls == 1
    assert len(artifact.items) == 8, "no bullet is lost to the outline"
    assert not any("source_summary" in item for item in artifact.items), "the reviewer's notes are not stored"
    slides = [item["slide"] for item in artifact.items]
    assert slides == sorted(slides, key=["Overview, edited", "Details", "More from your sources"].index)
    assert artifact.items[0]["slide_info"]["layout"] == "bullets"
    # The bullet no slide claimed joins a slide from its own document.
    assert "More from your sources" not in slides
    assert artifact.items[0]["deck_title"] == "The deck"
    assert artifact.items[0]["deck_takeaways"] == ["First takeaway.", "Second takeaway.", "Third takeaway."]
    assert sum("deck_title" in item for item in artifact.items) == 1
    assert all(item["asset_id"] == "a1" for item in artifact.items)


async def test_a_failed_slide_outline_keeps_the_bullets(notebook, fake_db):
    await notebook(chunk_count=13, client=SlidesClient(outline_fails=True))

    await studio._run_generation("c1", ArtifactKind.SLIDE_DECK.value)

    artifact = await fake_db.artifacts().find_artifact("c1", "slide_deck")
    assert artifact.status == ArtifactStatus.COMPLETE.value
    assert len(artifact.items) == 4
    assert not any("slide" in item for item in artifact.items)
    assert not any("source_summary" in item for item in artifact.items)


# --- infographics ----------------------------------------------------------------------


class InfographicClient(FakeClient):
    """FakeClient, plus the poster calls: facts per batch, then one outline."""

    def __init__(self, **kwargs):
        super().__init__(items_per_call=6, **kwargs)
        self.outline_calls = 0

    async def generate_text(self, prompt, max_tokens=None, temperature=None, **_):
        if "Lay them out as one infographic poster" in prompt:
            self.outline_calls += 1
            numbers = [int(line.split(".")[0]) for line in prompt.splitlines() if line[:1].isdigit()]
            stats = [n for n in numbers if n % 2][:3]
            return json.dumps(
                {
                    "title": "Shares across the notebook",
                    "subtitle": "What the documents cover",
                    "takeaway": "Shares differ by chunk",
                    "blocks": [
                        {
                            "type": "chart",
                            "heading": "Shares",
                            "members": stats,
                            "left_label": "",
                            "right_label": "",
                            "left_members": [],
                        },
                        {
                            "type": "steps",
                            "heading": "Steps",
                            "members": [n for n in numbers if not n % 2][:3],
                            "left_label": "",
                            "right_label": "",
                            "left_members": [],
                        },
                    ],
                }
            )

        if "infographic" in prompt and "### Summary" in prompt:
            self.generate_calls += 1
            orders = [int(line.split()[-1]) for line in prompt.splitlines() if line.startswith("### Summary")]
            return json.dumps(
                {
                    "facts": [
                        {
                            "text": f"Share of part {order} is {order}%",
                            "kind": "stat",
                            "value": f"{order}%",
                            "label": "share",
                            "date": "",
                            "chunk_order": order,
                        }
                        for order in orders[: self.items_per_call]
                    ]
                }
            )

        return await super().generate_text(prompt, max_tokens=max_tokens, temperature=temperature)


async def test_an_infographic_lays_its_facts_out_in_blocks(notebook, fake_db):
    client = await notebook(chunk_count=13, client=InfographicClient())

    await studio._run_generation("c1", ArtifactKind.INFOGRAPHIC.value)

    artifact = await fake_db.artifacts().find_artifact("c1", "infographic")

    assert artifact.status == ArtifactStatus.COMPLETE.value
    assert client.outline_calls == 1, "a clean outline is not sent back"
    first = artifact.items[0]
    assert first["info_title"] == "Shares across the notebook"
    assert [b["type"] for b in first["info_blocks"]][:2] == ["chart", "steps"]
    chart = [item for item in artifact.items if item["block_type"] == "chart"]
    assert len(chart) == 3 and all(item["unit"] == "percent" for item in chart)
    assert all(item["asset_id"] == "a1" for item in artifact.items)
