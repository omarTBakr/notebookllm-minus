"""The pixels behind chunks, cut back out of their assets on demand.

An answer can also show a vision model the whole PDF pages its passages came
from (load_hit_pages). For image chunks this is used twice: to hand a vision model the figures an answer cites, and to serve
a citation's thumbnail. In both cases the chunk only records *where* the
picture is (page and bounding box); the bytes come from the stored asset,
rendered by ImageRegionService.render_region, which caches recent crops.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import dataclass

from data.models import AssetModel, ChunkModel
from shared.enums import AssetType
from shared.utils import get_logger, get_settings

from ..ingest.ImageRegionService import render_asset_region, render_chunk
from .citations import chunks_for_keys, keys_from_hits, located_from_metadata

logger = get_logger(__name__)

ImageMap = dict[tuple[str, int], tuple[bytes, str]]

# Clipped to the page when drawn, so it always means "all of it".
_WHOLE_PAGE = [0.0, 0.0, 1e6, 1e6]


@dataclass
class PagePicture:
    """A PDF page, and the ``(asset_id, chunk_order)`` of every hit taken from it."""

    picture: tuple[bytes, str]
    label: str
    keys: list[tuple[str, int]]


async def load_hit_images(db, hits: list[dict], max_side: int | None = None) -> ImageMap:
    """``{(asset_id, chunk_order): (bytes, mime)}`` for the image chunks among *hits*.

    Never raises: a picture that cannot be produced is simply left out, and
    the model reads that hit's caption instead.
    """
    max_side = max_side or get_settings().IMAGE_MAX_SIDE_PX

    rows = await chunks_for_keys(db, keys_from_hits(hits), what="load pictures")

    # Only the image chunks need their asset's bytes, so a text-only answer
    # reads no asset at all.
    by_asset: dict[str, list[tuple[int, object]]] = defaultdict(list)
    for (asset_id, order), chunk in rows.items():
        if (chunk.chunk_metadata or {}).get("kind") == "image":
            by_asset[asset_id].append((order, chunk))

    assets_model = AssetModel(db)
    images: ImageMap = {}

    for asset_id, chunks in by_asset.items():
        try:
            asset = await assets_model.get_asset(asset_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not load pictures for asset %r: %s", asset_id, exc)
            continue

        if asset is None or not asset.file_bytes:
            continue

        for order, chunk in chunks:
            try:
                images[(asset_id, order)] = render_chunk(asset, chunk.chunk_metadata, max_side)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Could not render picture %s:%s: %s", asset_id, order, exc)

    return images


async def load_hit_pages(db, hits: list[dict], limit: int, max_side: int | None = None) -> list[PagePicture]:
    """The PDF pages *hits* came from, each once, in the order of the hits.

    At most *limit* pages. Hits without a page (a note, a transcript, a web
    result) and sources that are not PDFs are passed over. Never raises: a
    page that cannot be drawn is left out.
    """
    if limit <= 0:
        return []

    max_side = max_side or get_settings().IMAGE_MAX_SIDE_PX
    keys = keys_from_hits(hits)
    rows = await chunks_for_keys(db, keys, what="find pages")

    wanted: dict[tuple[str, int], tuple[str, list[tuple[str, int]]]] = {}
    for key in dict.fromkeys(keys):
        located = located_from_metadata(rows[key].chunk_metadata) if key in rows else None
        if located is None or located["page_number"] is None:
            continue
        _, from_page = wanted.setdefault((key[0], located["page_number"]), (located["page_label"], []))
        from_page.append(key)

    assets_model = AssetModel(db)
    assets: dict[str, object] = {}
    pages: list[PagePicture] = []

    for (asset_id, number), (label, from_page) in wanted.items():
        if len(pages) == limit:
            break
        try:
            if asset_id not in assets:
                assets[asset_id] = await assets_model.get_asset(asset_id)
            asset = assets[asset_id]
            if asset is None or asset.asset_type != AssetType.PDF or not asset.file_bytes:
                continue
            # In a thread: a full page takes tens of milliseconds to draw.
            picture = await asyncio.to_thread(render_asset_region, asset, number - 1, _WHOLE_PAGE, max_side)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not show page %s of asset %r: %s", number, asset_id, exc)
            continue
        pages.append(PagePicture(picture, label, from_page))

    return pages


async def load_chunk_image(db, asset, chunk_order: int, max_side: int | None = None) -> tuple[bytes, str] | None:
    """One image chunk's picture, or None when the chunk is not an image."""
    chunks = await ChunkModel(db).get_chunks_by_orders(asset.asset_id, [chunk_order])
    chunk = chunks.get(chunk_order)
    if chunk is None or (chunk.chunk_metadata or {}).get("kind") != "image":
        return None
    return render_chunk(asset, chunk.chunk_metadata, max_side or get_settings().IMAGE_MAX_SIDE_PX)
