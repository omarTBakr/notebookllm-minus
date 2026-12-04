"""Settings, read once from the environment (SPEECH_*)."""

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default).strip() or default


@dataclass(frozen=True)
class Settings:
    #: Where models are downloaded on first use (the `speech_models` volume in compose).
    models_dir: Path = field(default_factory=lambda: Path(_env("SPEECH_MODELS_DIR", "/models")))
    #: auto: CUDA while the GPU has SPEECH_GPU_MIN_FREE_MB free, else CPU. cpu / cuda force one.
    device: str = field(default_factory=lambda: _env("SPEECH_DEVICE", "auto").lower())
    gpu_min_free_mb: int = field(default_factory=lambda: int(_env("SPEECH_GPU_MIN_FREE_MB", "2500")))
    #: How often the device is reconsidered, in seconds.
    gpu_check_s: float = field(default_factory=lambda: float(_env("SPEECH_GPU_CHECK_S", "30")))
    #: CPU threads for Whisper on the CPU, and for each voice.
    cpu_threads: int = field(default_factory=lambda: int(_env("SPEECH_CPU_THREADS", "4")))
    tts_threads: int = field(default_factory=lambda: int(_env("SPEECH_TTS_THREADS", "2")))
    #: Seconds between partial transcripts while someone is still talking.
    partial_interval_s: float = field(default_factory=lambda: float(_env("SPEECH_PARTIAL_INTERVAL_S", "0.8")))
    #: Partials on the CPU too. Off by default: Whisper pads every call to a
    #: 30 s window, so on the CPU each partial costs seconds and delays the final.
    cpu_partials: bool = field(default_factory=lambda: _env("SPEECH_CPU_PARTIALS", "false").lower() == "true")
    #: Silence that ends an utterance, and the longest utterance before it is cut.
    end_silence_s: float = field(default_factory=lambda: float(_env("SPEECH_END_SILENCE_S", "0.6")))
    max_utterance_s: float = field(default_factory=lambda: float(_env("SPEECH_MAX_UTTERANCE_S", "25")))
    #: Voices loaded at startup ("all", or ids separated by commas); others load when first asked for.
    preload_voices: str = field(default_factory=lambda: _env("SPEECH_PRELOAD_VOICES", "all"))
    default_ar_voice: str = field(default_factory=lambda: _env("SPEECH_DEFAULT_AR_VOICE", "tinyvoca-ar-assistant-f"))
    #: Arabic speech to the Arabic-dialectal Whisper when it is in the models
    #: folder (convert_arabic_whisper.sh); "off" keeps one model for both.
    arabic_whisper: str = field(default_factory=lambda: _env("SPEECH_ARABIC_WHISPER", "auto").lower())
    default_en_voice: str = field(default_factory=lambda: _env("SPEECH_DEFAULT_EN_VOICE", "piper-en-lessac"))
