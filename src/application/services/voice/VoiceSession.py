"""One voice conversation: the live transcript in, answers spoken back, barge-in.

The route (presentation/routes/chat/voice.py) owns the browser's WebSocket and
hands this class three things: the speech backend, a ``send`` for frames to
the browser, and ``answer``, which runs one turn of the notebook's ordinary
answer path and stores it. This class only decides what happens when:

* The transcript's events go to the browser as they come, so it can show
  what is being said while it is said.
* A ``final`` utterance becomes a turn: ``answer`` streams the reply, its text
  goes to the browser, and each finished sentence goes to the speech service
  while the next is being written. Audio reaches the browser as an ``audio``
  frame (sample rate and the sentence) followed by binary PCM frames.
* Someone starting to talk (``speech_start``) while a turn is answering or
  speaking interrupts it: the answer stops, what was said so far is kept,
  and the browser is told ``interrupted`` so it drops the audio it holds.
* Only text the answer path released is spoken, so with guardrails on a
  withheld passage is never heard; the refusal is spoken instead.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import aclosing, suppress

from application.providers.speech import SpeechInterface, TranscriptStream

from .sentences import SentenceBuffer, script_lang

logger = logging.getLogger(__name__)

LANGS = ("ar", "en")

Send = Callable[[dict | bytes], Awaitable[None]]
Answer = Callable[[str, str], AsyncIterator[dict]]

# What the browser sees of the answer: the chat's own SSE event shapes, so it
# renders a voice turn with the same code as a typed one.
_RELAYED = {"meta", "delta", "thinking", "step", "guardrail", "error"}


class VoiceSession:
    def __init__(
        self,
        speech: SpeechInterface,
        send: Send,
        answer: Answer,
        lang: str | None = None,
        voices: dict[str, str] | None = None,
        speed: float = 1.0,
        default_lang: str = "en",
    ) -> None:
        self.speech = speech
        self.send = send
        self.answer = answer
        self.lang = lang if lang in LANGS else None
        self.voices = {k: v for k, v in (voices or {}).items() if k in LANGS and v}
        self.speed = speed
        self.default_lang = default_lang if default_lang in LANGS else "en"
        self.muted = False
        self._turn: asyncio.Task | None = None

    # --- settings from the browser --------------------------------------------

    def configure(self, message: dict) -> None:
        """A ``config`` frame: any of lang, voices, speed, muted."""
        if "lang" in message:
            self.lang = message["lang"] if message["lang"] in LANGS else None
        if isinstance(message.get("voices"), dict):
            self.voices.update({k: v for k, v in message["voices"].items() if k in LANGS and isinstance(v, str) and v})
        if "speed" in message:
            with suppress(TypeError, ValueError):
                self.speed = min(2.0, max(0.5, float(message["speed"])))
        if "muted" in message:
            self.muted = bool(message["muted"])

    # --- turns -----------------------------------------------------------------

    @property
    def busy(self) -> bool:
        return self._turn is not None and not self._turn.done()

    async def interrupt(self) -> None:
        """Stop the turn in progress, if any. Its text so far is kept by ``answer``."""
        if not self.busy:
            return
        self._turn.cancel()
        with suppress(asyncio.CancelledError):
            await self._turn
        self._turn = None
        await self.send({"type": "interrupted"})

    async def ask(self, text: str, lang: str | None = None) -> None:
        """Start a turn for *text* (an utterance, or a question typed in voice mode)."""
        await self.interrupt()
        lang = lang if lang in LANGS else (self.lang or self.default_lang)
        self._turn = asyncio.create_task(self._run_turn(text, lang))

    async def wait(self) -> None:
        """Until the turn in progress, if any, has finished."""
        if self._turn is not None:
            with suppress(asyncio.CancelledError):
                await self._turn

    async def close(self) -> None:
        if self.busy:
            self._turn.cancel()
            with suppress(asyncio.CancelledError):
                await self._turn

    async def _run_turn(self, text: str, lang: str) -> None:
        sentences: asyncio.Queue[str | None] = asyncio.Queue()
        speaker = asyncio.create_task(self._speak(sentences, lang))
        buffer = SentenceBuffer()
        try:
            async with aclosing(self.answer(text, lang)) as events:
                async for event in events:
                    kind = event.get("type")
                    if kind == "delta":
                        for sentence in buffer.feed(event.get("text") or ""):
                            sentences.put_nowait(sentence)
                    elif kind == "guardrail":
                        # What the guard released before this was spoken; the
                        # rest is withheld, and the refusal is said instead.
                        rest = buffer.flush()
                        if rest:
                            sentences.put_nowait(rest)
                        sentences.put_nowait(event.get("message") or "")
                    if kind in _RELAYED:
                        await self.send(event)
            rest = buffer.flush()
            if rest:
                sentences.put_nowait(rest)
            sentences.put_nowait(None)
            await self.send({"type": "done"})
            await speaker
            await self.send({"type": "turn_end"})
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - one failed turn must not end the conversation
            logger.exception("voice turn failed")
            await self.send({"type": "error", "detail": "Internal server error"})
        finally:
            if not speaker.done():
                speaker.cancel()
                with suppress(asyncio.CancelledError):
                    await speaker

    async def _speak(self, sentences: asyncio.Queue[str | None], lang: str) -> None:
        """Speak each sentence in order, while the answer goes on being written."""
        failed = False
        while (sentence := await sentences.get()) is not None:
            if self.muted or failed or not sentence.strip():
                continue
            # The voice follows each sentence's script, not the turn's language:
            # an English sentence in an Arabic answer goes to the English voice
            # (tiny-voca, the Arabic default, cannot say Latin script at all).
            spoken = script_lang(sentence)
            try:
                async with self.speech.speak(
                    sentence, voice=self.voices.get(spoken), lang=spoken, speed=self.speed
                ) as audio:
                    await self.send({"type": "audio", "sample_rate": audio.sample_rate, "text": sentence})
                    odd = b""
                    async for chunk in audio.chunks:
                        # HTTP chunks need not end on a sample: keep any odd byte for the next.
                        chunk = odd + chunk
                        cut = len(chunk) - len(chunk) % 2
                        odd = chunk[cut:]
                        if cut:
                            await self.send(chunk[:cut])
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - the text still arrives; only the voice is lost
                logger.exception("speaking a sentence failed")
                failed = True
                await self.send({"type": "speech_error", "detail": "The answer could not be spoken."})

    # --- the transcript --------------------------------------------------------

    async def listen(self, transcript: TranscriptStream) -> None:
        """Relay the transcript's events, and turn each final utterance into a turn."""
        async for event in transcript.events():
            kind = event.get("type")
            if kind == "speech_start":
                await self.send(event)
                # Barge-in: talking over the answer stops it.
                await self.interrupt()
            elif kind == "partial":
                await self.send({"type": "partial", "text": event.get("text", ""), "lang": event.get("lang")})
            elif kind == "final":
                text = (event.get("text") or "").strip()
                if not text:
                    continue
                lang = event.get("lang")
                await self.send({"type": "user", "text": text, "lang": lang})
                await self.ask(text, lang)
            elif kind in ("discarded", "error"):
                await self.send(event)
