"""Which models exist, where they come from, and how voices are named to the app.

Whisper is pinned to a Hugging Face revision. The voices and the VAD come
from sherpa-onnx releases, which publish no checksums, so the SHA-256 of each
model file is recorded here and checked after download.
"""

from dataclasses import dataclass

WHISPER_REPO = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
WHISPER_REVISION = "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf"

SHERPA_RELEASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
VAD_URL = f"{SHERPA_RELEASE}/asr-models/silero_vad.onnx"
VAD_SHA256 = "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6"


@dataclass(frozen=True)
class Bundle:
    """One downloadable model archive; several voices may share one (Kokoro)."""

    name: str
    kind: str  # "piper" or "kokoro"
    model: str  # the .onnx file inside the archive
    sha256: str

    @property
    def url(self) -> str:
        return f"{SHERPA_RELEASE}/tts-models/{self.name}.tar.bz2"


@dataclass(frozen=True)
class Voice:
    id: str
    lang: str  # "ar" or "en"
    label: str
    description: str
    bundle: Bundle
    speaker: int = 0
    #: Too slow on the CPU for a reply to start promptly (~2 s per sentence).
    slow_on_cpu: bool = False


KAREEM = Bundle(
    "vits-piper-ar_JO-kareem-medium",
    "piper",
    "ar_JO-kareem-medium.onnx",
    "e8cf4ac98d47831f8a8150b90d25938b74bb6168cd03f431a8d43aa8bc8d8309",
)
MIRO = Bundle(
    "vits-piper-ar_JO-SA_miro_V2-high",
    "piper",
    "ar_JO-SA_miro_V2-high.onnx",
    "daccd4b0706489f3299dbfd252a6b2e414b133e9b92bd2ec4b52013036b7b65e",
)
DII = Bundle(
    "vits-piper-ar_JO-SA_dii-high",
    "piper",
    "ar_JO-SA_dii-high.onnx",
    "fa7655ebfc11a54520bb55c2268930782eb5fd32d5eeb308e91e60fc21b3b636",
)
LESSAC = Bundle(
    "vits-piper-en_US-lessac-medium",
    "piper",
    "en_US-lessac-medium.onnx",
    "4ba07d8549906668ee855fd9abf9faf66c5db74742712ff026a159f7277fca9f",
)
KOKORO = Bundle(
    "kokoro-int8-multi-lang-v1_0",
    "kokoro",
    "model.int8.onnx",
    "75635ea3b85a32d00094dcdd61a258aba87c160f7c264c304a7b3ae9d734195e",
)

# Kokoro's speaker ids, from the model's own speaker2id table. Only US English
# speakers: the engine is built with the US lexicon.
_KOKORO_SPEAKERS = [
    ("af_heart", 3, "Heart", "Female, US"),
    ("af_bella", 2, "Bella", "Female, US"),
    ("af_nicole", 6, "Nicole", "Female, US, soft"),
    ("af_sarah", 9, "Sarah", "Female, US"),
    ("am_michael", 16, "Michael", "Male, US"),
    ("am_adam", 11, "Adam", "Male, US"),
    ("am_eric", 13, "Eric", "Male, US"),
]

VOICES: dict[str, Voice] = {
    voice.id: voice
    for voice in [
        Voice("piper-ar-kareem", "ar", "Kareem", "Male · Piper · fast", KAREEM),
        Voice("piper-ar-miro", "ar", "Miro", "Piper high quality · fast", MIRO),
        Voice("piper-ar-dii", "ar", "Dii", "Piper high quality · fast", DII),
        Voice("piper-en-lessac", "en", "Lessac", "Female, US · Piper · fast", LESSAC),
        *[
            Voice(f"kokoro-{key}", "en", label, f"{desc} · Kokoro · natural", KOKORO, speaker=sid, slow_on_cpu=True)
            for key, sid, label, desc in _KOKORO_SPEAKERS
        ],
    ]
}

BUNDLES: dict[str, Bundle] = {voice.bundle.name: voice.bundle for voice in VOICES.values()}
