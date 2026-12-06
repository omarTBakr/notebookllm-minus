"""Generated study material: flashcard decks and quizzes.

Two endpoints and one idea. `POST` starts a generation and returns
immediately; `GET` returns whatever exists *so far*, with a status saying
whether more is coming. That second part is what makes the panel usable: a
694-chunk book takes minutes to work through, and the alternative — a spinner
until it is all done — was the design this replaced.

Progress is not reported here. The task writes a `task_executions` row like any
other, so the browser polls the same `/indexing` endpoint the upload already
uses rather than growing a second progress mechanism that could disagree
with it.
"""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from application.services.studio.slide_deck_pptx import (
    LABELS,
    build_pptx,
    deck_shape,
    file_name,
    is_rtl,
)
from application.services.studio.slide_theme import design, get_theme
from presentation import dependencies as deps
from shared.enums import ArtifactKind, ArtifactStatus, Language
from shared.exceptions import InvalidInputError, NotFoundError

studio_router = APIRouter()


def _parse_kind(kind: str) -> ArtifactKind:
    """The URL segment as a kind, or a 400 naming what is available.

    ArtifactKind holds only what has a generator behind it, so an unbuilt
    Studio tile cannot be started by guessing its name in a URL.
    """
    try:
        return ArtifactKind(kind)
    except ValueError:
        raise InvalidInputError(
            f"{kind!r} is not something that can be generated. "
            f"Available: {', '.join(k.value for k in ArtifactKind)}"
        ) from None


@studio_router.post("/chats/{chat_id}/studio/{kind}")
async def generate_artifact(chat_id: str, kind: str, http_request: Request, language: str = ""):
    """Start generating a deck or quiz for this notebook.

    ``?language=ar`` writes the set in that language instead of the
    notebook's: the slide deck asks the user which one they want.

    202 with the task id, or 200 with the id of the run already in flight — the
    same distinction the ingestion routes draw, so a caller can tell "started"
    from "already going" rather than accidentally queueing a second identical
    job when someone double-clicks a tile.
    """
    artifact_kind = _parse_kind(kind)
    if language and language not in {lang.value for lang in Language}:
        raise InvalidInputError(
            f"{language!r} is not a language Studio writes in. Available: {', '.join(lang.value for lang in Language)}"
        )

    started = await deps.studio(http_request).start(chat_id, artifact_kind, language or None)

    if started.already_running:
        return JSONResponse(
            status_code=200,
            content={
                "chat_id": chat_id,
                "kind": artifact_kind.value,
                "task_id": started.task_id,
                "status": "already running",
            },
        )

    return JSONResponse(
        status_code=202,
        content={
            "chat_id": chat_id,
            "kind": artifact_kind.value,
            "task_id": started.task_id,
            "artifact_id": started.artifact_id,
            "status": "queued",
        },
    )


@studio_router.get("/chats/{chat_id}/studio/{kind}")
async def read_artifact(chat_id: str, kind: str, http_request: Request):
    """The current set, however far along it is.

    Returns partial results deliberately. `status` says whether more is coming,
    and the UI renders what it has rather than waiting -- which is the whole
    reason the generator appends per batch instead of writing once at the end.

    200 with `exists: false` rather than 404 for a notebook that has never
    generated this kind: the browser asks on every panel open, and a 404 there
    is an ordinary state dressed as an error.
    """
    artifact_kind = _parse_kind(kind)

    artifact = await deps.studio(http_request).find(chat_id, artifact_kind)

    if artifact is None:
        return JSONResponse(
            status_code=200,
            content={
                "chat_id": chat_id,
                "kind": artifact_kind.value,
                "exists": False,
                "items": [],
            },
        )

    return JSONResponse(
        status_code=200,
        content={
            "chat_id": chat_id,
            "kind": artifact_kind.value,
            "exists": True,
            "artifact_id": artifact.artifact_id,
            "status": str(artifact.status),
            "items": artifact.items,
            "count": len(artifact.items),
            "task_id": artifact.source_task_id,
            "error": artifact.error,
        },
    )


PPTX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.presentation"


#: Longest side of a figure put into a .pptx, in pixels.
FIGURE_SIDE_PX = 1024


@studio_router.get("/chats/{chat_id}/studio/slide_deck/themes")
async def slide_deck_themes(chat_id: str):
    """How slides look: the themes, their colours and background art, and where
    every box sits. The viewer draws from this so it matches the .pptx, which
    is drawn from the same definition (slide_theme.py)."""
    return JSONResponse(status_code=200, content=design(), headers={"Cache-Control": "private, max-age=3600"})


@studio_router.get("/chats/{chat_id}/studio/slide_deck/pptx")
async def download_slide_deck(chat_id: str, http_request: Request, theme: str = ""):
    """The finished slide deck as a PowerPoint file, in *theme* (default when
    the name is not a theme).

    Built on request from the stored items rather than stored itself: the
    items are the deck, and a second copy could disagree with them. 409 while
    the deck is still generating or has failed -- a half-arranged file would
    be mistaken for the finished one -- and 404 when there is none.
    """
    artifact = await deps.studio(http_request).find(chat_id, ArtifactKind.SLIDE_DECK)

    if artifact is None or not artifact.items:
        return JSONResponse(status_code=404, content={"detail": "This notebook has no slide deck yet."})

    if artifact.status != ArtifactStatus.COMPLETE:
        return JSONResponse(status_code=409, content={"detail": "The slide deck is not finished yet."})

    asset_names = await deps.studio(http_request).asset_names({i.get("asset_id") for i in artifact.items})
    labels = LABELS[is_rtl(artifact.items)]
    deck = deck_shape(artifact.items, default_title=labels["title"], other=labels["other"])

    # The figures, cut from their documents as a citation thumbnail is. One
    # that is gone (its document deleted since) leaves an empty frame.
    figures = {}
    for slide in deck.slides:
        figure = slide.figure or {}
        key = (figure.get("asset_id"), figure.get("chunk_order"))
        if None in key or key in figures:
            continue
        try:
            _, data, _ = await deps.sources(http_request).chunk_image(chat_id, key[0], key[1], FIGURE_SIDE_PX)
            figures[key] = data
        except NotFoundError:
            continue

    return Response(
        content=build_pptx(artifact.items, asset_names, get_theme(theme).id, figures),
        media_type=PPTX_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{file_name(deck.title)}"'},
    )


# No DELETE endpoint. Regenerating replaces the set -- create_artifact upserts
# on (chat_id, kind) and resets the items -- so discarding one is what starting
# another already does. The repository can only delete a notebook's artifacts
# wholesale, and a per-kind delete existing solely to back an endpoint nothing
# asked for would be a method to maintain for no caller.
