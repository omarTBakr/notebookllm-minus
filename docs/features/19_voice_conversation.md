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
| 2 | Voice mode in the notebook chat: an orb over the chat, live captions, spoken answers, barge-in, writing mode, voice picker | done |

## Using it

1. Run the speech service (see [Where it runs](#where-it-runs)) and set `SPEECH_PROVIDER=local` and
   `SPEECH_URL` for the app.
2. Open a notebook and press the microphone next to the send button, or the **Audio Overview**
   card in Studio. The browser asks for the microphone once. The voice view appears at once
   ("Opening the microphone", then "Connecting"). If the speech service has only just started
   and is still loading its models, it says "Speech is warming up" and waits (up to
   `SPEECH_WARMUP_WAIT_S`, 90 s) instead of failing.
3. The chat is covered by the voice view, dark in both themes, with a glow that takes the orb's
   colour.
   - **Header:** the notebook's name, how many sources it answers from, and a session timer.
   - **Centre:** the orb, what it is doing (listening, hearing you, thinking, speaking, muted),
     and a two-line live transcript. The current line is your words as you say them (blue) or the
     sentence being spoken (violet), with the other side's last line faded above it.
   - **Starter questions** before the first turn: "Summarise this notebook", "What are the key
     facts?" and "Quiz me on it". A tap asks it aloud, like a spoken question.
   - **Round controls:** mute the microphone (nothing is sent while muted), writing mode
     (keyboard), voice settings, and a red end button.
   - The orb is a sphere of soft clouds that drift and swirl inside it.
   - It is **blue** and swells with your voice while you talk.
   - It turns **violet** and pulses with the model's voice while it answers.
   - It breathes slowly while it thinks, and its clouds churn faster.
   - The louder the voice, the faster the clouds swirl. The colour fades between blue and violet.
   - The caption shows your words as you say them (on the GPU), then each sentence the model
     speaks.
4. When you stop talking, your words become a question and the answer is written and spoken at
   the same time. Talk over the answer to stop it; what was said so far is kept.
5. **Writing mode** stops the voice and uncovers the chat. Every spoken turn is already there as
   text, so you can read the whole conversation and carry on by typing: answers come back as
   text, in the same thread. A picture or a `/memory` command works as always.
6. **Back to voice**: the microphone button (outlined in writing mode) starts the spoken
   conversation again, in the same chat. The model sees the typed turns as history.
7. The settings button picks the **model** that answers ("Same as the notebook", the default, or
   any chat model the app offers, local or hosted), pins the language (Auto, Arabic, English),
   picks the Arabic and the English voice, and turns "Interrupt by talking" off. These are kept
   in the browser. A new model choice is loaded at once, before the next question.
8. **End** returns to the plain chat. Switching notebooks also ends the conversation.
9. **Faster answers:** "Safety checks (guardrails)" in chat settings switches the guardrails off
   for every notebook and user (see [Guardrails](10_guardrails.md#the-switch-in-chat-settings)).
   With them on, every spoken answer waits on a check of the question and of each passage.
   Measured 2026-12-04 on this machine (RTX 4060 8 GB, gemma3:4b voice model, gemma4:e4b guard),
   from the end of a question to the first spoken word: **4.3–5.8 s with the guardrails off,
   16–29 s with them on**. While they were on, Ollama swapped the two models 35 times in ten
   minutes.

### Why the first answer used to be slow, and what happens now

- **The models load before the first question.** When a session opens, the app asks Ollama to
  load the voice answer model, with the same `num_ctx` as the answers so it is not loaded twice,
  and runs one embedding. They load while you say your first sentence
  (`deps.warm_voice_models`).
- **Hidden reasoning is off where nobody reads it.** Until 2026-12-04, a client built with
  `thinking=False` still let gemma4:e4b reason on Ollama, because `think` was only sent when true.
  Each guard verdict cost about 700 hidden tokens (12.6 s instead of 1.4 s). `think:false` is now
  sent for the guards, the planner, voice, captions and memory.
- **One model, not two.** With guardrails on, the guard model is the default model (gemma4:e4b).
  A different voice model makes Ollama swap models two or three times per turn on an 8 GB card,
  so with guardrails on, "Same as the notebook" (on gemma4:e4b) is the fast choice. With the
  guardrails off, gemma3:4b is a little faster (74 vs 61 tokens/s here).
- The model is the voice settings' choice, sent to the server as `{"type": "config", "model":
  ""}` (the notebook's own) or a qualified id. `VOICE_CHAT_MODEL` only applies to a client that
  sends no choice.
- The server logs each session's set-up time: `Voice session ready in N ms (speech warm-up M
  ms)`. Warm, it is a few milliseconds; clicking through to "Listening" took 71 ms in Chrome.

### Try it on this machine

The commands are make targets (the `Makefile` at the repository root; `make` lists them). Put
this machine's compose project name and ports in `Makefile.local` (gitignored), e.g.
`PROJECT = nlm-e2e`.

1. **Start the speech service**, in its own terminal:
   - `make voice` runs it on the host GPU, on port 8090: about 0.5 s to the final transcript, with
     live words while you talk. It reuses the models in `evals/speech/.cache` if they are there;
     otherwise the first start downloads about 2 GB. On an 8 GB GPU, with the Arabic-dialectal
     Whisper loaded too (~2.1 GB together), the answer model can fail with Ollama's `CUDA error:
     out of memory`; for English only, start it with `SPEECH_ARABIC_WHISPER=off make voice`
     (~1.2 GB).
   - `make voice-docker` runs it in Docker instead. That is CPU only: no live words, and the final
     takes seconds.
   - `make voice-health` shows when it is `ready`.
2. **Point the app at it**, in `Docker/env/.env.app`:
   ```bash
   SPEECH_PROVIDER=local
   SPEECH_URL=http://host.docker.internal:8090   # make voice; http://speech:8000 for make voice-docker
   VOICE_CHAT_MODEL=local/gemma3:4b               # optional: a small model answers voice turns sooner
   ```
3. **Build and restart the app**:
   - `make build-app` (10–15 min on the external drive), then `make up-app`.
   - After an env change alone, `make up-app` is enough.
   - After a change to `services/nginx/gateway.conf`, run `make nginx-reload`; that file is what
     lets the voice WebSocket through nginx.
4. **Check it**: `make voice-check` shows the app's voice settings and whether it reaches the speech
   service. Then open http://localhost:8081, open a notebook, press the microphone and talk.
   - If nothing happens, look in the browser console, and in `make logs`.
   - With the guardrails on a model that does not fit the GPU, every answer waits on them.
     `GUARDRAILS_ENABLED=false` shows how fast the voice path itself is.
   - If every answer crawls (a few words a second), check `ollama ps`. A `PROCESSOR` column of
     `100% CPU` means Ollama started before the NVIDIA driver at boot and never found the GPU
     (seen 2026-12-04, after three days on the CPU). `sudo systemctl restart ollama` fixes it.
5. **Automated checks**: `make check` runs lint and all three suites (app, speech service,
   frontend).

## Models

| Role | Model | Why |
| --- | --- | --- |
| Speech to text, both languages | **Whisper large-v3-turbo** (faster-whisper, CTranslate2; int8 on the CPU, int8/float16 on the GPU) | Detects the language of every utterance, and transcribes English (and Arabic, when the model below is not installed). |
| Speech to text, Arabic | **[whisper-large-v3-turbo-arabic-dialectal-v2](https://huggingface.co/oddadmix/whisper-large-v3-turbo-arabic-dialectal-v2)** (oddadmix/Ahmed Wasfy, Apache-2.0), optional | Fine-tuned on 13 Arabic dialects. Installed once with `make voice-arabic-model`; Arabic speech then goes to it. |
| Finding where speech starts and ends | **Silero VAD** (2 MB ONNX, through sherpa-onnx) | Cuts the microphone stream into utterances. |
| Arabic voices | **[tiny-voca-arabic v2.1](https://huggingface.co/oddadmix/tiny-voca-arabic-v2.1)** (oddadmix, Apache-2.0): 8 MSA voices (assistant, news, story, promo; female and male), with the CATT diacritizer; and **Piper** `ar_JO` Kareem, Miro, Dii | tiny-voca is the default: it says what is written (vowels added by CATT, numbers read as words), ~0.1–0.4 s per sentence on the CPU. Piper stays selectable. |
| English voices | **Piper** `en_US` Lessac, and **Kokoro-82M** int8 (7 US speakers) | Lessac is instant; Kokoro sounds more natural but takes about 2 s per sentence on the CPU. |

The user picks the voice for each language in the app. The defaults are tiny-voca's female
assistant voice and Lessac. Each sentence of an answer is spoken in the voice of its own script,
so an English sentence inside an Arabic answer goes to the English voice. Piper itself (`piper-tts`) is GPL-3.0, so the voices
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

### Ahmed Wasfy's Arabic models (2026-12-04)

Measured on this laptop against the models above. Speech to text adds 39 held-out dialect clips
(3 per dialect from `oddadmix/lahgtna-v3-small`'s test split); language left to detection.

| Speech to text (CPU int8) | Dialects WER | Dialect language detected | MSA WER (FLEURS) | English WER | English detected |
| --- | --- | --- | --- | --- | --- |
| large-v3-turbo | 44.1% | 37/39 | **9.2%** | **5.2%** | **20/20** |
| turbo-arabic-dialectal-v2 | **27.0%** | **39/39** | 11.9% | 12.7% (5.0% with the language given) | 18/20 |

The fine-tune hears dialects much better, but mistakes some English for Arabic. Hence the routing:
the base model detects the language, Arabic goes to the fine-tune, English stays on the base
model. MSA reads about as well as before (12% against 9% word errors).

| Arabic voice (CPU, 4 threads) | Per sentence | WER when Whisper hears it back |
| --- | --- | --- |
| Piper Kareem | 0.15 s | 47.8% |
| tiny-voca v2.1 (8 voices) | ~0.4 s cold, ~0.05–0.2 s warm | 19.6–26.1% |

Most of tiny-voca's remaining "errors" are Whisper writing spoken numbers as digits. Reading the
transcripts, tiny-voca said every test sentence right; Piper garbled two of five, and its "نعم"
was heard as "لا".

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

### Voice mode in the chat (phase 2)

`WS /chat/chats/{chat_id}/voice?lang=auto|ar|en` (`presentation/routes/chat/voice.py`) carries one
conversation. The browser never talks to the speech service: the route relays the microphone to
`/stt` and runs each utterance through the notebook's ordinary answer path.

- **Who may connect.** The chat router's own checks guard it (`require_user`, `enforce_ownership`;
  they take an `HTTPConnection` so they work for a WebSocket too). The route also refuses a
  handshake whose `Origin` is another site (close code 4403), because the CSRF middleware sees
  only HTTP requests. With voice mode off, or the service down or loading, it closes with 4503,
  and the browser says why.
- **One turn** (`application/services/voice/VoiceSession.py`):
  - A `final` utterance is sent to the browser as `user`, stored as the question, and answered by
    `ChatService.answer_stream(..., lang=<detected>, spoken=True)`. Retrieval, web search,
    guardrails, citations and the stored transcript are the same as for a typed question.
  - `spoken=True` skips the planner, so there are no `step` events and no complex path: each would
    add a model call before the first word. It also adds `chat.spoken_style` to the system prompt:
    two to four short sentences of plain prose, no markdown, and citation markers kept for the
    transcript.
  - The answer client is built with `thinking=False`, on `VOICE_CHAT_MODEL` when it is set, or the
    notebook's own model otherwise.
  - Answer events go to the browser in the chat's SSE shapes, so `chat.js` renders a voice turn
    with the same code as a typed one.
  - `SentenceBuffer` collects the deltas. Each finished sentence goes to `POST /tts` in the
    language's chosen voice while the next is still being written. The audio reaches the browser
    as an `audio` frame (sample rate and sentence), then binary 16-bit PCM cut on sample
    boundaries.
  - Only released deltas are spoken. With the output guard on, a withheld passage is never heard,
    and the refusal is spoken instead.
- **Barge-in.** `speech_start` while a turn is answering or speaking cancels it. The answer so far
  is stored (shielded, as for Stop in typed chat), and the browser gets `interrupted`. The browser
  stops playback as soon as `speech_start` arrives, and drops any audio still on the wire until the
  next sentence's header. The Stop button sends `{"type": "interrupt"}` for the same effect.
- **The browser** (`static/js/voice.js`, `voice_core.js`, `voice_worklet.js`):
  - The microphone opens with echo cancellation, noise suppression and auto gain. An AudioWorklet
    hands over about 40 ms blocks, which are averaged down to 16 kHz.
  - Sentences are scheduled back to back on the Web Audio clock.
  - With "Interrupt by talking" off, the microphone is not sent while an answer plays. That is for
    speakers whose sound gets past echo cancellation and would interrupt the answer itself.
  - **The orb** (`orbFrame` in `voice_core.js`, drawn on a canvas each animation frame).
    - It reads two levels: an `AnalyserNode` on the microphone, and one on the gain node that
      every spoken sentence plays through.
    - The level follows whoever is talking: you while hearing (and, more quietly, while
      listening), the model while speaking. It rises fast and falls slowly, so it pulses rather
      than flickers.
    - The hue says who it is: 212 for you, 272 for the model. The canvas eases toward it, so a
      change of speaker fades rather than jumps.
    - `flow` sets how fast the five cloud puffs orbit inside the sphere: a slow drift at rest,
      faster with the level and while thinking. The canvas clips to the (gently rippling) circle,
      paints a light-to-deep gradient, adds the puffs with `screen` blending, then shading and a
      highlight so it reads as a sphere.
    - With `prefers-reduced-motion`, the idle breathing, the rippling edge and the idle drift go,
      but the orb still grows, more gently, and its clouds move only with whoever is talking.
  - **The turns still land in the chat** under the stage (`chat.js` `answerTurn`). So writing
    mode is just: close the session (an answer in progress is kept as text, as Stop does),
    uncover the chat, and focus the composer.
    - Typed questions then take the ordinary path.
    - Going back to voice opens a new session on the same chat.
- **The voice picker** reads `GET /chat/voices`, which is 503 when voice mode is off.
  `GET /chat/chats/{id}` reports `voice_available`, and the microphone button shows only then.
- **nginx** forwards the WebSocket upgrade on the app's location (`gateway.conf`), as it already
  did for Grafana.

### In the app (`src/application/providers/speech/`)

A provider family on the web search pattern:
- `SpeechInterface`, with `LocalSpeechProvider` as its client: `health`, `voices`, `speak` (an
  async context that streams the PCM), and `transcribe` (an async context holding the `/stt`
  WebSocket, through `websockets`). A service that is down or still loading raises
  `SpeechUnavailableError`.
- `SpeechFactory` builds it from `SPEECH_PROVIDER`, and `ProviderCache.speech()` keeps one per
  process.
- `SPEECH_PROVIDER=""` leaves voice mode off and hides the microphone button.

## Settings

App (`env/.env.app`, `src/.env`):

| Setting | Does what |
| --- | --- |
| `SPEECH_PROVIDER` | `""` (off) or `local` |
| `SPEECH_URL` | `http://speech:8000` in Docker; `http://host.docker.internal:8090` for the host service |
| `SPEECH_TIMEOUT_S` | for each call to the service |
| `VOICE_CHAT_MODEL` | the model for voice turns; `""` uses the notebook's. A small one that fits the GPU beside Whisper (`local/gemma3:4b`) answers sooner |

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
| `SPEECH_DEFAULT_AR_VOICE` / `SPEECH_DEFAULT_EN_VOICE` | `tinyvoca-ar-assistant-f` / `piper-en-lessac` | each language's default voice |
| `SPEECH_ARABIC_WHISPER` | `auto` | `auto`: Arabic speech goes to the Arabic-dialectal Whisper once `make voice-arabic-model` has put it in the models folder; `off`: one model for both |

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
- `tests/providers/test_speech_provider.py`: the app's client against `httpx.MockTransport` and a
  local `websockets` server (audio up, events down, a service that is down), the factory and the
  provider cache.
- `tests/voice/`:
  - the sentence buffer (decimals, Arabic punctuation, short sentences, quotes) and typed-language
    detection
  - `VoiceSession` against a fake speech service: a final becomes a turn spoken sentence by
    sentence, language and voice choice, barge-in keeping the partial answer, a new utterance
    replacing a turn, guarded text never spoken, mute, a failed voice or answer not ending the
    conversation
  - the WebSocket against the real app: stored question and answer, PCM after each `audio` header,
    `VOICE_CHAT_MODEL` with thinking off, the spoken style in the prompt, Arabic typed questions,
    config, interrupt, voice off (4503), signed out, someone else's notebook, a foreign Origin
    (4403), `/chat/voices` and `voice_available`
- `tests/chatting/test_agentic_rag.py`: a spoken turn makes no planning call and asks for spoken
  prose; a typed one does not.
- `tests/frontend/voice_core.test.mjs`: resampling to 16 kHz, PCM decoding, the turn's event queue
  (including abort), the status line's states, and the orb (colour per side, following only the
  one talking, attack faster than release, breathing, reduced motion).
- `speech/try_service.py` streams a WAV to a running service at real-time pace and prints each
  event with its timing. The latency figures above come from it.

## Diagrams

[Voice conversation stories](../../software_engineering/1_user_stories/09_voice_conversation.png) ·
[a spoken turn and barge-in](../../software_engineering/3_sequence_diagrams/voice_turn.png) ·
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
- tiny-voca reads Arabic script only: an English word inside an Arabic sentence is skipped (a
  sentence that is mostly English goes to the English voice). oddadmix's
  `tiny-voca-arabic-code-switching` is the candidate for mixed sentences.
- The Arabic-dialectal Whisper adds ~1.6 GB on disk and ~0.8 GB of VRAM, and its conversion
  downloads 3.2 GB once. With `SPEECH_ARABIC_WHISPER=off`, or before `make voice-arabic-model`,
  one model answers both languages as before. On an 8 GB GPU that extra VRAM, beside the answer
  model and the image embedder, was enough to make Ollama run out of memory mid-answer.
- The answer model sets the pace. Speech adds about 0.5 s on the GPU (several seconds on the CPU),
  while a large model spilled out of the GPU can take far longer to write its first sentence: set
  `VOICE_CHAT_MODEL` to a small one. A guardrail judge on the same single Ollama slot delays the
  first released sentence too (`OLLAMA_NUM_PARALLEL`, or `GUARDRAIL_OUTPUT_MODEL`).
- Barge-in acts on any 0.25 s of speech, so a cough can cut an answer short. On laptop speakers,
  echo cancellation may not hide the answer from the microphone; use headphones or turn
  "Interrupt by talking" off.
- A picture or a `/memory` command is not a voice turn; it takes the typed path.
