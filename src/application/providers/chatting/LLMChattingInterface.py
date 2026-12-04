"""The contract every text-generation backend implements.

Callers speak one dialect — a list of ``{"role": ..., "content": ...}`` dicts
using :class:`~enums.ChatRole` — and each provider translates it into whatever
its own SDK wants. That translation is the whole point of this layer: swapping
Anthropic for Cohere should be an ``.env`` edit, not a rewrite.
"""

import base64
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from time import perf_counter

from shared.enums import ChatRole
from shared.utils import get_logger, get_settings, tracing
from shared.utils.metrics import (
    GENERATION_COST,
    GENERATION_REQUESTS,
    GENERATION_SECONDS,
    GENERATION_TOKENS,
    GENERATION_TTFT_SECONDS,
)
from shared.utils.model_pricing import backend_of, cost_details


class LLMChattingInterface(ABC):
    """Base for chat providers.

    Concrete, not purely abstract, in the shape of ``BaseService``: the
    constructor holds the settings every provider needs and hands down a logger
    named after the subclass's own module.
    """

    # Whether this provider can be handed a JSON Schema and constrain its answer
    # to it (see `generate_text(json_schema=...)`). False means the schema is not
    # passed at all and the caller falls back to asking for it in the prompt and
    # repairing what comes back. A provider that can sets this True and accepts
    # `json_schema` in `_generate_text`.
    ENFORCES_SCHEMA = False

    def __init__(
        self,
        model_id: str,
        api_key: str | None = None,
        default_max_tokens: int = 1024,
        default_temperature: float = 0.1,
    ) -> None:

        # api_key is optional because a locally hosted backend (Ollama) has no
        # key to give; the factory decides which providers require one.
        self.api_key = api_key

        self.model_id = model_id

        self.default_max_tokens = default_max_tokens

        self.default_temperature = default_temperature

        # e.g. "application.providers.chatting.OpenAIChatProvider"
        self.logger = get_logger(type(self).__module__)

    async def generate_text(
        self,
        prompt: str,
        chat_history: list[dict] | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        json_schema: dict | None = None,
        images: list[tuple[bytes, str]] | None = None,
    ) -> str:
        """Answer *prompt*, optionally continuing *chat_history*.

        *images* are ``(bytes, mime)`` pairs attached to the new user turn,
        for a model with vision. Callers check the capability first; a
        provider that cannot send images drops them (see ``_without_images``).

        *json_schema* asks the vendor to constrain the answer to that JSON
        Schema. It is honoured only by providers with ``ENFORCES_SCHEMA`` and is
        silently dropped for the rest, so a caller can always pass it.

        Returns the assistant's text. Raises ``LLMProviderError`` if the vendor
        call fails or comes back without usable text — never returns ``None``
        or an empty string to signal failure.

        Concrete on purpose: this normalizes the messages and records the call,
        then hands off to :meth:`_generate_text`. Putting it here rather than in
        each provider means all five log the same fields in the same shape, and
        a provider cannot forget to.
        """
        messages = self._build_messages(prompt, chat_history, images)

        resolved_max_tokens = max_tokens or self.default_max_tokens

        resolved_temperature = temperature if temperature is not None else self.default_temperature

        # Counts and sizes only — never prompt or answer text. These lines go to
        # the same file and aggregator as everything else, and user documents
        # are exactly what should not be sitting in them.
        self.logger.debug(
            "Generating text (model=%s, messages=%d, max_tokens=%d, temperature=%s)",
            self.model_id,
            len(messages),
            resolved_max_tokens,
            resolved_temperature,
            extra={"provider": type(self).__name__, "model_id": self.model_id},
        )

        started = perf_counter()

        provider = type(self).__name__

        # One Langfuse generation per call, opened here so every provider is
        # traced identically. A no-op when tracing is off.
        generation = tracing.start_generation(
            "llm.generate",
            model=self.model_id,
            input=self._for_trace(messages),
            model_parameters={
                "max_tokens": resolved_max_tokens,
                "temperature": resolved_temperature,
            },
            metadata={
                "provider": provider,
                "json_schema": json_schema is not None and self.ENFORCES_SCHEMA,
            },
        )

        # Not logged here: a provider raises LLMProviderError and stays quiet,
        # and the handler in main.py logs it once. Counted, though -- the same
        # request/duration metrics stream_text records. Every Studio call and
        # every summary comes through here, not the stream, so without them the
        # generation-latency panel only ever showed the chat answers.
        try:
            if json_schema is not None and self.ENFORCES_SCHEMA:
                text = await self._generate_text(
                    messages, resolved_max_tokens, resolved_temperature, json_schema=json_schema
                )
            else:
                text = await self._generate_text(messages, resolved_max_tokens, resolved_temperature)
        except Exception as exc:
            GENERATION_REQUESTS.labels(provider, self.model_id, "error").inc()
            tracing.end_generation(
                generation,
                level="ERROR",
                status_message=f"{type(exc).__name__}: {exc}"[:500],
            )
            raise

        elapsed_ms = (perf_counter() - started) * 1000

        GENERATION_REQUESTS.labels(provider, self.model_id, "ok").inc()
        GENERATION_SECONDS.labels(provider, self.model_id).observe(elapsed_ms / 1000)
        tracing.end_generation(generation, output=text)

        self.logger.info(
            "Generated %d chars in %.0f ms (provider=%s, model=%s)",
            len(text),
            elapsed_ms,
            type(self).__name__,
            self.model_id,
            extra={
                "provider": type(self).__name__,
                "model_id": self.model_id,
                "duration_ms": round(elapsed_ms, 1),
                "response_chars": len(text),
            },
        )

        return text

    @abstractmethod
    async def _generate_text(self, messages: list[dict], max_tokens: int, temperature: float) -> str:
        """Call the vendor with already-normalized *messages* and resolved knobs.

        This is the one method a provider must write. *messages* is the neutral
        role/content format including the new user turn; translating it and the
        response is the provider's whole job.
        """

    async def stream_text(
        self,
        prompt: str,
        chat_history: list[dict] | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        images: list[tuple[bytes, str]] | None = None,
    ) -> AsyncIterator[dict]:
        """Answer *prompt*, yielding the text in pieces as it arrives.

        Same contract as generate_text — the concatenation of everything
        yielded is the answer — but the caller can show it as it lands instead
        of waiting for the whole thing.

        Yields ``{"kind": "thinking" | "content", "text": str}``. Reasoning
        models emit their scratchpad first; concatenating only the ``content``
        pieces gives the same string ``generate_text`` would have returned.

        **Not every backend truly streams.** Providers that do override
        :meth:`_stream_text`; the rest fall back to generating the full answer
        and yielding it as one piece, so this endpoint works for all of them
        and only the latency differs. Today Ollama and the OpenAI-compatible
        providers (OpenAI, NVIDIA, OpenRouter) stream; Anthropic, Google and
        Cohere do not.
        """
        messages = self._build_messages(prompt, chat_history, images)

        resolved_max_tokens = max_tokens or self.default_max_tokens

        resolved_temperature = temperature if temperature is not None else self.default_temperature

        self.logger.debug(
            "Streaming text (model=%s, messages=%d, max_tokens=%d, temperature=%s)",
            self.model_id,
            len(messages),
            resolved_max_tokens,
            resolved_temperature,
            extra={"provider": type(self).__name__, "model_id": self.model_id},
        )

        started = perf_counter()

        chars = 0
        chunks = 0
        thinking_chars = 0
        provider = type(self).__name__
        first_piece_at = None
        answer_parts: list[str] = []

        generation = tracing.start_generation(
            "llm.stream",
            model=self.model_id,
            input=self._for_trace(messages),
            model_parameters={
                "max_tokens": resolved_max_tokens,
                "temperature": resolved_temperature,
            },
            metadata={"provider": provider},
        )

        try:
            async for piece in self._stream_text(messages, resolved_max_tokens, resolved_temperature):
                # Whatever arrives first, reasoning or answer — it is the point
                # at which the user stops looking at an empty panel, which is
                # what this metric is for.
                if first_piece_at is None:
                    first_piece_at = perf_counter()
                    GENERATION_TTFT_SECONDS.labels(provider, self.model_id).observe(first_piece_at - started)
                    tracing._safe(
                        generation.update,
                        completion_start_time=datetime.now(timezone.utc),
                    )

                if piece["kind"] == "thinking":
                    thinking_chars += len(piece["text"])
                else:
                    chars += len(piece["text"])
                    chunks += 1
                    answer_parts.append(piece["text"])

                yield piece
        except BaseException as exc:
            # BaseException: a client that stops reading closes this generator
            # with GeneratorExit, and the generation still has to be ended.
            if isinstance(exc, Exception):
                GENERATION_REQUESTS.labels(provider, self.model_id, "error").inc()
            tracing.end_generation(
                generation,
                output="".join(answer_parts),
                level="ERROR" if isinstance(exc, Exception) else "WARNING",
                status_message=f"{type(exc).__name__}: {exc}"[:500],
            )
            raise

        elapsed_ms = (perf_counter() - started) * 1000

        GENERATION_REQUESTS.labels(provider, self.model_id, "ok").inc()
        GENERATION_SECONDS.labels(provider, self.model_id).observe(elapsed_ms / 1000)
        tracing.end_generation(
            generation,
            output="".join(answer_parts),
            metadata={
                "provider": provider,
                "thinking_chars": thinking_chars,
                "stream_chunks": chunks,
            },
        )

        # chunk count is the tell for whether this actually streamed: a
        # fallback provider reports exactly 1.
        self.logger.info(
            "Streamed %d chars (+%d thinking) in %d chunk(s) over %.0f ms (provider=%s, model=%s)",
            chars,
            thinking_chars,
            chunks,
            elapsed_ms,
            type(self).__name__,
            self.model_id,
            extra={
                "provider": type(self).__name__,
                "model_id": self.model_id,
                "duration_ms": round(elapsed_ms, 1),
                "response_chars": chars,
                "thinking_chars": thinking_chars,
                "stream_chunks": chunks,
            },
        )

    async def _stream_text(self, messages: list[dict], max_tokens: int, temperature: float) -> AsyncIterator[dict]:
        """Vendor-specific streaming, defaulting to "no streaming at all".

        Concrete rather than abstract so a provider only implements this when
        its SDK supports it. The default generates the whole answer and yields
        it once, which is correct — just not incremental, and never with
        thinking.
        """
        yield {
            "kind": "content",
            "text": await self._generate_text(messages, max_tokens, temperature),
        }

    async def warm(self) -> None:
        """Load the model ahead of a question that is about to come. A no-op by default.

        Voice mode calls it when a session opens, so a local model loads while
        the user says their first sentence rather than after it.
        """
        return None

    async def aclose(self) -> None:
        """Release the client's connection pool.

        The default suits every SDK whose client exposes ``close()`` — which
        is most of them. Google and Cohere name it differently and override.
        """
        await self.client.close()

    # --- helpers shared by every provider ------------------------------------

    def _log_usage(self, input_tokens: int | None, output_tokens: int | None) -> None:
        """Record token usage when the vendor reports it.

        Every SDK names these differently and Ollama reports them only
        sometimes, so each provider digs them out and calls this to get one
        consistent line — the number worth watching when a bill looks wrong.
        """
        if input_tokens is None and output_tokens is None:
            return

        # The log line below is DEBUG, so at the default LOG_LEVEL=INFO this
        # data never left the process. The counters are unconditional.
        provider = type(self).__name__
        cost = cost_details(
            backend_of(provider), self.model_id, input_tokens, output_tokens, get_settings().MODEL_PRICES
        )
        tracing.record_usage(input_tokens, output_tokens, cost)
        if cost is not None:
            GENERATION_COST.labels(provider, self.model_id).inc(cost["total"])
        if input_tokens is not None:
            GENERATION_TOKENS.labels(provider, self.model_id, "input").inc(input_tokens)
        if output_tokens is not None:
            GENERATION_TOKENS.labels(provider, self.model_id, "output").inc(output_tokens)

        self.logger.debug(
            "Token usage (provider=%s, model=%s, input=%s, output=%s)",
            type(self).__name__,
            self.model_id,
            input_tokens,
            output_tokens,
            extra={
                "provider": type(self).__name__,
                "model_id": self.model_id,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
            },
        )

    @staticmethod
    def construct_message(role: ChatRole | str, content: str, images: list[tuple[bytes, str]] | None = None) -> dict:
        """Build one provider-neutral history entry.

        ``content`` stays a plain string even when there are pictures, so
        everything that joins, splits or measures messages keeps working.
        Pictures ride beside it as ``images: [{"mime", "data"}]`` with the
        data base64-encoded, and each provider translates that list into its
        own wire shape (``_ollama_messages``, ``_openai_messages``, ...).
        """
        message = {"role": ChatRole(role).value, "content": content}
        if images:
            message["images"] = [
                {"mime": mime, "data": base64.b64encode(data).decode("ascii")} for data, mime in images
            ]
        return message

    def _build_messages(
        self, prompt: str, chat_history: list[dict] | None, images: list[tuple[bytes, str]] | None = None
    ) -> list[dict]:
        """History plus the new user turn, in neutral form and strictly alternating."""
        messages = list(chat_history or [])

        messages.append(self.construct_message(ChatRole.USER, prompt, images))

        return self._alternate(messages)

    @staticmethod
    def _alternate(messages: list[dict]) -> list[dict]:
        """Force user/assistant/user/... after the system turns.

        Ollama accepts any shape, so this stayed broken for a long time. Most
        hosted templates do not: NVIDIA answers

            400 Conversation roles must alternate user/assistant/user/...

        and Anthropic has the same requirement. Two things in this application
        produce a shape those reject, and neither is a caller bug:

        * **An unanswered question.** A stream that fails or is abandoned has
          already stored its user message and never stores an assistant reply,
          so the history ends on a user turn and the next question makes two
          in a row. One failed answer would otherwise poison a conversation
          permanently — every later message in that chat 400s the same way.
        * **A window that opens on a reply.** History is the last
          CHAT_HISTORY_LIMIT messages, and that slice can begin mid-exchange,
          leading with an assistant turn that answers a question the model
          cannot see.

        Consecutive turns of one role are joined rather than dropped: an
        unanswered question is context for the one that follows it, and losing
        it silently would be worse than a slightly long user turn.
        """
        system = [m for m in messages if m["role"] == ChatRole.SYSTEM.value]
        turns = [m for m in messages if m["role"] != ChatRole.SYSTEM.value]

        # A conversation opens on a user turn; an assistant turn before one is
        # a reply to something outside the window.
        while turns and turns[0]["role"] == ChatRole.ASSISTANT.value:
            turns.pop(0)

        merged: list[dict] = []

        for turn in turns:
            if merged and merged[-1]["role"] == turn["role"]:
                joined = {
                    **merged[-1],
                    "content": f"{merged[-1]['content']}\n\n{turn['content']}",
                }
                pictures = list(merged[-1].get("images") or []) + list(turn.get("images") or [])
                if pictures:
                    joined["images"] = pictures
                merged[-1] = joined
            else:
                merged.append(dict(turn))

        return system + merged

    # --- pictures, per wire format -------------------------------------------

    @staticmethod
    def _for_trace(messages: list[dict]) -> list[dict]:
        """*messages* with each picture replaced by a short marker.

        A trace that carried the base64 of every figure would be megabytes
        per generation and put the user's documents in Langfuse twice.
        """
        if not any(m.get("images") for m in messages):
            return messages
        return [
            (
                {**m, "images": [f"<{p['mime']}, {len(p['data']) * 3 // 4} bytes>" for p in m["images"]]}
                if m.get("images")
                else m
            )
            for m in messages
        ]

    @staticmethod
    def _without_images(messages: list[dict]) -> list[dict]:
        """For a backend with no image input: the same turns, pictures dropped."""
        return [{k: v for k, v in m.items() if k != "images"} for m in messages]

    @staticmethod
    def _ollama_messages(messages: list[dict]) -> list[dict]:
        """Ollama takes a message-level ``images`` list of base64 strings."""
        return [({**m, "images": [p["data"] for p in m["images"]]} if m.get("images") else m) for m in messages]

    @staticmethod
    def _openai_messages(messages: list[dict]) -> list[dict]:
        """OpenAI-style content parts: the text, then one data-URL image per picture."""
        out = []
        for m in messages:
            if not m.get("images"):
                out.append(m)
                continue
            parts: list[dict] = [{"type": "text", "text": m["content"]}]
            parts += [
                {"type": "image_url", "image_url": {"url": f"data:{p['mime']};base64,{p['data']}"}} for p in m["images"]
            ]
            out.append({"role": m["role"], "content": parts})
        return out

    @staticmethod
    def _anthropic_messages(messages: list[dict]) -> list[dict]:
        """Anthropic content blocks: pictures first, then the text that refers to them."""
        out = []
        for m in messages:
            if not m.get("images"):
                out.append(m)
                continue
            blocks: list[dict] = [
                {"type": "image", "source": {"type": "base64", "media_type": p["mime"], "data": p["data"]}}
                for p in m["images"]
            ]
            blocks.append({"type": "text", "text": m["content"]})
            out.append({"role": m["role"], "content": blocks})
        return out

    @staticmethod
    def _split_system(messages: list[dict]) -> tuple[str | None, list[dict]]:
        """Lift system turns out of the message list.

        Anthropic and Google both take the system prompt as a separate
        top-level argument and reject it as a message, so those two providers
        have to pull it out. Multiple system turns are joined with newlines
        rather than silently dropping all but one.
        """
        system_parts = [m["content"] for m in messages if m["role"] == ChatRole.SYSTEM]

        rest = [m for m in messages if m["role"] != ChatRole.SYSTEM]

        return ("\n\n".join(system_parts) if system_parts else None), rest
