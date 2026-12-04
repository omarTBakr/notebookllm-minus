"""Speech to text: Whisper, and a streaming session that cuts the microphone into utterances.

The browser sends 16 kHz mono 16-bit PCM. Silero VAD finds where speech starts
and ends. While someone talks, the open utterance is re-transcribed every
SPEECH_PARTIAL_INTERVAL_S for the live transcript ("partial"). When they stop,
the whole utterance is transcribed once more ("final"). Only Arabic and English
are answered: if Whisper hears a third language, the likelier of the two is used.

With the Arabic-dialectal Whisper in the models folder, Arabic speech is
transcribed by it: the base model detects the language (the fine-tune hears
some English as Arabic), then Arabic goes to the fine-tune and English stays
on the base model. Measured here on 39 dialect clips: 44% -> 27% word errors;
MSA read speech 9% -> 12%.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np

from .device import DevicePolicy

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
LANGS = ("ar", "en")

# Whisper's well-known inventions on silence or noise, said by nobody.
_HALLUCINATIONS = {
    "thank you.", "thanks for watching!", "thank you for watching.", "you",
    "اشتركوا في القناة", "ترجمة نانسي قنقر", "شكرا لكم على المشاهدة", "شكرا للمشاهدة",
}  # fmt: skip


@dataclass(frozen=True)
class Transcript:
    text: str
    lang: str
    prob: float
    decode_s: float = 0.0
    device: str = "cpu"


class Transcriber(Protocol):
    device: str

    def transcribe(self, audio: np.ndarray, lang: str | None) -> Transcript: ...


class WhisperTranscriber:
    """faster-whisper on whichever device the policy picks, moved between them without dropping a call."""

    def __init__(self, model_dir: Path, policy: DevicePolicy, cpu_threads: int, arabic_dir: Path | None = None) -> None:
        self.model_dir = model_dir
        self.arabic_dir = arabic_dir
        self.policy = policy
        self.cpu_threads = cpu_threads
        self.device: str = "cpu"
        # (base, arabic or None): swapped together when the device changes.
        self._model = None
        self._swap = threading.Lock()
        self._cuda_failed_at = 0.0

    @property
    def models(self) -> list[str]:
        """Which Whisper models answer: the base one, and the Arabic one when it is loaded."""
        return ["base"] + (["arabic-dialectal"] if self.arabic_dir is not None else [])

    def _load_one(self, path: Path, device: str, lang: str):
        from faster_whisper import WhisperModel

        compute = "int8_float16" if device == "cuda" else "int8"
        model = WhisperModel(
            str(path), device=device, compute_type=compute, cpu_threads=self.cpu_threads, num_workers=2
        )
        # The first call on CUDA pays for loading cuDNN and picking kernels (tens
        # of seconds); pay it here rather than on someone's first sentence.
        list(model.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32), language=lang, beam_size=1)[0])
        return model

    def _load(self, device: str):
        started = time.perf_counter()
        base = self._load_one(self.model_dir, device, "en")
        arabic = self._load_one(self.arabic_dir, device, "ar") if self.arabic_dir is not None else None
        logger.info("whisper ready on %s in %.1fs (%s)", device, time.perf_counter() - started, ", ".join(self.models))
        return base, arabic

    def refresh(self) -> None:
        """Move to the device the policy wants now. Blocking: call it from a thread."""
        current = self.device if self._model is not None else None
        target = self.policy.choose(current)
        if target == "cuda" and time.monotonic() - self._cuda_failed_at < 600:
            target = "cpu"
        if self._model is not None and target == self.device:
            return
        try:
            model = self._load(target)
        except Exception:  # noqa: BLE001 - CUDA libraries missing or out of memory
            if target != "cuda":
                raise
            logger.exception("whisper could not load on cuda; staying on cpu")
            self._cuda_failed_at = time.monotonic()
            if self._model is not None:
                return
            target, model = "cpu", self._load("cpu")
        with self._swap:
            self._model, self.device = model, target

    def _run(self, models, audio: np.ndarray, lang: str | None, device: str) -> Transcript:
        started = time.perf_counter()
        options = dict(beam_size=1, vad_filter=False, condition_on_previous_text=False, without_timestamps=True)
        model, arabic = models
        if arabic is not None:
            return self._run_routed(model, arabic, audio, lang, device, options, started)
        segments, info = model.transcribe(audio, language=lang, **options)
        segments = list(segments)
        detected = info.language
        if lang is None and detected not in LANGS:
            probs = dict(info.all_language_probs or [])
            detected = max(LANGS, key=lambda code: probs.get(code, 0.0))
            segments, info = model.transcribe(audio, language=detected, **options)
            segments = list(segments)
        spoken = [s for s in segments if not (s.no_speech_prob > 0.6 and s.avg_logprob < -1.0)]
        text = " ".join(s.text.strip() for s in spoken).strip()
        if text.lower() in _HALLUCINATIONS:
            text = ""
        return Transcript(text, detected, round(info.language_probability, 3), time.perf_counter() - started, device)

    def _run_routed(self, base, arabic, audio, lang, device, options, started) -> Transcript:
        """The base model says which language; Arabic is transcribed by the Arabic model."""
        prob = 1.0
        if lang is None:
            detected, prob, all_probs = base.detect_language(audio)
            if detected not in LANGS:
                probs = dict(all_probs or [])
                detected = max(LANGS, key=lambda code: probs.get(code, 0.0))
        else:
            detected = lang
        model = arabic if detected == "ar" else base
        segments, _ = model.transcribe(audio, language=detected, **options)
        spoken = [s for s in segments if not (s.no_speech_prob > 0.6 and s.avg_logprob < -1.0)]
        text = " ".join(s.text.strip() for s in spoken).strip()
        if text.lower() in _HALLUCINATIONS:
            text = ""
        return Transcript(text, detected, round(float(prob), 3), time.perf_counter() - started, device)

    def transcribe(self, audio: np.ndarray, lang: str | None) -> Transcript:
        with self._swap:
            model, device = self._model, self.device
        if model is None:
            raise RuntimeError("whisper is not loaded yet")
        try:
            return self._run(model, audio, lang, device)
        except RuntimeError as error:
            if device != "cuda":
                raise
            logger.warning("whisper failed on cuda (%s); moving to cpu", error)
            self._cuda_failed_at = time.monotonic()
            cpu = self._load("cpu")
            with self._swap:
                self._model, self.device = cpu, "cpu"
            return self._run(cpu, audio, lang, "cpu")


class Vad(Protocol):
    """Segments are (start, samples): *start* counts samples from the beginning of the stream."""

    def accept(self, samples: np.ndarray) -> None: ...
    def speech_detected(self) -> bool: ...
    def pop_segments(self) -> list[tuple[int, np.ndarray]]: ...
    def current(self) -> tuple[int, np.ndarray]: ...
    def flush(self) -> None: ...


class SileroVad:
    """sherpa-onnx's streaming Silero VAD, behind the small interface the session needs."""

    def __init__(self, model: Path, end_silence_s: float, max_utterance_s: float) -> None:
        import sherpa_onnx

        config = sherpa_onnx.VadModelConfig()
        config.silero_vad.model = str(model)
        config.silero_vad.threshold = 0.5
        config.silero_vad.min_silence_duration = end_silence_s
        config.silero_vad.min_speech_duration = 0.25
        config.silero_vad.max_speech_duration = max_utterance_s
        config.sample_rate = SAMPLE_RATE
        config.num_threads = 1
        self._vad = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=max_utterance_s + 5)

    def accept(self, samples: np.ndarray) -> None:
        self._vad.accept_waveform(samples)

    def speech_detected(self) -> bool:
        return self._vad.is_speech_detected()

    def pop_segments(self) -> list[tuple[int, np.ndarray]]:
        segments = []
        while not self._vad.empty():
            front = self._vad.front
            segments.append((front.start, np.asarray(front.samples, dtype=np.float32)))
            self._vad.pop()
        return segments

    def current(self) -> tuple[int, np.ndarray]:
        segment = self._vad.current_segment
        return segment.start, np.asarray(segment.samples, dtype=np.float32)

    def flush(self) -> None:
        self._vad.flush()


