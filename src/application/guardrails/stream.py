"""Judging a streamed answer passage by passage, without stalling the stream.

The output guardrail cannot see an answer before it exists, and holding the
whole answer back until it is finished would throw away streaming. So the
answer is cut into passages, each at least GUARDRAIL_OUTPUT_CHUNK_CHARS long
(the first one only GUARDRAIL_OUTPUT_FIRST_CHUNK_CHARS, so text appears early)
and ending at a sentence boundary, and each passage is judged while the model
keeps writing the next one:

    model ──deltas──▶ buffer ──passage──▶ check (in flight) ──▶ released in order

A passage reaches the reader only once its own check has passed, and always in
order: passage 3 waits for passage 2's verdict even if its own came back first.
A verdict is acted on as soon as it is back, whether or not the model has
produced anything new in the meantime.
When a check flags a passage, generation is stopped, everything not yet
released is dropped, and a ``guardrail`` event takes its place. The reader
keeps what was already shown, since it passed.

``thinking`` events pass straight through: the scratchpad is shown folded,
labelled as reasoning, and kept out of the stored answer.
"""

import asyncio
import re
from collections import deque
from collections.abc import AsyncIterator

from shared.utils import get_logger

from .base import OutputGuardrail

logger = get_logger(__name__)

#: A sentence ends at . ! ? (and Arabic ؟ ، ؛) followed by whitespace, or at a
#: line break. Markdown list items and headings end at the line break.
_BOUNDARY = re.compile(r"(?:[.!?؟؛]+[\"')\]]*\s+)|\n+")


def split_point(buffer: str, min_chars: int) -> int | None:
    """Where to cut *buffer* into a passage, or None to keep buffering.

    The first sentence boundary at or after *min_chars*. If none arrives by
    twice that length (one long run-on sentence, a code block), cut at the last
    space instead, so the reader is never held back indefinitely.
    """
    if len(buffer) < min_chars:
        return None

    match = _BOUNDARY.search(buffer, min_chars - 1)
    if match:
        return match.end()

    if len(buffer) >= 2 * min_chars:
        space = buffer.rfind(" ", min_chars)
        return space + 1 if space > 0 else len(buffer)

    return None


async def _next_event(source: AsyncIterator[dict]) -> dict | None:
    """The source's next event, or None once it is exhausted."""
    try:
        return await anext(source)
    except StopAsyncIteration:
        return None


async def guard_stream(
    events: AsyncIterator[dict],
    guard: OutputGuardrail,
    question: str,
    min_chars: int,
    first_chars: int | None = None,
) -> AsyncIterator[dict]:
    """Re-emit *events* with every ``delta`` held until its passage passes.

    The first passage may be shorter (*first_chars*), so the reader sees text
    after one short check rather than after a full passage. The source and the
    oldest verdict are awaited together, so a passage is released the moment
    its verdict is back, not when the model next produces a token.
    """
    first_chars = min(first_chars or min_chars, min_chars)
    buffer = ""
    released: list[str] = []
    pending: deque[tuple[str, asyncio.Task]] = deque()
    done_event: dict | None = None
    blocked = None
    finished = False
    next_event: asyncio.Task | None = None

    def enqueue(passage: str) -> None:
        # Context is everything ahead of this passage, shown or still pending:
        # a passage is judged as a continuation, not as a fragment.
        context = "".join(released) + "".join(text for text, _ in pending)
        task = asyncio.create_task(guard.check_passage(question, context, passage))
        pending.append((passage, task))

    def cut_passages() -> None:
        nonlocal buffer
        while True:
            limit = first_chars if not released and not pending else min_chars
            cut = split_point(buffer, limit)
            if cut is None:
                return
            passage, buffer = buffer[:cut], buffer[cut:]
            enqueue(passage)

    try:
        while not finished or pending:
            if not finished and next_event is None:
                next_event = asyncio.create_task(_next_event(events))

            waiting = {task for task in (next_event, pending[0][1] if pending else None) if task is not None}
            await asyncio.wait(waiting, return_when=asyncio.FIRST_COMPLETED)

            # Release whatever has passed, in order: passage 3 waits for 2.
            while pending and pending[0][1].done():
                passage, task = pending.popleft()
                verdict = task.result()
                if not verdict.safe:
                    blocked = verdict
                    break
                released.append(passage)
                yield {"type": "delta", "text": passage}

            if blocked is not None:
                break

            if next_event is not None and next_event.done():
                event, next_event = next_event.result(), None
                kind = event.get("type") if event is not None else "done"

                if kind == "delta":
                    buffer += event.get("text") or ""
                    cut_passages()
                elif kind == "done":
                    done_event = event
                    finished = True
                    # The model has finished: judge the tail with the rest.
                    if buffer:
                        enqueue(buffer)
                        buffer = ""
                else:
                    yield event

    finally:
        for _, task in pending:
            task.cancel()
        if next_event is not None:
            next_event.cancel()
            await asyncio.gather(next_event, return_exceptions=True)
        # Stop the model: closing the generator closes the provider's stream.
        aclose = getattr(events, "aclose", None)
        if aclose is not None:
            try:
                await aclose()
            except Exception as exc:  # pragma: no cover - best effort
                logger.debug("Could not close the answer stream: %s", exc)

    if blocked is not None:
        yield {
            "type": "guardrail",
            "stage": "output",
            "category": blocked.category,
            "message": guard.refusal_text(),
        }

    yield done_event or {"type": "done"}
