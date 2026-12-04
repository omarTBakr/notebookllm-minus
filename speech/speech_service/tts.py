"""Text to speech: every voice in the catalog, loaded once, spoken one sentence at a time.

Each Piper voice is its own small model; all Kokoro speakers share one, and so
do tiny-voca's eight Arabic voices (with the CATT diacritizer in front). A voice
not loaded at startup loads the first time it is asked for (under a second for
Piper). Engines run on the CPU: Piper takes about 0.1 s per sentence there.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .catalog import VOICES, Bundle, Voice
from .models import tinyvoca_dir, voice_dir
from .text import split_sentences

logger = logging.getLogger(__name__)


class UnknownVoiceError(KeyError):
    pass


@dataclass(frozen=True)
class Chunk:
    """One spoken sentence."""

    text: str
    pcm: bytes  # mono 16-bit little-endian
    sample_rate: int


def to_pcm16(samples) -> bytes:
    audio = np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0)
    return (audio * 32767.0).astype("<i2").tobytes()


@dataclass(frozen=True)
class _Audio:
    samples: np.ndarray
    sample_rate: int


class TinyVocaEngine:
    """tiny-voca-arabic on ONNX Runtime, called like a sherpa-onnx engine.

    Text goes through the vendored front end: numbers read as words, CATT
    diacritization, then rule-based phonemes. Latin-script words have no
    phonemes in it and are skipped; a sentence with nothing Arabic to say
    comes back empty. Each sentence is scaled to the same peak, as the model
    card asks (its voices differ in loudness).
    """

    def __init__(self, folder: Path, threads: int) -> None:
        import json

        import onnxruntime as ort

        from .tinyvoca import arabic_frontend

        arabic_frontend.CATT_DIR = folder / "catt"
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(folder / "model.onnx"), options, providers=["CPUExecutionProvider"])
        self.sample_rate = int(json.loads((folder / "model.json").read_text())["sample_rate"])
        # CATT loads on first use (seconds): pay it here, not on someone's first answer.
        self.generate("مرحبا.")

    def generate(self, text: str, sid: int = 0, speed: float = 1.0) -> _Audio:
        from .tinyvoca.numbers import expand_numbers
        from .tinyvoca.text import NothingToPronounce, phonemize

        try:
            phones = phonemize(expand_numbers(text))
        except (NothingToPronounce, ValueError):
            return _Audio(np.zeros(0, dtype=np.float32), self.sample_rate)
        one = lambda value: np.array([value], dtype=np.float32)  # noqa: E731
        audio, _ = self.session.run(
            None,
            {
                "tokens": np.array([phones.ids], dtype=np.int64),
                "stress": np.array([phones.stress], dtype=np.int64),
                "voice": np.array([sid], dtype=np.int64),
                "speed": one(speed),
                "pitch_shift": one(0.0),
                "pitch_range": one(1.0),
            },
        )
        samples = np.asarray(audio[0], dtype=np.float32)
        peak = float(np.max(np.abs(samples))) if samples.size else 0.0
        return _Audio(samples * (0.9 / peak) if peak else samples, self.sample_rate)


def _engine(folder: Path, bundle: Bundle, threads: int):
    if bundle.kind == "tinyvoca":
        return TinyVocaEngine(folder, threads)

    import sherpa_onnx

    if bundle.kind == "kokoro":
        model = sherpa_onnx.OfflineTtsKokoroModelConfig(
            model=str(folder / bundle.model),
            voices=str(folder / "voices.bin"),
            tokens=str(folder / "tokens.txt"),
            lexicon=str(folder / "lexicon-us-en.txt"),
            data_dir=str(folder / "espeak-ng-data"),
            dict_dir=str(folder / "dict"),
            lang="en-us",
        )
        config = sherpa_onnx.OfflineTtsModelConfig(kokoro=model, num_threads=threads)
    else:
        model = sherpa_onnx.OfflineTtsVitsModelConfig(
            model=str(folder / bundle.model),
            tokens=str(folder / "tokens.txt"),
            data_dir=str(folder / "espeak-ng-data"),
        )
        config = sherpa_onnx.OfflineTtsModelConfig(vits=model, num_threads=threads)
    return sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(model=config, max_num_sentences=1))


class Voices:
    def __init__(self, models_dir: Path, threads: int, default_ar: str, default_en: str) -> None:
        self.models_dir = models_dir
        self.threads = threads
        self.defaults = {"ar": default_ar, "en": default_en}
        for lang, voice_id in self.defaults.items():
            if voice_id not in VOICES or VOICES[voice_id].lang != lang:
                raise ValueError(f"default {lang} voice {voice_id!r} is not a {lang} voice in the catalog")
        self._engines: dict[str, object] = {}
        # One engine is not safe to call from two threads at once.
        self._locks: dict[str, threading.Lock] = {}
        self._loading = threading.Lock()

    def preload(self, spec: str) -> None:
        ids = list(VOICES) if spec == "all" else [v.strip() for v in spec.split(",") if v.strip()]
        for voice_id in ids:
            try:
                self._engine_for(self.resolve(voice_id, None))
            except Exception:  # noqa: BLE001 - one bad voice must not keep the others out
                logger.exception("could not load voice %s", voice_id)

    @property
    def loaded(self) -> list[str]:
        return sorted(voice.id for voice in VOICES.values() if voice.bundle.name in self._engines)

    def resolve(self, voice_id: str | None, lang: str | None) -> Voice:
        """The voice asked for, else the default for *lang*. A voice in the wrong language loses to the default."""
        if voice_id:
            if voice_id not in VOICES:
                raise UnknownVoiceError(voice_id)
            voice = VOICES[voice_id]
            if lang is None or voice.lang == lang:
                return voice
        return VOICES[self.defaults.get(lang or "en", self.defaults["en"])]

    def _engine_for(self, voice: Voice):
        name = voice.bundle.name
        if name not in self._engines:
            with self._loading:
                if name not in self._engines:
                    fetch = tinyvoca_dir if voice.bundle.kind == "tinyvoca" else voice_dir
                    folder = fetch(self.models_dir, voice.bundle)
                    self._engines[name] = _engine(folder, voice.bundle, self.threads)
                    self._locks[name] = threading.Lock()
                    logger.info("voice %s loaded", name)
        return self._engines[name], self._locks[name]

    def speak(self, text: str, voice: Voice, speed: float = 1.0) -> Iterator[Chunk]:
        """One chunk per sentence, each made only when the caller asks for it."""
        engine, lock = self._engine_for(voice)
        for sentence in split_sentences(text):
            with lock:
                audio = engine.generate(sentence, sid=voice.speaker, speed=speed)
            if len(audio.samples):
                yield Chunk(sentence, to_pcm16(audio.samples), audio.sample_rate)
