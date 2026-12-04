"""Which models exist, where they come from, and how voices are named to the app.

Whisper is pinned to a Hugging Face revision. The voices and the VAD come
from sherpa-onnx releases, which publish no checksums, so the SHA-256 of each
model file is recorded here and checked after download. tiny-voca-arabic
comes from its Hugging Face repository at a pinned revision, and its CATT
diacritizer from the CATT release; both are checked the same way.

The Arabic-dialectal Whisper (oddadmix) is optional: convert_arabic_whisper.sh
writes it into the models folder, and Arabic speech is then transcribed by it
(see stt.WhisperTranscriber).
"""

from dataclasses import dataclass

WHISPER_REPO = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
WHISPER_REVISION = "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf"

SHERPA_RELEASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
VAD_URL = f"{SHERPA_RELEASE}/asr-models/silero_vad.onnx"
VAD_SHA256 = "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6"


# The Arabic-dialectal fine-tune of large-v3-turbo (oddadmix, Apache-2.0),
# converted to CTranslate2 by convert_arabic_whisper.sh. Its tokenizer is the
# base model's (fine-tuning keeps the vocabulary; its own tokenizer config is
# in a newer format the converter cannot read).
ARABIC_WHISPER_REPO = "oddadmix/whisper-large-v3-turbo-arabic-dialectal-v2"
ARABIC_WHISPER_REVISION = "b12b09bc6601f2116410ccc9716596de0301c24a"
ARABIC_WHISPER_TOKENIZER_REPO = "openai/whisper-large-v3-turbo"
ARABIC_WHISPER_TOKENIZER_REVISION = "41f01f3fe87f28c78e2fbf8b568835947dd65ed9"
ARABIC_WHISPER_DIRNAME = "whisper-arabic-dialectal-v2"

# tiny-voca-arabic v2.1 (oddadmix, Apache-2.0): eight MSA voices in one 21 MB model.
TINYVOCA_REPO = "oddadmix/tiny-voca-arabic-v2.1"
TINYVOCA_REVISION = "8562a4eabc31f6d01f3c65ac96df4ad9f6af254b"
TINYVOCA_FILES = {
    "onnx/model.onnx": "5e4d26c9188345142080dd84f1382678e8ec066798bdf36607a42ad23ab2d1ca",
    "onnx/model.json": "e622c35c3a872633b6655da174fd20fc26572816f321678c3c379d9f8031a984",
}
# The CATT diacritizer it reads text through (abjadai/catt v2 release, Apache-2.0).
CATT_URL = "https://github.com/abjadai/catt/releases/download/v2/ed_model_onnx.zip"
CATT_FILES = {
    "encoder.onnx": "988a91ec817bc50a7857a9851a5edd80d6a4c2f594b7ba6fea615b4ebe336590",
    "decoder.onnx": "9ab419f6e48b25f81e08e64479fc1caa6921a88dbba9932a901fc64ce8cf1240",
}


@dataclass(frozen=True)
class Bundle:
    """One downloadable model archive; several voices may share one (Kokoro)."""

    name: str
    kind: str  # "piper", "kokoro" or "tinyvoca"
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
TINYVOCA = Bundle(
    "tiny-voca-arabic-v2.1",
    "tinyvoca",
    "model.onnx",
    TINYVOCA_FILES["onnx/model.onnx"],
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

# tiny-voca's voice index, name and style, in the order of "voices" in model.json.
_TINYVOCA_SPEAKERS = [
    ("assistant-f", 0, "Assistant (female)", "Female · assistant"),
    ("assistant-m", 1, "Assistant (male)", "Male · assistant"),
    ("news-f", 2, "News (female)", "Female · news reading"),
    ("news-m", 3, "News (male)", "Male · news reading"),
    ("story-f", 4, "Story (female)", "Female · storytelling"),
    ("story-m", 5, "Story (male)", "Male · storytelling"),
    ("promo-f", 6, "Promo (female)", "Female · lively"),
    ("promo-m", 7, "Promo (male)", "Male · lively"),
]

VOICES: dict[str, Voice] = {
    voice.id: voice
    for voice in [
        *[
            Voice(f"tinyvoca-ar-{key}", "ar", label, f"{desc} · tiny-voca · clear MSA", TINYVOCA, speaker=sid)
            for key, sid, label, desc in _TINYVOCA_SPEAKERS
        ],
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
