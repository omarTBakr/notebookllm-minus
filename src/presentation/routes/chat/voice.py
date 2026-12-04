"""Voice mode: talk to a notebook and hear the answer.

``WS /chat/chats/{chat_id}/voice?lang=auto|ar|en`` carries one conversation.
The browser never talks to the speech service itself: this route relays its
microphone to the service's live transcript and runs each utterance through
the same answer path a typed question takes (retrieval, web search,
guardrails, citations, stored turns), with the answer spoken as it is
written. VoiceSession (application/services/voice) decides what happens
when; this module is the plumbing.

Browser to server:
  binary frames                      16 kHz mono 16-bit PCM from the microphone
  {"type": "config", ...}            any of lang ("auto"/"ar"/"en"), voices
                                     ({"ar": id, "en": id}), speed, muted,
                                     model ("" = the notebook's own model, or a
                                     qualified id such as "local/gemma4:e4b")
  {"type": "ask", "text": "..."}     a typed question, answered aloud
  {"type": "interrupt"}              stop the answer (the Stop button)
  {"type": "end"}                    stop listening; the turn in progress
                                     finishes, then the socket closes

Server to browser:
  {"type": "ready", "device"}        listening; device is Whisper's (cpu/cuda)
  speech_start, partial, discarded   the live transcript
  {"type": "user", "text", "lang"}   an utterance, now stored as the question
  meta, delta, thinking, guardrail,
  error, done                        the answer, as the chat's SSE frames
  {"type": "audio", "sample_rate", "text"} then binary frames
                                     one spoken sentence, as 16-bit PCM
  speech_error                       the answer could not be spoken
  interrupted, turn_end              the turn was cut short / is over
"""

import asyncio
import json
from contextlib import suppress
from time import monotonic
from urllib.parse import urlsplit

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

from application.services.voice import VoiceSession, script_lang
from presentation import dependencies as deps
from shared.exceptions import NotebookLLMError, SpeechUnavailableError
from shared.utils import get_settings, request_id_ctx, tracing

from ._helpers import logger
from .messages import _selected_assets

voice_router = APIRouter()

# Close codes the browser can act on (4000-4999 are the application's own).
CLOSE_VOICE_OFF = 4503
CLOSE_FOREIGN_ORIGIN = 4403
# How often a session asks a speech service that is still loading whether it is ready.
WARMUP_POLL_S = 1.0


@voice_router.get("/voices")
async def list_voices(http_request: Request):
    """The voices a user can pick for each language, and the defaults."""
    speech = deps.speech(http_request)
    if speech is None:
        raise SpeechUnavailableError("Voice mode is switched off (SPEECH_PROVIDER)")
    try:
        catalog = await speech.voices()
    except Exception as exc:  # noqa: BLE001 - any failure means the same to the picker
        raise SpeechUnavailableError(f"The speech service did not answer: {exc}") from exc
    return JSONResponse(
        status_code=200,
        content={
            "defaults": catalog.defaults,
            "voices": [
                {
                    "id": voice.id,
                    "lang": voice.lang,
                    "label": voice.label,
                    "description": voice.description,
                    "slow_on_cpu": voice.slow_on_cpu,
                }
                for voice in catalog.voices
            ],
        },
    )


def _same_origin(websocket: WebSocket) -> bool:
    """Whether the page that opened the socket is this site.

    The CSRF middleware sees only HTTP requests, and a browser sends the
    session cookie with a WebSocket handshake from any page on the same site,
    so the check is made here. A client with no Origin is not a browser.
    """
    origin = websocket.headers.get("origin")
    if not origin:
        return True
    host = (websocket.headers.get("x-forwarded-host") or websocket.headers.get("host") or "").split(":")[0]
    return (urlsplit(origin).hostname or "").lower() == host.lower()


