"""The speech service's API.

    WS   /stt?lang=auto|ar|en   16 kHz mono 16-bit PCM in (binary frames);
                                speech_start / partial / final events out (JSON).
                                Send {"type": "end"} to have the open utterance
                                transcribed and the socket closed.
    POST /tts                   {"text", "voice"?, "lang"?, "speed"?} -> mono
                                16-bit PCM, streamed a sentence at a time; the
                                rate is in X-Sample-Rate.
    GET  /voices                every voice, with the defaults marked.
    GET  /health                ready or loading, and which device Whisper is on.

Models load in the background after startup, so /health answers at once and
reports "loading" until both Whisper and the voices are ready.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .catalog import VOICES, WHISPER_REPO
from .config import Settings
from .device import DevicePolicy
from .models import arabic_whisper_dir, vad_model, whisper_dir
from .stt import LANGS, SileroVad, StreamSession, Transcriber, Vad, WhisperTranscriber
from .tts import UnknownVoiceError, Voices

logger = logging.getLogger("speech")


class TtsRequest(BaseModel):
    text: str = Field(min_length=1, max_length=5000)
    voice: str | None = None
    lang: str | None = None
    speed: float = Field(default=1.0, ge=0.5, le=2.0)


class State:
    def __init__(self) -> None:
        self.ready = False
        self.error: str | None = None
        self.transcriber: Transcriber | None = None
        self.voices: Voices | None = None
        self.vad_factory: Callable[[], Vad] | None = None


def create_app(
    settings: Settings | None = None,
    *,
    transcriber: Transcriber | None = None,
    voices: Voices | None = None,
    vad_factory: Callable[[], Vad] | None = None,
) -> FastAPI:
    """The app. Tests pass fakes; anything not passed is built from the real models."""
    settings = settings or Settings()
    state = State()

    def load() -> None:
        models = settings.models_dir
        if vad_factory is not None:
            state.vad_factory = vad_factory
        else:
            vad_path = vad_model(models)
            state.vad_factory = lambda: SileroVad(vad_path, settings.end_silence_s, settings.max_utterance_s)
        if voices is not None:
            state.voices = voices
        else:
            state.voices = Voices(models, settings.tts_threads, settings.default_ar_voice, settings.default_en_voice)
            state.voices.preload(settings.preload_voices)
        if transcriber is not None:
            state.transcriber = transcriber
        else:
            policy = DevicePolicy(settings.device, settings.gpu_min_free_mb)
            arabic = arabic_whisper_dir(models) if settings.arabic_whisper != "off" else None
            if arabic is None and settings.arabic_whisper != "off":
                logger.info("no Arabic-dialectal Whisper in %s; one model for both languages", models)
            whisper = WhisperTranscriber(whisper_dir(models), policy, settings.cpu_threads, arabic)
            whisper.refresh()
            state.transcriber = whisper

    async def startup() -> None:
        try:
            await asyncio.to_thread(load)
            state.ready = True
            logger.info("speech ready; whisper on %s", state.transcriber.device)
        except Exception as error:  # noqa: BLE001 - reported through /health
            logger.exception("speech failed to load")
            state.error = str(error)
            return
        refresh = getattr(state.transcriber, "refresh", None)
        while refresh is not None and settings.device == "auto":
            await asyncio.sleep(settings.gpu_check_s)
            try:
                await asyncio.to_thread(refresh)
            except Exception:  # noqa: BLE001
                logger.exception("device refresh failed")

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        task = asyncio.create_task(startup())
        yield
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    app = FastAPI(title="NotebookLLM-minus speech", lifespan=lifespan)
    app.state.speech = state

    @app.get("/health")
    async def health() -> dict:
        status = "ready" if state.ready else ("error" if state.error else "loading")
        body = {"status": status, "stt": {"model": WHISPER_REPO, "device": None}, "tts": {"loaded": []}}
        if state.error:
            body["error"] = state.error
        if state.transcriber is not None:
            body["stt"]["device"] = state.transcriber.device
            body["stt"]["models"] = getattr(state.transcriber, "models", ["base"])
        if state.voices is not None:
            body["tts"]["loaded"] = state.voices.loaded
        return body

    @app.get("/voices")
    async def voices_list() -> dict:
        defaults = (
            state.voices.defaults
            if state.voices
            else {"ar": settings.default_ar_voice, "en": settings.default_en_voice}
        )
        return {
            "defaults": defaults,
            "voices": [
                {
                    "id": voice.id,
                    "lang": voice.lang,
                    "label": voice.label,
                    "description": voice.description,
                    "slow_on_cpu": voice.slow_on_cpu,
                    "default": defaults.get(voice.lang) == voice.id,
                }
                for voice in VOICES.values()
            ],
        }

    @app.post("/tts")
    async def tts(request: TtsRequest) -> StreamingResponse:
        if not state.ready or state.voices is None:
            raise HTTPException(503, "Speech is still loading.")
        if request.lang is not None and request.lang not in LANGS:
            raise HTTPException(422, f"lang must be one of {list(LANGS)}")
        try:
            voice = state.voices.resolve(request.voice, request.lang)
        except UnknownVoiceError:
            raise HTTPException(404, f"No voice {request.voice!r}.") from None
        chunks = state.voices.speak(request.text, voice, request.speed)
        # The first sentence is made here, so the rate is known for the header
        # and a failure is still an HTTP error rather than a cut-off stream.
        first = await asyncio.to_thread(next, chunks, None)
        if first is None:
            raise HTTPException(422, "Nothing to say.")

        def stream():
            yield first.pcm
            for chunk in chunks:
                yield chunk.pcm

        headers = {"X-Sample-Rate": str(first.sample_rate), "X-Voice": voice.id}
        media = f"audio/L16;rate={first.sample_rate};channels=1"
        return StreamingResponse(stream(), media_type=media, headers=headers)

    @app.websocket("/stt")
    async def stt(socket: WebSocket) -> None:
        await socket.accept()
        if not state.ready:
            await socket.close(code=1013, reason="Speech is still loading.")
            return
        lang = socket.query_params.get("lang", "auto")

        async def emit(event: dict) -> None:
            await socket.send_text(json.dumps(event, ensure_ascii=False))

        session = StreamSession(
            state.transcriber,
            state.vad_factory(),
            emit,
            lang=lang,
            partial_interval_s=settings.partial_interval_s,
            cpu_partials=settings.cpu_partials,
        )
        try:
            while True:
                message = await socket.receive()
                if message["type"] == "websocket.disconnect":
                    break
                if message.get("bytes"):
                    await session.feed(message["bytes"])
                elif message.get("text"):
                    command = json.loads(message["text"])
                    if command.get("type") == "end":
                        await session.finish()
                        await socket.close()
                        return
                    if command.get("type") == "lang":
                        session.lang = command.get("lang") if command.get("lang") in LANGS else None
        except WebSocketDisconnect:
            pass
        finally:
            await session.close()

    return app


def main() -> None:
    import os

    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("httpx", "httpx2", "huggingface_hub", "faster_whisper"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    host = os.environ.get("SPEECH_HOST", "0.0.0.0")
    port = int(os.environ.get("SPEECH_PORT", "8000"))
    uvicorn.run(create_app(), host=host, port=port, ws_max_size=1 << 20)


if __name__ == "__main__":
    main()
