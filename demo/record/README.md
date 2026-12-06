# Recording the walkthrough

`demo/walkthrough.mp4` and `demo/walkthrough.gif` are produced by a script that drives a real
browser through the running app, so the video can be made again whenever the UI changes.

```bash
uv sync --project evals --group demo                        # once: Playwright
uv run --project evals --group demo playwright install ffmpeg   # once: Playwright's video helper (2 MB)

uv run --project evals --group demo python demo/record/walkthrough.py   # record
uv run --project evals --group demo python demo/record/render.py        # cut, speed up, write mp4 + gif
```

It uses the system's Chrome (no browser download) and the system's `ffmpeg` for rendering. The
account is `DEMO_EMAIL` / `DEMO_PASSWORD` in `evals/.env`, signed up through the real form on the
first run. A fresh notebook is made each time.

| File | Does |
| --- | --- |
| `walkthrough.py` | the scenes, in order; writes `out/walkthrough.webm` and `out/timeline.json` |
| `render.py` | plays every "wait" stretch fast, then writes the mp4 and a palette-matched gif |
| `make_assets.py` | builds the small uploaded sources in `assets/` (run with the app's environment) |
| `links.json` | the sources added by link; empty a value to leave that one out |

## Scenes

Grouped into topics, each opened by a white title card with the topic's name in bold black
(drawn in the page like the captions, and kept at normal speed by `render.py`):

Account · notebook · sources (a PDF, a CSV, a spreadsheet, a PowerPoint deck, a picture, then links) ·
**Talk to your notebook**: a spoken question, its live transcript, the answer spoken while it is
written, then writing mode · **Answers you can check**: a PDF citation, a spreadsheet row, a slide,
an Arabic question · **Grounded in the web**: Auto and the engine in chat settings, the "Searching the
web" pill (held on screen, see `ask(hold=...)`), an answer citing web pages · **Multimedia**: pictures (the chart retrieved and cited, then a picture
attached) and a video moment · **Guardrails**: the switch, then a refusal · **Observability**:
Visualization, with each Grafana dashboard (FastAPI, RabbitMQ, PostgreSQL, host), Langfuse traces,
Flower tasks and RabbitMQ queues · **Agentic research** · **Memory and models** · **Studio** (mind
map, briefing report, data table, slide deck: its language picked, then three themes, flashcards, quiz) · **Theme and Arabic interface**.

Langfuse and RabbitMQ have sign-in pages of their own. Before the scenes, the recorder signs in to
both in a second, unrecorded page of the same browser, with `LANGFUSE_INIT_USER_*` and
`RABBITMQ_DEFAULT_*` read from `Docker/env/` (never printed), so their frames open on content.

- **The voice scene's question is a recording** (`assets/voice_question.wav`, made by
  `make_assets.py` with the speech service's Kokoro voice) played into Chrome's fake microphone
  (`--use-file-for-fake-audio-capture`). Everything after it is real: Whisper's transcript, the
  answer, the voice. The video has no sound, so the captions say what is heard.
  On an 8 GB GPU, start the speech service with one Whisper model
  (`SPEECH_ARABIC_WHISPER=off make voice`): with the Arabic-dialect model loaded too it holds
  ~2.1 GB, and Ollama runs out of memory answering the voice question (`CUDA error: out of
  memory`), so the scene is skipped. Let Whisper finish loading (`whisper ready` in its log)
  before recording; its first load takes up to two minutes.
- **The web search and guardrails scenes flip global settings on camera** and put them back
  through `PUT /chat/app-settings` when the scene ends, even if it fails.
- `--only pdf,studio` records a subset (the account scene always runs). `--no-links` skips the
  link sources, for a run without network. `--headed` shows the browser.
- **A scene that cannot be shown is skipped, with the reason printed and saved in the timeline.**
  Pictures need `MULTIMODAL_ENABLED`, voice needs `SPEECH_PROVIDER=local` and the speech service
  (`make voice`), web search needs `WEB_SEARCH_PROVIDER`, Visualization needs
  `VISUALIZATION_ENABLED`, traces need the `langfuse` profile. Nothing is staged.
- Captions are drawn in the page while recording, so they are part of the picture. Waiting is cut
  out completely by `render.py` -- a worker indexing, Studio generating, and everything between
  sending a question and the answer's first words (planning, retrieval, the model's thinking).
  The answer itself is kept, streaming in at normal speed.

`out/` is gitignored. Review the result before replacing the files in `demo/`:

```bash
uv run --project evals --group demo python demo/record/render.py --to demo/record/out/preview
```