class VoiceModel:
    """Which model answers this session's turns: VOICE_CHAT_MODEL until the browser picks.

    The browser's voice settings send ``model`` in a config frame: "" for the
    notebook's own model, or a provider-qualified id.
    """

    def __init__(self, default: str | None) -> None:
        self.model = default or None

    def choose(self, model) -> bool:
        """Take the browser's choice; False when it is not a usable id."""
        if not isinstance(model, str) or len(model) > 200:
            return False
        model = model.strip()
        if model and "/" not in model:
            return False
        self.model = model or None
        return True


def _answer_turns(websocket: WebSocket, chat_id: str, choice: VoiceModel):
    """``answer(question, lang)``: one stored, traced turn of the notebook's answer path."""
    settings = get_settings()
    service = deps.messages(websocket)

    async def answer(question: str, lang: str):
        chat = await service.get_chat(chat_id)
        # Read before the question is stored, as in messages.send_message.
        history = await service.recent_history(chat_id, settings.CHAT_HISTORY_LIMIT)
        await service.add_user_message(chat_id, question)
        await service.name_chat_from_question(chat, history, question)

        controller = deps.chat_service(
            websocket,
            chat,
            # The browser's pick, else VOICE_CHAT_MODEL; None is the notebook's own.
            model=choice.model,
            thinking=False,
            # Read per turn: a flip in chat settings applies from the next question.
            guardrails_on=await deps.guardrails_enabled(websocket),
            web_search_provider=await deps.web_search_provider(websocket),
        )
        source_names = await service.source_names(chat_id)
        answer_text: list[str] = []
        citations: list[dict] = []

        with tracing.trace_attributes(
            user_id=str(chat.user_id) if chat.user_id else None,
            session_id=str(chat_id),
            trace_name="chat.voice_answer",
            tags=["chat", "voice", lang],
            metadata={"request_id": request_id_ctx.get()},
        ):
            with tracing.observation("chat.answer", as_type="agent", input={"question": question}) as root:
                try:
                    async for event in controller.answer_stream(
                        chat_id=chat_id,
                        question=question,
                        lang=lang,
                        history=history,
                        top_k=settings.RETRIEVAL_TOP_K,
                        temperature=chat.temperature,
                        max_tokens=chat.max_tokens,
                        asset_ids=_selected_assets(chat, source_names),
                        source_names=source_names,
                        page_lookup=service.page_lookup(),
                        user_id=chat.user_id,
                        link_lookup=(
                            service.link_lookup() if settings.MULTIMODAL_ENABLED and settings.LINKS_ENABLED else None
                        ),
                        web_search=bool(getattr(chat, "web_search", False)),
                        spoken=True,
                    ):
                        if event["type"] == "meta":
                            citations = event["citations"]
                        elif event["type"] == "delta":
                            answer_text.append(event["text"])
                        elif event["type"] == "guardrail":
                            answer_text.append(("\n\n" if answer_text else "") + event["message"])
                        if event["type"] != "done":
                            yield event
                except NotebookLLMError as exc:
                    logger.warning("Voice answer failed for chat %r: %s", chat_id, exc)
                    yield {"type": "error", "detail": str(exc)}
                finally:
                    # Kept even when the speaker talked over it: they heard
                    # it, so it belongs in the transcript. Shielded for the
                    # reason given in messages.send_message.
                    text = "".join(answer_text)
                    root.update(output=text)
                    if text:
                        await asyncio.shield(service.add_assistant_message(chat_id, text, citations))

    return answer


