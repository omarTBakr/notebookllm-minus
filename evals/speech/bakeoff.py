"""Measure local speech models on this machine, to choose the ones voice mode ships with.

    uv run --project evals/speech python evals/speech/bakeoff.py fetch      # FLEURS clips + TTS voices
    uv run --project evals/speech python evals/speech/bakeoff.py stt [--device cpu|cuda]
    uv run --project evals/speech python evals/speech/bakeoff.py stt-samples   # a few transcripts to read
    uv run --project evals/speech python evals/speech/bakeoff.py tts

Speech to text: FLEURS test clips (CC-BY 4.0), Egyptian Arabic and US English, read
one parquet row group at a time so only a few MB are downloaded. Each Whisper size
transcribes every clip with the language left to detection, as voice mode will.
Reported: WER and CER after normalisation, how often the language was detected right,
and the real-time factor (seconds of compute per second of audio).

Text to speech: answer-like sentences in each language, through Kokoro and Piper
voices on sherpa-onnx. Reported: time to the first audio and the real-time factor.
The WAVs are written next to the report so the voices can be judged by ear.

Everything lands in evals/speech/.cache (models, clips) and evals/speech/reports.
"""

from __future__ import annotations

import argparse
import io
import json
import re
import statistics
import tarfile
import time
import unicodedata
import urllib.request
from pathlib import Path

import numpy as np
import soundfile as sf

HERE = Path(__file__).resolve().parent
CACHE = HERE / ".cache"
CLIPS = CACHE / "clips"
VOICES = CACHE / "voices"
REPORTS = HERE / "reports"

FLEURS = "https://huggingface.co/datasets/google/fleurs/resolve/refs%2Fconvert%2Fparquet/{lang}/test/0000.parquet"
FLEURS_LANGS = {"ar": "ar_eg", "en": "en_us"}
CLIPS_PER_LANG = 20
SAMPLE_CLIPS = 4  # per language, for `stt-samples`

SHERPA_TTS = "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/{name}.tar.bz2"
TTS_VOICES = {
    "en": ["kokoro-int8-multi-lang-v1_0", "vits-piper-en_US-lessac-medium"],
    "ar": ["vits-piper-ar_JO-kareem-medium", "vits-piper-ar_JO-SA_miro_V2-high", "vits-piper-ar_JO-SA_dii-high"],
}
TTS_SENTENCES = {
    "en": [
        "The Kestrel Trail has a seven hundred and fifty watt hour battery and a range of about one hundred kilometres.",
        "According to your sources, the warranty covers the frame for five years.",
        "Two documents disagree here: the review measured one hundred kilometres, the specification claims one hundred and ten.",
        "Yes.",
        "I could not find that in your notebook, so this answer comes from the web.",
    ],
    "ar": [
        "تحتوي دراجة كيستريل على بطارية سعتها سبعمئة وخمسون واط ساعة، ومداها حوالي مئة كيلومتر.",
        "وفقاً لمصادرك، يغطي الضمان الإطار لمدة خمس سنوات.",
        "هناك اختلاف بين المستندين: المراجعة قاست مئة كيلومتر، والمواصفات تذكر مئة وعشرة.",
        "نعم.",
        "لم أجد ذلك في دفترك، لذلك تأتي هذه الإجابة من الويب.",
    ],
}

WHISPER_SIZES = ["large-v3-turbo", "small"]


# --- fetch --------------------------------------------------------------------------


