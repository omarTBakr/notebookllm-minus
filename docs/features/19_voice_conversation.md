# Voice conversation

## What it does

Voice mode lets you talk to a notebook in Arabic or English and hear the answer, with the whole
conversation written out live as it happens. Every model runs on your own machine, so nothing
you say or hear leaves it.

It is built in phases:

| Phase | What | Status |
| --- | --- | --- |
| 0 | Choose the models by measuring them on this machine (`evals/speech/`) | done |
| 1 | The `speech` service (speech to text, text to speech) and the app's client for it | done |
| 2 | Voice mode in the notebook chat: microphone, live transcript, spoken answers, barge-in, voice picker | next |
| 3 | Studio Audio Overview, voiced with the same service | planned |

Until phase 2 lands, the service runs and is tested, but the chat has no microphone button yet.

## Models

| Role | Model | Why |
| --- | --- | --- |
| Speech to text, both languages | **Whisper large-v3-turbo** (faster-whisper, CTranslate2; int8 on the CPU, int8/float16 on the GPU) | One model for Arabic and English, with its own language detection. |
| Finding where speech starts and ends | **Silero VAD** (2 MB ONNX, through sherpa-onnx) | Cuts the microphone stream into utterances. |
| Arabic voices | **Piper** `ar_JO` Kareem, Miro, Dii (sherpa-onnx) | About 0.1 s per sentence on the CPU. |
| English voices | **Piper** `en_US` Lessac, and **Kokoro-82M** int8 (7 US speakers) | Lessac is instant; Kokoro sounds more natural but takes about 2 s per sentence on the CPU. |

The user picks the voice for each language in the app. The defaults are Kareem and Lessac, the
two that start speaking at once on the CPU. Piper itself (`piper-tts`) is GPL-3.0, so the voices
run through sherpa-onnx (Apache-2.0) instead; the repository stays MIT.

### Why these: the bake-off (phase 0)

`evals/speech/bakeoff.py` measured the candidates on this laptop (i7-14650HX, RTX 4060 8 GB), on
20 FLEURS test clips per language (Egyptian Arabic, US English; CC-BY 4.0), with the language
left to detection, as voice mode does. Word error rate is after normalising Arabic letter
variants and diacritics.

| Speech to text | Device | Arabic WER | English WER | Language detected | Compute per second of speech |
| --- | --- | --- | --- | --- | --- |
| **large-v3-turbo** | GPU | **8.8%** | **5.0%** | 40/40 | 0.05 s |
| **large-v3-turbo** | CPU int8 | 9.0% | 5.2% | 40/40 | 0.6–0.74 s |
| small | GPU | 23.4% | 7.3% | 40/40 | 0.02 s |
| small | CPU int8 | 24.3% | 6.8% | 40/40 | 0.15–0.18 s |

Turbo was chosen over small for its Arabic: small gets about one word in four wrong.

| Voice (CPU, 4 threads) | Language | Per sentence (median) | Real-time factor |
| --- | --- | --- | --- |
| Piper Kareem (medium) | Arabic | 0.14 s | 0.025 |
| Piper Miro V2 (high) | Arabic | 0.10 s | 0.028 |
| Piper Dii (high) | Arabic | 0.12 s | 0.030 |
| Piper Lessac (medium) | English | 0.09 s | 0.025 |
| Kokoro-82M int8 | English | 2.2 s | 0.58 |

Re-run it with `uv run --project evals/speech python evals/speech/bakeoff.py fetch|stt|stt-samples|tts`.
Models, clips and reports stay in `evals/speech/.cache/` and `evals/speech/reports/`
(both gitignored).

## How it works

### The speech service (`speech/`)

A small FastAPI app in its own uv project and container, so the app image stays slim and the
models load once.