@voice_router.websocket("/chats/{chat_id}/voice")
async def voice(websocket: WebSocket, chat_id: str, lang: str = "auto"):
    if not _same_origin(websocket):
        await websocket.close(code=CLOSE_FOREIGN_ORIGIN, reason="Cross-site connection refused")
        return

    await websocket.accept()
    speech = deps.speech(websocket)
    if speech is None:
        await websocket.close(code=CLOSE_VOICE_OFF, reason="Voice mode is switched off")
        return

    settings = get_settings()
    chat = await deps.messages(websocket).get_chat(chat_id)
    lock = asyncio.Lock()

    async def send(frame: dict | bytes) -> None:
        async with lock:
            if isinstance(frame, bytes):
                await websocket.send_bytes(frame)
            else:
                await websocket.send_text(json.dumps(frame, ensure_ascii=False))

    choice = VoiceModel(settings.VOICE_CHAT_MODEL)
    session = VoiceSession(
        speech,
        send,
        _answer_turns(websocket, chat_id, choice),
        lang=lang,
        default_lang=chat.lang or settings.DEFAULT_LANG,
    )

    started = monotonic()
    # The models load while the user says their first sentence.
    warming = asyncio.create_task(deps.warm_voice_models(websocket, chat, choice.model))
    try:
        health = await _wait_until_ready(speech, send, settings.SPEECH_WARMUP_WAIT_S)
        waited = monotonic() - started
        async with speech.transcribe(session.lang) as transcript:
            await send({"type": "ready", "device": (health.get("stt") or {}).get("device")})
            logger.info(
                "Voice session ready in %d ms (speech warm-up %d ms)",
                (monotonic() - started) * 1000,
                waited * 1000,
            )
            listening = asyncio.create_task(session.listen(transcript))
            try:
                await _relay_browser(websocket, session, transcript, listening, choice, chat)
            finally:
                listening.cancel()
                with suppress(asyncio.CancelledError):
                    await listening
    except WebSocketDisconnect:
        pass
    except SpeechUnavailableError as exc:
        logger.warning("Voice: %s", exc)
        with suppress(Exception):
            await websocket.close(code=CLOSE_VOICE_OFF, reason="The speech service is not ready")
        return
    finally:
        warming.cancel()
        await session.close()

    with suppress(Exception):
        await websocket.close()


async def _wait_until_ready(speech, send, limit_s: float) -> dict:
    """The speech service's health once it is ready, telling the browser while it loads.

    A service that has just started accepts /stt and then closes it (1013)
    until Whisper and the voices are loaded, which used to show "Listening"
    over a dead transcript. Raises SpeechUnavailableError when it is down, or
    still loading after *limit_s*.
    """
    deadline = monotonic() + limit_s
    told = False
    while True:
        try:
            health = await speech.health()
        except Exception as exc:  # noqa: BLE001 - unreachable is "unavailable"
            raise SpeechUnavailableError(f"The speech service is unreachable: {exc}") from exc
        status = health.get("status")
        if status == "ready":
            return health
        if status != "loading" or monotonic() >= deadline:
            raise SpeechUnavailableError(f"The speech service is not ready ({status})")
        if not told:
            await send({"type": "warming"})
            told = True
        await asyncio.sleep(WARMUP_POLL_S)


async def _relay_browser(
    websocket: WebSocket,
    session: VoiceSession,
    transcript,
    listening: asyncio.Task,
    choice: VoiceModel | None = None,
    chat=None,
) -> None:
    """Microphone audio to the transcript, commands to the session, until ``end`` or a disconnect."""
    while True:
        message = await websocket.receive()
        if message["type"] == "websocket.disconnect":
            return
        if message.get("bytes") is not None:
            await transcript.send_audio(message["bytes"])
            continue
        try:
            command = json.loads(message.get("text") or "{}")
        except json.JSONDecodeError:
            continue
        kind = command.get("type")
        if kind == "config":
            before = session.lang
            session.configure(command)
            if choice is not None and "model" in command:
                before_model = choice.model
                if not choice.choose(command["model"]):
                    await session.send({"type": "error", "detail": "That model cannot answer voice turns."})
                elif choice.model != before_model:
                    # Load the newly chosen model before the next question.
                    asyncio.create_task(deps.warm_voice_models(websocket, chat, choice.model))
            if session.lang != before:
                await transcript.set_lang(session.lang)
        elif kind == "ask" and (text := (command.get("text") or "").strip()):
            lang = session.lang or script_lang(text)
            await session.send({"type": "user", "text": text, "lang": lang})
            await session.ask(text, lang)
        elif kind == "interrupt":
            await session.interrupt()
        elif kind == "end":
            # What is still being said is transcribed, answered and spoken,
            # then the socket closes.
            await transcript.end()
            await listening
            await session.wait()
            return