def fetch_clips() -> None:
    import pyarrow.parquet as pq
    from huggingface_hub import HfFileSystem

    fs = HfFileSystem()
    for lang, config in FLEURS_LANGS.items():
        out = CLIPS / lang
        if out.exists() and len(list(out.glob("*.wav"))) >= CLIPS_PER_LANG:
            print(f"{lang}: clips already here")
            continue
        out.mkdir(parents=True, exist_ok=True)
        path = f"datasets/google/fleurs@refs/convert/parquet/{config}/test/0000.parquet"
        with fs.open(path, "rb", block_size=4 * 1024 * 1024) as handle:
            table = pq.ParquetFile(handle).read_row_group(0, columns=["id", "audio", "transcription"])
        refs = {}
        for row in table.to_pylist()[:CLIPS_PER_LANG]:
            audio, rate = sf.read(io.BytesIO(row["audio"]["bytes"]), dtype="float32")
            name = f"{row['id']}.wav"
            sf.write(out / name, audio, rate)
            refs[name] = row["transcription"]
        (out / "refs.json").write_text(json.dumps(refs, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{lang}: {len(refs)} clips")


def fetch_voices() -> None:
    VOICES.mkdir(parents=True, exist_ok=True)
    for name in [voice for voices in TTS_VOICES.values() for voice in voices]:
        if (VOICES / name).exists():
            continue
        print(f"downloading {name}")
        with urllib.request.urlopen(SHERPA_TTS.format(name=name)) as response:
            with tarfile.open(fileobj=io.BytesIO(response.read()), mode="r:bz2") as archive:
                archive.extractall(VOICES, filter="data")


# --- stt ----------------------------------------------------------------------------

_ARABIC_DIACRITICS = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭـ]")


def normalise(text: str, lang: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower()
    if lang == "ar":
        text = _ARABIC_DIACRITICS.sub("", text)
        text = re.sub("[إأآا]", "ا", text)
        text = text.replace("ى", "ي").replace("ة", "ه")
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def run_stt(device: str) -> dict:
    import jiwer
    from faster_whisper import WhisperModel

    results = {}
    for size in WHISPER_SIZES:
        compute = "int8" if device == "cpu" else "int8_float16"
        started = time.perf_counter()
        model = WhisperModel(size, device=device, compute_type=compute, download_root=str(CACHE / "whisper"))
        load_s = time.perf_counter() - started
        model.transcribe(np.zeros(16000, dtype=np.float32))  # warm up
        for lang in FLEURS_LANGS:
            refs = json.loads((CLIPS / lang / "refs.json").read_text(encoding="utf-8"))
            hyps, gold, audio_s, compute_s, lang_ok = [], [], 0.0, 0.0, 0
            for name, ref in refs.items():
                audio, rate = sf.read(CLIPS / lang / name, dtype="float32")
                started = time.perf_counter()
                segments, info = model.transcribe(audio, beam_size=1, vad_filter=False)
                text = " ".join(segment.text for segment in segments)
                compute_s += time.perf_counter() - started
                audio_s += len(audio) / rate
                lang_ok += info.language == lang
                hyps.append(normalise(text, lang))
                gold.append(normalise(ref, lang))
            key = f"{size}/{device}/{lang}"
            results[key] = {
                "wer": round(jiwer.wer(gold, hyps), 3),
                "cer": round(jiwer.cer(gold, hyps), 3),
                "lang_detected": f"{lang_ok}/{len(refs)}",
                "rtf": round(compute_s / audio_s, 3),
                "mean_clip_s": round(audio_s / len(refs), 1),
                "load_s": round(load_s, 1),
            }
            print(key, results[key], flush=True)
        del model
    return results


def run_stt_samples(device: str) -> dict:
    """A few clips per language with every model's transcript, to judge by reading."""
    import shutil

    from faster_whisper import WhisperModel

    out = REPORTS / "stt_samples"
    out.mkdir(parents=True, exist_ok=True)
    samples = {}
    for lang in FLEURS_LANGS:
        refs = json.loads((CLIPS / lang / "refs.json").read_text(encoding="utf-8"))
        samples[lang] = []
        for name, ref in list(refs.items())[:SAMPLE_CLIPS]:
            shutil.copy(CLIPS / lang / name, out / f"{lang}_{name}")
            info = sf.info(CLIPS / lang / name)
            samples[lang].append({"clip": f"{lang}_{name}", "seconds": round(info.duration, 1), "reference": ref})
    for size in WHISPER_SIZES:
        compute = "int8" if device == "cpu" else "int8_float16"
        model = WhisperModel(size, device=device, compute_type=compute, download_root=str(CACHE / "whisper"))
        model.transcribe(np.zeros(16000, dtype=np.float32))  # warm up
        for lang, items in samples.items():
            for item in items:
                audio, _ = sf.read(out / item["clip"], dtype="float32")
                started = time.perf_counter()
                segments, info = model.transcribe(audio, beam_size=1, vad_filter=False)
                text = " ".join(segment.text.strip() for segment in segments)
                item[f"{size}/{device}"] = {
                    "text": text,
                    "lang": info.language,
                    "compute_s": round(time.perf_counter() - started, 2),
                }
                print(size, item["clip"], item[f"{size}/{device}"], flush=True)
        del model
    return samples


# --- tts ----------------------------------------------------------------------------


def tts_engine(name: str, threads: int):
    import sherpa_onnx

    folder = VOICES / name
    if name.startswith("kokoro"):
        model = sherpa_onnx.OfflineTtsKokoroModelConfig(
            model=str(next(folder.glob("model*.onnx"))),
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
            model=str(next(folder.glob("*.onnx"))),
            tokens=str(folder / "tokens.txt"),
            data_dir=str(folder / "espeak-ng-data"),
        )
        config = sherpa_onnx.OfflineTtsModelConfig(vits=model, num_threads=threads)
    return sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(model=config))


def run_tts(threads: int) -> dict:
    out = REPORTS / "tts_samples"
    out.mkdir(parents=True, exist_ok=True)
    results = {}
    for lang, voices in TTS_VOICES.items():
        for name in voices:
            engine = tts_engine(name, threads)
            engine.generate("warm up", sid=0, speed=1.0)
            firsts, rtfs = [], []
            pieces = []
            for sentence in TTS_SENTENCES[lang]:
                started = time.perf_counter()
                audio = engine.generate(sentence, sid=0, speed=1.0)
                elapsed = time.perf_counter() - started
                seconds = len(audio.samples) / audio.sample_rate
                firsts.append(elapsed)  # one sentence is the unit voice mode streams
                rtfs.append(elapsed / seconds if seconds else 0.0)
                pieces.append(np.asarray(audio.samples, dtype=np.float32))
                pieces.append(np.zeros(int(audio.sample_rate * 0.4), dtype=np.float32))
            sf.write(out / f"{lang}_{name}.wav", np.concatenate(pieces), audio.sample_rate)
            key = f"{name}/{threads}t"
            results[key] = {
                "lang": lang,
                "sentence_s_median": round(statistics.median(firsts), 3),
                "sentence_s_max": round(max(firsts), 3),
                "rtf": round(statistics.mean(rtfs), 3),
                "sample_rate": audio.sample_rate,
            }
            print(key, results[key], flush=True)
    return results


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=["fetch", "stt", "stt-samples", "tts"])
    parser.add_argument("--device", default="cpu", choices=["cpu", "cuda"])
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()

    REPORTS.mkdir(parents=True, exist_ok=True)
    if args.step == "fetch":
        fetch_clips()
        fetch_voices()
        return
    if args.step == "stt-samples":
        report = REPORTS / f"stt_samples_{args.device}.json"
        report.write_text(json.dumps(run_stt_samples(args.device), ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"wrote {report}")
        return
    results = run_stt(args.device) if args.step == "stt" else run_tts(args.threads)
    suffix = args.device if args.step == "stt" else f"{args.threads}t"
    report = REPORTS / f"{args.step}_{suffix}.json"
    report.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"wrote {report}")


if __name__ == "__main__":
    main()
