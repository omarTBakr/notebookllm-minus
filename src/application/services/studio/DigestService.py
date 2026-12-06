"""A document's digest: its key points, made once from its chunk summaries.

Studio used to walk every chunk summary of a notebook for every tile, ten per
model call: a 694-chunk book was seventy generation calls before a deck or a
poster could even be laid out, and the same seventy again for the quiz. The
digest is made once per document -- at ingest, by the last summary batch, or
by Studio for a document that has none -- and every tile generates from it.

How it is made:

- A document with no more chunks than DIGEST_POINTS keeps its chunk summaries
  as its points, with no model call: that is already a digest-sized list.
- A longer one is read in windows of WINDOW summaries, in order. Each window
  is asked for its share of the points (at least two), the facts that matter
  most, restated with their numbers and names, each citing the summary it came
  from. The number is batch-local and mapped back to the real chunk, exactly as
  ArtifactService.generate does; a number outside the window is dropped.
- A window whose call fails keeps evenly spaced chunk summaries instead, so a
  digest always covers the whole document.

Each point keeps the cited chunk's figure information (an image chunk, or the
figure a text chunk links to), so a slide built from a point can still show
its figure. `PointChunk` presents a point in the shape the generators already
take -- ``summary``, ``chunk_order``, ``asset_id``, ``chunk_metadata`` -- so no
generator changes.
"""

from dataclasses import dataclass, field

from data.models.digest import DigestPointSet
from shared.exceptions import StructuredOutputError
from shared.utils import get_logger, get_settings

from ..llm.structured_generation import generate_structured

logger = get_logger(__name__)

#: Chunk summaries one digest call reads.
WINDOW = 40
#: Points one window gives at least: one is a headline, two is a picture.
MIN_PER_WINDOW = 2


@dataclass
class PointChunk:
    """A digest point, shaped like the summarised chunk the generators read."""

    summary: str
    chunk_order: int
    asset_id: str
    chunk_metadata: dict = field(default_factory=dict)


def point_of(chunk, text: str | None = None) -> dict:
    """A stored point for *chunk*: its text and what the chunk shows."""
    metadata = getattr(chunk, "chunk_metadata", None) or {}
    point = {"text": (text if text is not None else chunk.summary).strip(), "chunk_order": chunk.chunk_order}
    if metadata.get("kind") == "image":
        point["chunk_kind"] = "image"
    linked = [n for n in metadata.get("linked_images") or [] if isinstance(n, int)]
    if linked:
        point["linked_image"] = linked[0]
    return point


def as_chunks(points: list[dict], asset_id: str) -> list[PointChunk]:
    """Stored points as the generators take them."""
    chunks = []
    for point in points:
        metadata = {}
        if point.get("chunk_kind") == "image":
            metadata["kind"] = "image"
        if isinstance(point.get("linked_image"), int):
            metadata["linked_images"] = [point["linked_image"]]
        chunks.append(PointChunk(point["text"], point["chunk_order"], asset_id, metadata))
    return chunks


def shares(total: int, target: int) -> list[int]:
    """Points asked of each window of a *total*-chunk document: *target* in all,
    by window size (largest remainders first), at least MIN_PER_WINDOW each."""
    windows = [min(WINDOW, total - start) for start in range(0, total, WINDOW)]
    exact = [size * target / total for size in windows]
    counts = [int(x) for x in exact]
    for at in sorted(range(len(windows)), key=lambda i: exact[i] - counts[i], reverse=True)[: target - sum(counts)]:
        counts[at] += 1
    return [max(MIN_PER_WINDOW, count) for count in counts]


def evenly(window: list, count: int) -> list:
    """*count* items spread across *window*, first and last included."""
    if count >= len(window):
        return list(window)
    if count == 1:
        return [window[0]]
    step = (len(window) - 1) / (count - 1)
    return [window[round(i * step)] for i in range(count)]


async def build_digest(client, parser, chunks: list, target: int | None = None) -> list[dict]:
    """The digest points of one document, from its summarised chunks in order.

    *chunks* are the document's chunks that have a summary. Returns points in
    chunk order.
    """
    target = target or get_settings().DIGEST_POINTS
    chunks = [c for c in chunks if getattr(c, "summary", "")]
    if len(chunks) <= target:
        return [point_of(c) for c in chunks]

    points: list[dict] = []
    for at, count in zip(range(0, len(chunks), WINDOW), shares(len(chunks), target), strict=True):
        window = chunks[at : at + WINDOW]
        points += await _window_points(client, parser, window, count)

    points.sort(key=lambda p: p["chunk_order"])
    return points


async def _window_points(client, parser, window: list, count: int) -> list[dict]:
    numbered = list(enumerate(window, start=1))
    summaries = "\n\n".join(
        parser.get("studio", "summary_prompt", {"num": num, "content": chunk.summary}) for num, chunk in numbered
    )
    prompt = parser.get("studio", "digest_prompt", {"summaries": summaries, "count": count})

    try:
        result = await generate_structured(
            client,
            prompt,
            DigestPointSet,
            salvage=True,
            max_items=count,
            max_tokens=get_settings().STUDIO_MAX_TOKENS,
        )
    except StructuredOutputError as exc:
        logger.warning("Digest window of %d summaries failed; keeping %d of its summaries: %s", len(window), count, exc)
        return [point_of(c) for c in evenly(window, count)]

    by_number = dict(numbered)
    points = []
    for entry in result.points[:count]:
        chunk = by_number.get(entry.chunk_order)
        if chunk is None:
            continue
        points.append(point_of(chunk, entry.text))

    dropped = min(len(result.points), count) - len(points)
    if dropped:
        logger.warning("Digest: dropped %d point(s) citing a summary outside the window of %d", dropped, len(window))
    if not points:
        logger.warning("Digest window of %d summaries gave no usable point; keeping its summaries", len(window))
        return [point_of(c) for c in evenly(window, count)]
    return points