Emit = Callable[[dict], Awaitable[None]]


class StreamSession:
    """One microphone stream: PCM in, speech_start / partial / final events out.

    Finals are transcribed in order by one worker, so feeding audio never waits
    on Whisper and the next "speech_start" (the cue for barge-in) is never late.
    A partial is only started when nothing else is being transcribed, and only
    on the GPU unless cpu_partials is set (on the CPU each one costs seconds).

    Silero marks the start of speech a little late for soft first syllables, so
    each utterance is sent to Whisper with PREROLL_S of the audio before it.
    """

    PREROLL_S = 0.3

    def __init__(
        self,
        transcriber: Transcriber,
        vad: Vad,
        emit: Emit,
        lang: str | None = None,
        partial_interval_s: float = 0.8,
        cpu_partials: bool = False,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.transcriber = transcriber
        self.vad = vad
        self.emit = emit
        self.lang = lang if lang in LANGS else None
        self.partial_interval_s = partial_interval_s
        self.cpu_partials = cpu_partials
        self._clock = clock
        self._speaking = False
        self._last_partial = 0.0
        self._busy = False
        self._finals: asyncio.Queue[np.ndarray | None] = asyncio.Queue()
        self._partial_task: asyncio.Task | None = None
        self._worker = asyncio.create_task(self._work())
        self._preroll = int(self.PREROLL_S * SAMPLE_RATE)
        self._recent = np.zeros(0, dtype=np.float32)  # the last two seconds of the stream
        self._recent_start = 0  # stream position of _recent[0]
        # The audio before the open utterance, kept when speech starts: by the
        # time a long utterance ends, it has left _recent.
        self._lead: tuple[int, np.ndarray] | None = None

    def _remember(self, samples: np.ndarray) -> None:
        self._recent = np.concatenate([self._recent, samples])
        keep = SAMPLE_RATE * 2
        if len(self._recent) > keep:
            self._recent_start += len(self._recent) - keep
            self._recent = self._recent[-keep:]

    def _before(self, start: int) -> np.ndarray:
        if self._lead is not None and self._lead[0] == start:
            return self._lead[1]
        begin = max(start - self._preroll, self._recent_start)
        end = min(start, self._recent_start + len(self._recent))
        return self._recent[begin - self._recent_start : end - self._recent_start] if begin < end else self._recent[:0]

    def _with_preroll(self, start: int, samples: np.ndarray) -> np.ndarray:
        before = self._before(start)
        return np.concatenate([before, samples]) if len(before) else samples

    async def feed(self, pcm: bytes) -> None:
        if len(pcm) % 2:
            pcm = pcm[:-1]
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
        self._remember(samples)
        self.vad.accept(samples)
        speaking = self.vad.speech_detected()
        if speaking and not self._speaking:
            self._last_partial = self._clock()
            start, _ = self.vad.current()
            self._lead = (start, self._before(start).copy())
            await self.emit({"type": "speech_start"})
        self._speaking = speaking
        for start, segment in self.vad.pop_segments():
            await self._finals.put(self._with_preroll(start, segment))
        partials = self.cpu_partials or self.transcriber.device == "cuda"
        due = self._clock() - self._last_partial >= self.partial_interval_s
        if speaking and partials and not self._busy and due:
            self._last_partial = self._clock()
            start, audio = self.vad.current()
            if len(audio) >= SAMPLE_RATE // 2:
                audio = self._with_preroll(start, audio)
                self._busy = True
                self._partial_task = asyncio.create_task(self._partial(audio))

    async def finish(self) -> None:
        """The client stopped sending: transcribe whatever is still open, then end."""
        self.vad.flush()
        for start, segment in self.vad.pop_segments():
            await self._finals.put(self._with_preroll(start, segment))
        await self._finals.put(None)
        await self._worker

    async def close(self) -> None:
        self._worker.cancel()
        if self._partial_task is not None:
            self._partial_task.cancel()

    async def _partial(self, audio: np.ndarray) -> None:
        try:
            result = await asyncio.to_thread(self.transcriber.transcribe, audio, self.lang)
            if result.text and self._speaking:
                await self.emit({"type": "partial", "text": result.text, "lang": result.lang})
        except Exception:  # noqa: BLE001 - a lost partial is not worth ending the stream
            logger.exception("partial transcript failed")
        finally:
            self._busy = False

    async def _work(self) -> None:
        while True:
            segment = await self._finals.get()
            if segment is None:
                return
            if self._partial_task is not None and not self._partial_task.done():
                await asyncio.wait([self._partial_task])
            self._busy = True
            try:
                result = await asyncio.to_thread(self.transcriber.transcribe, segment, self.lang)
            except Exception:  # noqa: BLE001
                logger.exception("final transcript failed")
                await self.emit({"type": "error", "message": "Could not transcribe that."})
                continue
            finally:
                self._busy = False
            if not result.text:
                await self.emit({"type": "discarded"})
                continue
            await self.emit(
                {
                    "type": "final",
                    "text": result.text,
                    "lang": result.lang,
                    "prob": result.prob,
                    "duration_s": round(len(segment) / SAMPLE_RATE, 2),
                    "decode_s": round(result.decode_s, 2),
                    "device": result.device,
                }
            )