- **`WS /stt?lang=auto|ar|en`**. The client streams 16 kHz mono 16-bit PCM as binary frames.
  - `speech_start` is sent as soon as Silero hears speech. Phase 2 uses it for barge-in.
  - While the person talks, the open utterance is re-transcribed every
    `SPEECH_PARTIAL_INTERVAL_S` and sent as a `partial`. This happens on the GPU only, unless
    `SPEECH_CPU_PARTIALS=true`: Whisper pads every call to a 30 s window, so on the CPU each
    partial costs seconds and would delay the final.
  - When they stop (`SPEECH_END_SILENCE_S` of silence), the utterance is transcribed once more and
    sent as a `final`, with `lang`, `prob`, `duration_s`, `decode_s` and `device`.
  - Each utterance goes to Whisper with 0.3 s of the audio before it. Silero marks the start of
    speech late for soft first syllables, and without this, "The cabbage juice…" came back as
    "juice…".
  - Finals are transcribed in order by one worker, so feeding audio never waits on Whisper.
  - Only Arabic and English are answered. If Whisper hears a third language, the likelier of
    the two is used. Text Whisper is known to invent on silence ("Thank you.",
    "ترجمة نانسي قنقر") is dropped, and the client gets `discarded`.
  - Send `{"type": "end"}` to have the open utterance transcribed and the socket closed, or
    `{"type": "lang", "lang": "ar"}` to pin the language.
- **`POST /tts`** `{text, voice?, lang?, speed?}` returns mono 16-bit PCM, streamed a sentence at
  a time. The rate is in `X-Sample-Rate` (22050 for Piper, 24000 for Kokoro), and the voice used
  is in `X-Voice`.
  - The text is cut into sentences, with Arabic and English punctuation. Decimals and common
    abbreviations stay inside their sentence, and a long sentence is cut at a comma.
  - Markdown and citation markers (`[1]`) are not read aloud.
  - A voice in the wrong language for `lang` gives way to that language's default.
- **`GET /voices`** lists every voice with its language, label, whether it is slow on the CPU,
  and the defaults.
- **`GET /health`** reports `loading`, `ready` or `error`, and which device Whisper is on.
  Models load in the background after startup, so it answers at once.
- **Models** download on first start into `SPEECH_MODELS_DIR`: the `speech_models` volume in
  compose, about 2 GB.
  - Whisper is pinned to a Hugging Face revision.
  - The voices and the VAD come from sherpa-onnx releases, which publish no checksums. The
    SHA-256 of each model file is pinned in `speech_service/catalog.py` and checked after
    download, before the voice is used.
- **GPU when it is free** (`speech_service/device.py`).
  - With `SPEECH_DEVICE=auto`, Whisper loads on CUDA while the GPU has `SPEECH_GPU_MIN_FREE_MB`
    free, and on the CPU otherwise. The choice is reconsidered every `SPEECH_GPU_CHECK_S`.
  - Once on the GPU it stays there, because its own memory would otherwise look like a busy card.
  - A CUDA error moves it to the CPU, and it doesn't try CUDA again for ten minutes.
  - The first call on CUDA loads cuDNN and picks kernels, which took 38 s in testing. A warm-up
    call right after loading pays that cost.
  - Voices always run on the CPU.

### Where it runs

| Where | Device | When the final transcript arrives (measured) | How |
| --- | --- | --- | --- |
| On the host | GPU when free | about 0.5 s after an 8–12 s utterance ends | `speech/run-host.sh`, then `SPEECH_URL=http://host.docker.internal:8090` |
| In Docker | CPU | about 7–9 s after an 8–12 s utterance ends; roughly 2.5–4 s for a 3–5 s question | `docker compose --profile voice up -d speech` |

Docker Desktop on Linux runs containers in a VM and cannot hand them an NVIDIA GPU: its only GPU
device is `webgpu`, with no NVIDIA runtime. Ollama runs on the host for the same reason. The
container is therefore CPU-only. `run-host.sh` runs the same code on the host, with the CUDA
libraries from the `cuda` dependency group.

The service uses about 2.75 GB of RAM with every voice loaded. Compose caps it at 4 GB.

### In the app (`src/application/providers/speech/`)

