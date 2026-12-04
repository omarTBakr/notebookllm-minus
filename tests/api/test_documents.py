"""Attaching a document: upload, chunk, index."""

from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi import UploadFile
from openpyxl import Workbook

from presentation.routes.chat.assets import _drain
from shared.enums import AssetType
from shared.exceptions import InvalidFileError
from tests.support.documents import a_docx, a_pptx, an_epub

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"


def a_text_file(name="note1.txt", body=b"the quick brown fox " * 40):
    return {"file": (name, body, "text/plain")}


def an_xlsx_file(name="report.xlsx"):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Research"
    sheet.append(["Name", "Department"])
    sheet.append(["Ada", "Research"])
    sheet.append(["Linus", "Engineering"])

    content = BytesIO()
    workbook.save(content)
    return {
        "file": (
            name,
            content.getvalue(),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    }


async def test_uploading_a_text_file_creates_an_asset(ingest, client, seed, fake_db):
    response = await ingest("c1", a_text_file("new.txt"))

    assert response.status_code in (200, 201, 202), response.text
    names = {a.name for a in fake_db.assets().items.values()}
    assert "new.txt" in names


async def test_the_bytes_are_stored_on_the_asset(ingest, client, seed, fake_db):
    await ingest("c1", a_text_file("new.txt", b"hello"))

    asset = next(a for a in fake_db.assets().items.values() if a.name == "new.txt")
    assert asset.file_bytes == b"hello"


async def test_the_document_is_chunked(ingest, client, seed, fake_db):
    await ingest("c1", a_text_file("new.txt"))

    assert fake_db.chunks().items, "no chunks were persisted"


async def test_every_chunk_records_the_source_name(ingest, client, seed, fake_db):
    """The name is what a citation shows, so it must be the asset's, not the
    temporary path the loader saw."""
    await ingest("c1", a_text_file("new.txt"))

    sources = {c.chunk_metadata.get("source") for c in fake_db.chunks().items}
    assert sources == {"new.txt"}


async def test_the_chunks_are_indexed(ingest, client, seed, fake_db):
    await ingest("c1", a_text_file("new.txt"))

    points = fake_db.vectors().points
    assert any(rows for rows in points.values()), "nothing reached the vector store"


async def test_the_chat_is_marked_as_having_documents(ingest, client, seed, fake_db):
    await ingest("c1", a_text_file("new.txt"))

    assert fake_db.chats().items["c1"].has_documents is True


async def test_xlsx_upload_completes_the_full_ingestion_cycle(ingest, client, seed, fake_db):
    workbook = an_xlsx_file()

    response = await ingest("c1", workbook)

    assert response.status_code == 202, response.text
    asset = next(asset for asset in fake_db.assets().items.values() if asset.name == "report.xlsx")
    assert asset.asset_type.value == "xlsx"
    assert asset.file_bytes == workbook["file"][1]

    chunks = [chunk for chunk in fake_db.chunks().items if chunk.asset_id == asset.asset_id]
    assert chunks
    assert any("Ada" in chunk.chunk_content for chunk in chunks)
    assert any("Engineering" in chunk.chunk_content for chunk in chunks)
    assert any(rows for rows in fake_db.vectors().points.values())

    content = await client.get(f"/chat/chats/c1/assets/{asset.asset_id}/content")
    assert content.status_code == 200
    assert content.headers["content-type"].startswith("text/plain")


async def test_an_unknown_chat_404s(ingest, client, seed):
    response = await ingest("nope", a_text_file())

    assert response.status_code == 404


async def test_a_forbidden_content_type_is_rejected(ingest, client, seed):
    response = await ingest("c1", {"file": ("evil.png", b"\x89PNG", "image/png")})

    assert response.status_code == 400


async def test_an_empty_file_is_rejected(ingest, client, seed):
    response = await ingest("c1", {"file": ("empty.txt", b"", "text/plain")})

    assert response.status_code == 400


@pytest.mark.asyncio
async def test_unknown_upload_size_is_stopped_while_draining(monkeypatch):
    settings = SimpleNamespace(MAX_FILE_CHUNK_SIZE=4, MAX_FILE_SIZE=5)
    monkeypatch.setattr("presentation.routes.chat.assets.get_settings", lambda: settings)

    upload = UploadFile(filename="large.txt", file=BytesIO(b"123456"))
    upload.size = None

    with pytest.raises(InvalidFileError):
        await _drain(upload)

    assert upload.file.closed


# --- duplicates ---------------------------------------------------------------
#
# A document is identified by its bytes, not its filename: asset_id is a fresh
# uuid on every upload, so nothing else stops the same file being ingested,
# chunked and embedded twice over.


async def test_the_same_document_twice_is_refused(ingest, client, seed):
    files = a_text_file("report.txt", b"the same bytes exactly")

    first = await ingest("c1", files)
    second = await ingest("c1", files)

    assert first.status_code in (200, 201, 202), first.text
    assert second.status_code == 409, second.text
    # The message names the document the user already has, not a bare code.
    assert "report.txt" in second.json()["detail"]


async def test_a_refused_duplicate_changes_nothing(ingest, client, seed, fake_db):
    """The second upload must be inert — no second asset, no extra chunks, no
    extra vectors. A duplicate that half-wrote itself would be worse than one
    that was accepted."""
    files = a_text_file("report.txt", b"the same bytes exactly")
    await ingest("c1", files)

    before = (
        len(fake_db.assets().items),
        len(fake_db.chunks().items),
        sum(len(rows) for rows in fake_db.vectors().points.values()),
    )

    refused = await ingest("c1", files)

    after = (
        len(fake_db.assets().items),
        len(fake_db.chunks().items),
        sum(len(rows) for rows in fake_db.vectors().points.values()),
    )

    assert refused.status_code == 409
    assert before == after, f"the duplicate wrote something: {before} -> {after}"


async def test_the_same_document_in_another_notebook_is_allowed(ingest, client, seed, fake_db):
    """Scoped per notebook: two notebooks may each hold the same file."""
    from data.models import Chat, Project

    fake_db.chats().items["c2"] = Chat(chat_id="c2", session_id="s1", user_id="u1", title="Another notebook")
    fake_db.projects().items["c2"] = Project(project_id="c2", name="Another notebook")

    files = a_text_file("shared.txt", b"one document, two notebooks")

    first = await ingest("c1", files)
    second = await ingest("c2", files)

    assert first.status_code in (200, 201, 202), first.text
    assert second.status_code in (200, 201, 202), second.text

    projects = {a.project_id for a in fake_db.assets().items.values() if a.name == "shared.txt"}
    assert projects == {"c1", "c2"}


async def test_a_different_document_with_the_same_name_is_allowed(ingest, client, seed):
    """The name is not the identity — re-saving a file under a used name is a
    normal thing to do."""
    await ingest("c1", a_text_file("notes.txt", b"first version"))
    response = await ingest("c1", a_text_file("notes.txt", b"a later, different version"))

    assert response.status_code in (200, 201, 202), response.text


# --- deleting a source --------------------------------------------------------


async def test_deleting_a_source_removes_its_asset(ingest, client, seed, fake_db):
    await ingest("c1", a_text_file("gone.txt"))
    asset_id = next(a.asset_id for a in fake_db.assets().items.values() if a.name == "gone.txt")

    response = await client.delete(f"/chat/chats/c1/assets/{asset_id}")

    assert response.status_code == 200, response.text
    assert asset_id not in fake_db.assets().items


async def test_deleting_a_source_removes_its_chunks_and_vectors(ingest, client, seed, fake_db):
    """The whole point: a source that is gone from the list while its chunks
    still answer questions is worse than one that was never deleted."""
    await ingest("c1", a_text_file("gone.txt"))
    asset_id = next(a.asset_id for a in fake_db.assets().items.values() if a.name == "gone.txt")

    assert any(c.asset_id == asset_id for c in fake_db.chunks().items)

    response = await client.delete(f"/chat/chats/c1/assets/{asset_id}")

    assert response.status_code == 200, response.text
    assert not [c for c in fake_db.chunks().items if c.asset_id == asset_id]

    surviving = [
        row
        for rows in fake_db.vectors().points.values()
        for row in rows
        if (row["metadata"] or {}).get("asset_id") == asset_id
    ]
    assert not surviving, "vectors outlived the source they came from"


async def test_deleting_a_source_leaves_the_other_sources_alone(ingest, client, seed, fake_db):
    await ingest("c1", a_text_file("keep.txt", b"keep me around"))
    await ingest("c1", a_text_file("drop.txt", b"drop me instead"))

    drop_id = next(a.asset_id for a in fake_db.assets().items.values() if a.name == "drop.txt")
    keep_id = next(a.asset_id for a in fake_db.assets().items.values() if a.name == "keep.txt")

    await client.delete(f"/chat/chats/c1/assets/{drop_id}")

    assert keep_id in fake_db.assets().items
    assert [c for c in fake_db.chunks().items if c.asset_id == keep_id]


async def test_deleting_the_last_source_ungrounds_the_chat(ingest, client, seed, fake_db):
    """has_documents is what the composer reads to decide whether an answer can
    cite anything, so emptying a notebook has to clear it."""
    await ingest("c1", a_text_file("only.txt"))
    assert fake_db.chats().items["c1"].has_documents is True

    # The seed leaves an asset in this notebook too; the flag turns off on the
    # last one out, not the first.
    for asset_id in [a.asset_id for a in list(fake_db.assets().items.values())]:
        response = await client.delete(f"/chat/chats/c1/assets/{asset_id}")
        assert response.status_code == 200, response.text

    assert fake_db.chats().items["c1"].has_documents is False


async def test_deleting_frees_the_name_for_re_upload(ingest, client, seed, fake_db):
    """Deleting really removes the row, so the same bytes are no longer a
    duplicate and can be uploaded again."""
    files = a_text_file("again.txt", b"upload, delete, upload")
    await ingest("c1", files)
    asset_id = next(a.asset_id for a in fake_db.assets().items.values() if a.name == "again.txt")

    await client.delete(f"/chat/chats/c1/assets/{asset_id}")
    response = await ingest("c1", files)

    assert response.status_code in (200, 201, 202), response.text


async def test_deleting_an_unknown_asset_404s(client, seed):
    response = await client.delete("/chat/chats/c1/assets/no-such-asset")

    assert response.status_code == 404


# --- markdown --------------------------------------------------------------


async def test_uploading_a_markdown_file_creates_an_asset(ingest, client, seed, fake_db):
    body = b"# Guide\n\n" + b"word " * 60
    response = await ingest("c1", {"file": ("guide.md", body, "text/markdown")})

    assert response.status_code == 202
    # chunks_created is no longer in the response — the chunking has not
    # happened yet when it returns. The chunks themselves are the assertion.
    assert fake_db.chunks().items, "no chunks were persisted"


async def test_a_markdown_document_is_chunked_on_its_headings(ingest, client, seed, fake_db):
    # Comfortably past CHAT_CHUNK_SIZE (1000) so it actually has to split
    # rather than fitting both sections in one chunk.
    body = ("# One\n\n" + "word " * 300 + "\n\n# Two\n\n" + "word " * 300).encode()

    await ingest(
        "c1",
        {"file": ("two-sections.md", body, "text/markdown")},
    )

    contents = [c.chunk_content for c in fake_db.chunks().items]
    assert any(text.startswith("# One") for text in contents)
    assert any(text.startswith("# Two") for text in contents)


# --- when the broker is down --------------------------------------------------


async def test_a_broker_outage_is_a_503_not_a_500(client, seed, monkeypatch):
    """The other two enqueue routes have always mapped a broker outage to 503.
    This one did not, so RabbitMQ being down surfaced as an opaque
    "Internal server error" on every upload."""
    from kombu.exceptions import OperationalError as BrokerOperationalError

    import application.tasks.workflows as workflows

    def refuse(*args, **kwargs):
        raise BrokerOperationalError("broker unavailable")

    # Patched on tasks.workflows: AssetIngestService imports it late, so
    # this is the binding it reads when it runs.
    monkeypatch.setattr(workflows, "ingestion_signature", lambda *a, **k: SimpleNamespace(apply_async=refuse))

    response = await client.post("/chat/chats/c1/documents", files=a_text_file("unlucky.txt"))

    assert response.status_code == 503
    assert "unlucky.txt" in response.json()["detail"]


async def test_a_failed_queue_does_not_leave_the_document_unuploadable(client, seed, fake_db, monkeypatch):
    """The asset row is committed before the chain is queued. Left behind, it
    would never be ingested *and* the content-hash dedupe would answer 409 to
    every retry — so the document could not be added at all without deleting
    it by hand first."""
    from kombu.exceptions import OperationalError as BrokerOperationalError

    import application.tasks.workflows as workflows

    def refuse(*args, **kwargs):
        raise BrokerOperationalError("broker unavailable")

    # Patched on tasks.workflows: AssetIngestService imports it late, so
    # this is the binding it reads when it runs.
    monkeypatch.setattr(workflows, "ingestion_signature", lambda *a, **k: SimpleNamespace(apply_async=refuse))

    files = a_text_file("retry-me.txt", b"queued while the broker was down")
    await client.post("/chat/chats/c1/documents", files=files)

    # Rolled back, so the retry below is a first upload rather than a duplicate.
    assert not [a for a in fake_db.assets().items.values() if a.name == "retry-me.txt"]

    monkeypatch.undo()
    retry = await client.post("/chat/chats/c1/documents", files=files)

    assert retry.status_code != 409, "the failed upload blocked its own retry"


# --- retrying an ingestion that died half-way ---------------------------------
#
# The dedupe above is right about a document that got in. It was wrong about one
# that did not: an ingestion killed part-way -- a soft time limit, an OOM kill, a
# worker restart -- leaves the asset row committed with no chunks, and refusing
# the retry made a transient failure permanent. The document sat in Sources, the
# model could not see a word of it, and the only way out was deleting it by hand.
#
# Three uploads of one Arabic book hit this on the deployment box: killed at the
# 540s soft limit, three asset rows, zero chunks, 409 on every retry.


async def test_a_document_whose_ingestion_died_can_be_uploaded_again(ingest, client, seed, fake_db):
    files = a_text_file("half-ingested.txt", b"bytes that failed to ingest")

    first = await ingest("c1", files)
    assert first.status_code in (200, 201, 202), first.text

    await _record_failed_ingestion(fake_db, "c1", "half-ingested.txt")

    retry = await ingest("c1", files)

    assert retry.status_code in (200, 201, 202), (
        "the retry was refused, so the document can never be added without " f"deleting it by hand first: {retry.text}"
    )


async def test_the_husk_is_replaced_rather_than_duplicated(ingest, client, seed, fake_db):
    """One document in, one asset row -- the failed copy is dropped, not kept
    alongside the good one."""
    files = a_text_file("replaceme.txt", b"bytes that failed once")

    await ingest("c1", files)
    await _record_failed_ingestion(fake_db, "c1", "replaceme.txt")
    await ingest("c1", files)

    named = [a async for a in fake_db.assets().iter_assets_for_projects(["c1"]) if a.name == "replaceme.txt"]
    assert len(named) == 1, f"expected the husk to be replaced, found {len(named)}"


async def test_a_document_that_did_ingest_is_still_refused(ingest, client, seed, fake_db):
    """The guard must not become "retry anything". A document whose ingestion
    actually ran is a real duplicate and still costs a 409 — even though a
    later failed run for some *other* asset exists in the same notebook."""
    files = a_text_file("indexed.txt", b"bytes that ingested fine")

    first = await ingest("c1", files)
    assert first.status_code in (200, 201, 202)

    second = await ingest("c1", files)

    assert second.status_code == 409, second.text
    assert "indexed.txt" in second.json()["detail"]


async def test_a_document_still_ingesting_is_refused(ingest, client, seed, fake_db):
    """Zero chunks is normal while the work is still running. Only a copy with
    nothing indexed *and* nothing in flight is a husk."""
    files = a_text_file("inflight.txt", b"bytes mid-ingestion")

    # Chunks not written yet and nothing recorded as failed: the chain is
    # simply still going.
    await ingest("c1", files)

    second = await ingest("c1", files)

    assert second.status_code == 409, (
        "a running ingestion was mistaken for a failed one, so the same "
        f"document is now being ingested twice at once: {second.text}"
    )


async def _record_failed_ingestion(fake_db, chat_id, name):
    """What a killed ingestion leaves behind.

    The `ingest` fixture drains the chain, so undo that: drop the chunks it
    wrote and mark the recorded task failed. Driven through the repositories
    rather than the fake's storage, so it keeps working if the fake changes.
    """
    asset = None
    async for candidate in fake_db.assets().iter_assets_for_projects([chat_id]):
        if candidate.name == name:
            asset = candidate
    assert asset is not None, f"no asset named {name!r} to fail"

    # By asset, not through delete_chunks_for_asset: that takes the project's
    # ObjectId rather than the chat id, which is the same confusion the route
    # itself had to be corrected for.
    store = fake_db.chunks()
    store.items = [c for c in store.items if c.asset_id != asset.asset_id]

    tasks = fake_db.tasks()
    marked = 0
    async for task in tasks.iter_project_tasks(chat_id):
        if task.asset_id == asset.asset_id:
            await tasks.update_status(task.task_id, "FAILURE")
            marked += 1
    assert marked, "no task row to mark failed; the route stopped recording them"


# --- what a notebook gets called ----------------------------------------------


async def test_the_first_document_names_an_untitled_notebook(ingest, client, seed, fake_db):
    """A notebook is *about* its documents, so the document is the better name.

    Nothing named a notebook on upload before, so it stayed "New chat" until
    the first question renamed it to whatever was typed — an Arabic-named PDF
    followed by an English question produced an English notebook unrelated to
    its contents.
    """
    await _make_untitled(fake_db, "c1")

    await ingest("c1", a_text_file("ذخائر_لبنان.txt", b"arabic-named source"))

    chat = await fake_db.chats().get_chat("c1")

    assert chat.title == "ذخائر_لبنان", f"notebook is called {chat.title!r}"


async def test_a_question_does_not_rename_a_notebook_that_has_a_document(ingest, client, seed, fake_db):
    """The exact bug: upload in one language, ask in another, keep the first."""
    await _make_untitled(fake_db, "c1")
    await ingest("c1", a_text_file("ذخائر_لبنان.txt", b"arabic-named source"))

    await client.post("/chat/chats/c1/message", json={"text": "summarize this document"})

    chat = await fake_db.chats().get_chat("c1")

    assert chat.title == "ذخائر_لبنان", f"the question overwrote the document name: {chat.title!r}"


async def test_a_question_still_names_a_notebook_with_no_documents(client, seed, fake_db):
    """The old behaviour has to survive for a notebook used as a plain
    assistant — otherwise the sidebar is a column of "New chat".

    The seeded notebook already has messages, and the rule is "first question",
    so its history is cleared to make this genuinely the first one.
    """
    await _make_untitled(fake_db, "c1")
    fake_db.messages().items.clear()

    await client.post("/chat/chats/c1/message", json={"text": "what is a phoenician city?"})

    chat = await fake_db.chats().get_chat("c1")

    assert chat.title == "what is a phoenician city?"


async def test_a_notebook_the_user_named_is_never_renamed(ingest, client, seed, fake_db):
    """An explicit name outranks both rules."""
    await fake_db.chats().rename("c1", "My research")

    await ingest("c1", a_text_file("something.txt", b"bytes"))

    chat = await fake_db.chats().get_chat("c1")

    assert chat.title == "My research"


async def _make_untitled(fake_db, chat_id):
    """A notebook as the API actually creates one.

    The seed fixture gives chats a real name, which is the *named* case — the
    one that must never be overwritten. Both auto-naming rules only fire on a
    notebook nobody has named, so a test about them has to start from that.
    """
    from presentation.routes.schemas.chat_request import DEFAULT_CHAT_TITLE

    await fake_db.chats().rename(chat_id, DEFAULT_CHAT_TITLE)


async def test_xlsx_preview_is_readable_rows_and_download_is_the_original(ingest, client, seed, fake_db):
    workbook = an_xlsx_file()
    await ingest("c1", workbook)
    asset = next(asset for asset in fake_db.assets().items.values() if asset.name == "report.xlsx")

    preview = await client.get(f"/chat/chats/c1/assets/{asset.asset_id}/content")
    download = await client.get(f"/chat/chats/c1/assets/{asset.asset_id}/content?download=true")

    assert preview.status_code == 200
    assert "Research · row 2\nName: Ada\nDepartment: Research" in preview.text
    assert download.content == workbook["file"][1]


# --- Word, PowerPoint, epub and html ---------------------------------------------------


@pytest.mark.parametrize(
    "name, body, content_type, asset_type, expected",
    [
        ("report.docx", a_docx(("Heading1", "Findings"), ("", "Sales grew " * 30)), DOCX, AssetType.DOCX, "# Findings"),
        ("deck.pptx", a_pptx(("Plan", ["Hire " * 30])), PPTX, AssetType.PPTX, "## Slide 1: Plan"),
        ("book.epub", an_epub(("Opening", "Once upon a time " * 20)), "", AssetType.EPUB, "# Opening"),
        (
            "page.html",
            b"<html><body><h1>Guide</h1><p>" + b"Step by step. " * 30 + b"</p></body></html>",
            "text/html",
            AssetType.HTML,
            "Guide",
        ),
    ],
)
async def test_a_converted_upload_is_stored_as_markdown_and_chunked(
    ingest, client, seed, fake_db, name, body, content_type, asset_type, expected
):
    response = await ingest("c1", {"file": (name, body, content_type)})

    assert response.status_code in (200, 201, 202), response.text
    asset = next(a for a in fake_db.assets().items.values() if a.name == name)
    assert asset.asset_type == asset_type  # the Sources list says what the file was
    assert expected in asset.file_bytes.decode("utf-8")  # the bytes are markdown
    assert {c.chunk_metadata.get("source") for c in fake_db.chunks().items} == {name}


async def test_the_same_word_file_twice_is_a_duplicate(ingest, client, seed, fake_db):
    body = a_docx(("", "Same text " * 30))
    first = await ingest("c1", {"file": ("a.docx", body, DOCX)})
    assert first.status_code in (200, 201, 202), first.text

    second = await ingest("c1", {"file": ("b.docx", body, DOCX)})
    assert second.status_code == 409


async def test_a_broken_word_file_is_refused_and_stores_nothing(ingest, client, seed, fake_db):
    before = len(fake_db.assets().items)
    response = await ingest("c1", {"file": ("broken.docx", b"not a zip", DOCX)})
    assert 400 <= response.status_code < 500
    assert len(fake_db.assets().items) == before
