"""The Arabic models: dialectal Whisper routing, tiny-voca voices, and their checked downloads."""

import io
import zipfile
from types import SimpleNamespace

import numpy as np
import pytest

from speech_service import catalog, models
from speech_service.device import DevicePolicy
from speech_service.stt import WhisperTranscriber


class FakeWhisper:
    """Records calls; detect_language answers *heard*."""

    def __init__(self, name, heard="ar", probs=None):
        self.name, self.heard, self.probs = name, heard, probs or [(heard, 0.9)]
        self.calls = []

    def detect_language(self, audio):
        self.calls.append(("detect",))
        return self.heard, 0.9, self.probs

    def transcribe(self, audio, language=None, **options):
        self.calls.append(("transcribe", language))
        segment = SimpleNamespace(text=f" {self.name} text", no_speech_prob=0.0, avg_logprob=-0.1)
        return iter([segment]), SimpleNamespace(language=language, language_probability=0.9, all_language_probs=[])


def routed(heard, probs=None):
    whisper = WhisperTranscriber(None, DevicePolicy("cpu", 0), 1, arabic_dir="unused")
    base, arabic = FakeWhisper("base", heard, probs), FakeWhisper("arabic")
    whisper._model = (base, arabic)
    return whisper, base, arabic


AUDIO = np.zeros(16000, dtype=np.float32)


def test_arabic_speech_goes_to_the_dialectal_model():
    whisper, base, arabic = routed("ar")
    result = whisper.transcribe(AUDIO, None)
    assert result.text == "arabic text" and result.lang == "ar"
    assert base.calls == [("detect",)], "the base model only detects the language"
    assert arabic.calls == [("transcribe", "ar")]


def test_english_stays_on_the_base_model():
    whisper, base, arabic = routed("en")
    assert whisper.transcribe(AUDIO, None).text == "base text"
    assert base.calls == [("detect",), ("transcribe", "en")] and arabic.calls == []


def test_a_pinned_language_skips_detection():
    whisper, base, arabic = routed("en")
    assert whisper.transcribe(AUDIO, "ar").text == "arabic text"
    assert base.calls == []


def test_a_third_language_becomes_the_likelier_of_arabic_and_english():
    whisper, base, arabic = routed("fa", probs=[("fa", 0.6), ("ar", 0.3), ("en", 0.1)])
    assert whisper.transcribe(AUDIO, None).lang == "ar"
    assert arabic.calls == [("transcribe", "ar")]


def test_without_the_arabic_model_one_model_answers_both():
    whisper = WhisperTranscriber(None, DevicePolicy("cpu", 0), 1)
    assert whisper.models == ["base"]


def test_tiny_voca_is_the_default_arabic_voice_with_eight_voices():
    from speech_service.config import Settings

    voices = [v for v in catalog.VOICES.values() if v.bundle.kind == "tinyvoca"]
    assert len(voices) == 8 and {v.speaker for v in voices} == set(range(8))
    assert all(v.lang == "ar" for v in voices)
    assert catalog.VOICES[Settings().default_ar_voice].bundle.kind == "tinyvoca"


def _catt_zip(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zipped:
        for name, data in files.items():
            zipped.writestr(name, data)
    return buffer.getvalue()


def test_a_tiny_voca_download_that_does_not_match_its_pin_is_refused(tmp_path, monkeypatch):
    def fake_download(url, to):
        to.write_bytes(_catt_zip({"encoder.onnx": b"x", "decoder.onnx": b"y"}) if url.endswith(".zip") else b"not it")

    monkeypatch.setattr(models, "_download", fake_download)
    with pytest.raises(models.ModelIntegrityError):
        models.tinyvoca_dir(tmp_path, catalog.TINYVOCA)
    assert not (tmp_path / "voices" / catalog.TINYVOCA.name).exists(), "nothing half-checked is left behind"


def test_the_arabic_whisper_is_found_only_once_converted(tmp_path):
    assert models.arabic_whisper_dir(tmp_path) is None
    folder = tmp_path / catalog.ARABIC_WHISPER_DIRNAME
    folder.mkdir()
    (folder / "model.bin").write_bytes(b"")
    assert models.arabic_whisper_dir(tmp_path) == folder
