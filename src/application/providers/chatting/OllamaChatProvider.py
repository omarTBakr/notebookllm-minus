from collections.abc import AsyncIterator

from ollama import AsyncClient  # ty: ignore[unresolved-import]

from shared.exceptions import LLMProviderError

from .LLMChattingInterface import LLMChattingInterface


class OllamaChatProvider(LLMChattingInterface):
    """Text generation against a local Ollama server.

    The odd one out in two ways: there is no API key — reaching the host is
    the only authentication — and the whole thing runs on the user's own
    machine, so a connection error usually means "ollama serve is not running"
    rather than an outage.
    """

    # Ollama constrains decoding to a JSON Schema passed as `format`, for every
    # model it can load, so unlike the hosted vendors this is a guarantee and not a hint.
    ENFORCES_SCHEMA = True

    def __init__(
        self,
        model_id: str,
        base_url: str,
        thinking: bool | str = False,
        num_ctx: int | None = None,
        **kwargs,
    ) -> None:

        super().__init__(model_id=model_id, **kwargs)

        self.base_url = base_url

        # True, or one of "low"/"medium"/"high" for models that take a level.
        # Only a request: _open_stream falls back when the model refuses.
        self.thinking = thinking

        # Context window, in tokens. None means "whatever Ollama decides",
        # which is the right default for chat — a conversation is short and the
        # model's own default is tuned for it.
        #
        # It has to be settable because Ollama's default is both small
        # (commonly 4096) and *silent*: a prompt longer than the window is
        # truncated from the front with no error, no warning and a perfectly
        # well-formed reply to whatever survived. The ingestion correction pass
        # sends a whole page and expects it back, so for that caller the
        # difference between a window that fits and one that does not is a page
        # that comes back with its beginning missing and nothing anywhere
        # saying so.
        self.num_ctx = num_ctx

        self.client = AsyncClient(host=base_url)

    async def warm(self) -> None:
        """Ask Ollama to load the model now, with the same num_ctx the answers use.

        An empty prompt loads the model and generates nothing. The window must
        match: a different num_ctx would load it once here and again for the
        first answer.
        """
        options = {"num_ctx": self.num_ctx} if self.num_ctx is not None else {}
        await self.client.generate(model=self.model_id, prompt="", options=options)

    def _options(self, max_tokens: int, temperature: float) -> dict:
        """The `options` payload for one call.

        One builder for both the buffered and the streaming path, so a knob
        added for one cannot quietly go missing from the other.
        """
        options = {"num_predict": max_tokens, "temperature": temperature}

        if self.num_ctx is not None:
            options["num_ctx"] = self.num_ctx

        return options

    async def _generate_text(
        self, messages: list[dict], max_tokens: int, temperature: float, json_schema: dict | None = None
    ) -> str:

        # Ollama takes the system turn inline, so the neutral format arrives
        # ready to send.
        request = {
            "model": self.model_id,
            "messages": self._ollama_messages(messages),
            # Generation knobs live under `options`, and the token cap is
            # called num_predict rather than max_tokens.
            "options": self._options(max_tokens, temperature),
            # None leaves free-form text; a schema constrains every token.
            "format": json_schema,
        }
        try:
            response = await self._chat_with_think(request, self._think())

        except Exception as exc:
            raise LLMProviderError(
                f"Ollama generation failed at {self.base_url}: {exc} "
                "(is `ollama serve` running, and has the model been pulled?)"
            ) from exc

        self._log_usage(getattr(response, "prompt_eval_count", None), getattr(response, "eval_count", None))

        text = response.message.content

        if not text:
            raise LLMProviderError(
                f"Ollama returned no text (model={self.model_id!r}, " f"done_reason={response.done_reason!r})"
            )

        return text

    def _think(self):
        """The `think` value to send: the configured one, or None once the model refused it."""
        return self.thinking if getattr(self, "_thinking_supported", True) else None

    async def _chat_with_think(self, request: dict, think):
        """One chat call with `think`, retried once without it if the model rejects it.

        False is sent too, not left out: a reasoning model such as gemma4:e4b
        thinks by default, so leaving the flag out cost every guard verdict
        ~700 hidden tokens (12.6 s instead of 1.4 s, measured 2026-12-04).

        Whether a model reasons is a property of the model, not of the config,
        and Ollama errors rather than ignoring the flag. Retrying once without
        it means switching to a non-reasoning model needs no .env change.
        """
        if think is None:
            return await self.client.chat(**request)

        try:
            return await self.client.chat(think=think, **request)

        except Exception as exc:
            # Only a refusal of the flag itself ("does not support thinking");
            # a dead host or a bad request is not a reason to stop thinking.
            if "think" not in str(exc).lower():
                raise
            self.logger.info(
                "Model %r rejected think=%r (%s); calling it without",
                self.model_id,
                think,
                str(exc)[:120],
            )
            self._thinking_supported = False
            return await self.client.chat(**request)

    async def _open_stream(self, messages: list[dict], options: dict, think):
        """Start the stream (see _chat_with_think for how `think` is sent)."""
        request = {
            "model": self.model_id,
            "messages": self._ollama_messages(messages),
            "stream": True,
            "options": options,
        }
        return await self._chat_with_think(request, think)

    async def _stream_text(self, messages: list[dict], max_tokens: int, temperature: float) -> AsyncIterator[dict]:

        options = self._options(max_tokens, temperature)

        try:
            stream = await self._open_stream(messages, options, self._think())

            async for part in stream:
                # Reasoning models fill `thinking` before they fill `content`.
                # Both are forwarded so the UI can show the scratchpad while
                # the answer is still being worked out.
                reasoning = getattr(part.message, "thinking", None)
                if reasoning:
                    yield {"kind": "thinking", "text": reasoning}

                # The final part carries the timing totals and an empty
                # content; skipping empties keeps them out of the answer.
                if part.message.content:
                    yield {"kind": "content", "text": part.message.content}

                # ...and the token counts, which were dropped here before, so
                # every streamed answer reached Langfuse with no usage or cost.
                if getattr(part, "done", False):
                    self._log_usage(getattr(part, "prompt_eval_count", None), getattr(part, "eval_count", None))

        except Exception as exc:
            # Raised mid-iteration once the caller has already begun consuming.
            # Still LLMProviderError, so the route's error frame reports the
            # same type it would for a non-streaming failure.
            raise LLMProviderError(
                f"Ollama streaming failed at {self.base_url}: {exc} "
                "(is `ollama serve` running, and has the model been pulled?)"
            ) from exc