A provider family on the web search pattern:
- `SpeechInterface`, with `LocalSpeechProvider` as its HTTP client: `health`, `voices`,
  `speak` (an async context that streams the PCM) and `transcript_url`.
- `SpeechFactory` builds it from `SPEECH_PROVIDER`, and `ProviderCache.speech()` keeps one per
  process.
- `SPEECH_PROVIDER=""` leaves voice mode off. In phase 2, that also hides the microphone button.

## Settings

App (`env/.env.app`, `src/.env`):

| Setting | Does what |
| --- | --- |
| `SPEECH_PROVIDER` | `""` (off) or `local` |
| `SPEECH_URL` | `http://speech:8000` in Docker; `http://host.docker.internal:8090` for the host service |
| `SPEECH_TIMEOUT_S` | for each call to the service |

Speech service (its own environment):

| Setting | Default | Does what |
| --- | --- | --- |
| `SPEECH_MODELS_DIR` | `/models` | where models are downloaded |
| `SPEECH_DEVICE` | `auto` | `auto`, `cpu` or `cuda` |
| `SPEECH_GPU_MIN_FREE_MB` | 2500 | free GPU memory needed to move Whisper there |
| `SPEECH_GPU_CHECK_S` | 30 | how often that is checked |
| `SPEECH_CPU_THREADS` | 4 (8 in compose) | Whisper's threads on the CPU |
| `SPEECH_TTS_THREADS` | 2 | threads per voice |
| `SPEECH_PARTIAL_INTERVAL_S` | 0.8 | seconds between partial transcripts |
| `SPEECH_CPU_PARTIALS` | false | partials on the CPU too |
| `SPEECH_END_SILENCE_S` | 0.6 | silence that ends an utterance |
| `SPEECH_MAX_UTTERANCE_S` | 25 | the longest utterance before it is cut |
| `SPEECH_PRELOAD_VOICES` | `all` | voices loaded at startup; others load when first used |
| `SPEECH_DEFAULT_AR_VOICE` / `SPEECH_DEFAULT_EN_VOICE` | `piper-ar-kareem` / `piper-en-lessac` | each language's default voice |

## Tests

- `speech/tests/` (`uv run --project speech python -m pytest`, from `speech/`):
  - the sentence cutter (Arabic and English punctuation, decimals, abbreviations, markdown, long
    sentences)
  - the device policy
  - the streaming session against a scripted VAD and a fake Whisper: event order, partials only
    while speaking and only on the GPU, the language pin, pre-roll for short and long utterances,
    feeding never blocked by a slow transcription, and discarded silence
  - the API against fakes: voices, PCM streaming per sentence, default and fallback voices,
    Kokoro speaker ids, 404 and 422 errors, refusal while loading, and the transcript socket
  - one round trip with the real models (Kareem speaks, Whisper hears it back as Arabic), run
    when `SPEECH_TEST_MODELS_DIR` points at downloaded models
- `tests/providers/test_speech_provider.py`: the app's client against `httpx.MockTransport`, the
  factory and the provider cache.
- `speech/try_service.py` streams a WAV to a running service at real-time pace and prints each
  event with its timing. The latency figures above come from it.

## Diagrams

[Speech service classes](../../software_engineering/4_class_diagrams/speech_service.png) ·
[streaming transcript and spoken reply](../../software_engineering/3_sequence_diagrams/speech_streaming.png) ·
[providers](../../software_engineering/4_class_diagrams/providers.png)

## Known limits

- In Docker the service is CPU-only, so it misses the live partials and the final transcript
  lags. Use `run-host.sh` for the GPU.
- Once Whisper is on the GPU it stays there, and its ~1.5 GB is not handed back to Ollama while
  idle.
- Kokoro uses the US English lexicon, so only its US speakers are offered.
- The voices always run on the CPU. Kokoro on the GPU would need sherpa-onnx's CUDA build.
- Whisper handles mixed Arabic and English in one utterance less well than either language
  alone.
