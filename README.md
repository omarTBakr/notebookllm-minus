# NotebookLLM⁻
<p align="center">
  <img src="demo/logo-animated.svg" alt="NotebookLLM-minus logo" width="460">
</p>


<div align="center">

[![LinkedIn](https://img.shields.io/badge/LinkedIn-0A66C2?style=for-the-badge&logo=linkedin&logoColor=white)](https://www.linkedin.com/in/omarrbakr/)[![Gmail](https://img.shields.io/badge/Email-EA4335?style=for-the-badge&logo=gmail&logoColor=white)](mailto:bakro0298@gmail.com)[![LeetCode](https://img.shields.io/badge/LeetCode-FFA116?style=for-the-badge&logo=leetcode&logoColor=black)](https://leetcode.com/u/omar_bakr/)[![Portfolio](https://img.shields.io/badge/Portfolio-333333?style=for-the-badge&logo=googlechrome&logoColor=white)](https://omartbakr.github.io/)

</div>

> **NotebookLLM-minus** — NotebookLM, minus the parts that aren't built yet.

**▶ [Watch the walkthrough](demo/walkthrough.gif)** ([full-quality video](demo/walkthrough.mp4)) — a spoken
conversation with a notebook, cited answers that open the exact page, row, slide or moment, answers grounded in the
web, pictures and video as sources, the guardrails switch, the observability dashboards inside the app, and Studio's
mind map, briefing report, data table, slide deck, infographic, flashcards and quiz. ([Jump to the demo](#demo))

Add documents or links (PDF, Word, PowerPoint, epub, spreadsheets, pictures, articles, YouTube videos, public
Google Sheets), ask questions by typing or by talking, and get answers grounded in *those* sources — and, if you
want, the web — with citations back to the page or moment they came from. A small, deliberately readable RAG backend on **FastAPI**,
with a web UI in English and Arabic.

Every backend is swappable from `.env` — chat model, embedding model, document store, vector
store — and the whole stack runs **offline against a local Ollama** if you want it to. Models
are discovered from what is actually installed and reachable, never pinned in code.

**[Documentation](docs/README.md)**: one page per feature · **[Diagrams](software_engineering/README.md)** ·
[Demo](#demo) · [Quickstart](#quickstart) · [Features](#features) · [Configuration](#configuration) ·
[Architecture](#architecture) · [Evaluation and load testing](#evaluation-and-load-testing) ·
[Development](#development)

## Demo

![End-to-end walkthrough in the light theme, in topics separated by white title cards: a PDF, spreadsheets, a PowerPoint deck, a picture and links added as sources; a spoken question transcribed live and answered aloud, then writing mode; cited answers from a PDF page, a spreadsheet row, a slide and an Arabic article; web search set to Auto in chat settings, a "Searching the web" pill while the model searches, and an answer citing web pages; a chart retrieved and cited, a picture attached to a question, a video cited at the moment it is spoken; the guardrails switch and a prompt-injection request refused; the Visualization view with each Grafana dashboard, Langfuse traces, Flower tasks and RabbitMQ queues; a multi-part question researched part by part; /memory and the model picker; a mind map, briefing report, data table, a designed slide deck in the language picked for it, enlarged and repainted in three themes, an infographic poster made while the app's logo blinks, scrolled and repainted in the same themes, flashcards and a quiz; the dark theme and the Arabic right-to-left interface](demo/walkthrough.gif)

Recorded end to end against the running stack (chat model `gemma4:e4b` on local Ollama), in the light theme, with
small sources only. All waiting is cut out — indexing, Studio generating, and everything between sending a question
and its first words — while each answer is kept streaming in at normal speed. A white title card opens each topic:

1. **Talk to your notebook** — a spoken question is transcribed live by Whisper, the answer is spoken a sentence at a
   time while it is written (Kokoro), and writing mode shows the spoken turns already in the chat. The video has no
   sound, so captions say what is heard.
2. **Answers you can check** — a PDF citation opens the page with the passage highlighted; a spreadsheet answer cites
   `team.csv · row N`; an answer from a PowerPoint deck cites its slide; an Arabic question gets an Arabic answer
   citing the Arabic article.
3. **Grounded in the web**: web search is set to Auto in chat settings (self-hosted SearXNG). Asked to search the web,
   the model searches, and the answer shows "Searching the web for …". The pill then says how many pages it read, and
   the answer cites them as links next to the notebook's passages.
4. **Multimedia** — a picture is a source of its own; asked which quarter earned most, the answer cites the chart
   (the uploaded picture and the figure on page 2 of the PDF); a picture attached to a question is read; a video
   answer opens the player at the moment it is spoken.
5. **Guardrails** — one switch in chat settings, for everyone; a prompt-injection request for a phishing email is
   stopped by the guard model before the answer model sees it.
6. **Observability** — the Visualization button opens Grafana (FastAPI, RabbitMQ, PostgreSQL and host dashboards),
   Langfuse traces of this notebook's answers, Flower's task history and RabbitMQ's queues, inside the app.
7. **Agentic research** — a two-part question is planned, researched part by part and combined.
8. **Memory and models** — `/memory` stores a preference used in later answers; each notebook picks its own models.
9. **Studio** — a mind map, a briefing report, a data table, a slide deck (its language picked, then enlarged and shown in its three themes), an infographic poster (its language picked, the app's logo blinking while it is made, then scrolled and shown in the same themes), flashcards and a quiz, each item traceable to its source.
10. **Theme and Arabic interface** — the dark theme, and Arabic with a right-to-left layout.

A reader's path through it — what [the architecture page](docs/architecture.md) breaks into requests,
queues and prompts:

```mermaid
flowchart TD
    reader(["Reader"])
    upload["Add a source: upload a PDF, Word, PowerPoint, epub, HTML,<br/>txt, markdown, CSV, XLSX or a picture,<br/>or paste a link — PDF, article, YouTube, Google Sheet"]
    index["Indexed: chunked and embedded —<br/>Arabic repaired if its text layer is broken"]
    ask["Ask a question — typed, or spoken in Arabic or English"]
    answer["Grounded answer, citing the exact page,<br/>passage or video moment"]
    cite["Click the citation"]
    open["Source opens there — page, passage or<br/>video moment — highlighted"]
    web["Optionally ground it in the web<br/>(SearXNG or Tavily), cited as links"]
    spoken["Spoken back a sentence at a time,<br/>when asked aloud"]
    studio["Generate a Studio set"]
    cards["Mind map, briefing report, data table,<br/>slide deck, infographic, flashcards or a quiz, from the same chunks"]
    memory["Type /memory I prefer short answers"]
    remember["Folded into every answer after"]

    reader --> upload --> index
    index --> ask --> answer --> cite --> open
    web -.-> answer
    answer -.-> spoken
    index --> studio --> cards
    reader --> memory --> remember --> answer
```

## Quickstart

```bash
cd Docker
cp -r env.example env           # per-service env files; fill in the REPLACE_ME values
docker compose up -d --build    # postgres profile: app, pgvector, nginx, prometheus, grafana
```

Then configure the app itself and run it:

```bash
cd src
cp .env.example .env            # every setting is documented in there
uv sync
uv run uvicorn main:app --reload
```

- UI and API: <http://localhost:8000> (`:8081` through nginx)
- Dashboards, traces, tasks and queues: the **Visualization** button in the app's top bar
- Directly: Grafana <http://localhost:3000/grafana/> · Flower <http://localhost:5555/flower/> ·
  RabbitMQ <http://localhost:15672/rabbitmq/> · Prometheus <http://localhost:9090> · Langfuse <http://localhost:3001>

Compose needs no `--env-file` flags. Mongo and Qdrant sit behind `--profile mongo`, Langfuse
behind `--profile langfuse`. More in [deployment](docs/features/15_deployment.md).

## Features

| Feature | In one line | Details |
| --- | --- | --- |
| Accounts | Email and password sign-in; every request answers only for the signed-in user's data | [01](docs/features/01_accounts_and_isolation.md) |
| Notebooks and sources | PDF, Word, PowerPoint, epub, HTML, txt, markdown, CSV, XLSX, pictures, and links (PDF, article, YouTube, public Google Sheet); English and Arabic UI | [02](docs/features/02_notebooks_sources_and_ui.md) |
| Ingestion | Four queue-joined stages on Celery workers; resumable, idempotent, every run recorded | [03](docs/features/03_ingestion_pipeline.md) |
| OCR and Arabic repair | A model repairs damaged Arabic text layers; scanned pages are OCR'd; highlights survive | [04](docs/features/04_ocr_and_arabic_correction.md) |
| Chunking and citations | Citations open the exact page, passage, row or video moment, highlighted | [05](docs/features/05_chunking_and_citations.md) |
| Storage | Postgres + pgvector or MongoDB + Qdrant behind one set of repository interfaces | [06](docs/features/06_embeddings_and_vector_stores.md) |
| Models and providers | Seven chat and six embedding backends; a per-notebook picker built from what actually answers | [07](docs/features/07_models_and_providers.md) |
| Grounded chat | Every question is planned; a complex one is researched part by part, then combined; the answer's language is named in the request | [08](docs/features/08_agentic_rag.md) |
| Hybrid search | By meaning and by words (BM25) together, in English and Arabic, on both databases | [06](docs/features/06_embeddings_and_vector_stores.md) |
| Reranking | A multilingual cross-encoder keeps the best passages; without it (or if it fails), passages keep their vector order and pictures follow | [09](docs/features/09_reranking.md) |
| Guardrails | A guard model checks the question and the streamed answer, micro-batched on Celery; one switch in chat settings turns them on or off for everyone | [10](docs/features/10_guardrails.md) |
| Memory | `/memory …` stores a fact about the user, folded into every later answer | [11](docs/features/11_memory.md) |
| Studio | Mind map, flashcards, quiz, briefing report, data table and designed slide decks (in English or Arabic, whatever the sources are in; themes, layouts, figures from the sources; judged against a blueprint and edited before you see them; presentable full screen and downloadable as a matching `.pptx`), and an infographic poster (stats, charts measured from the sources' numbers, timelines, steps and comparisons, downloadable as `.png` or `.svg`) from the notebook's own chunks, each item traceable | [12](docs/features/12_studio.md) |
| Observability | Langfuse traces, Prometheus, Grafana, Flower, structured logs; all opened inside the app from one Visualization button | [13](docs/features/13_observability.md) |
| Pictures as sources | Figures and uploaded pictures are captioned, embedded and cited; figures travel with their text; a vision model also sees the PDF pages its passages came from | [14](docs/features/14_multimodal_retrieval.md) |
| Deployment | Docker Compose; `main` deploys when the suite is green | [15](docs/features/15_deployment.md) |
| Tests and code quality | A suite that needs no network, model or database; Black and Ruff on commit | [16](docs/features/16_tests_and_code_quality.md) |
| Evaluation and load | Public benchmarks and Ragas score the running system's search and answers; Locust loads it with concurrent users | [17](docs/features/17_evaluation_and_load_testing.md) |
| Web-search grounding | Web search as a tool: on Auto the model searches when a question needs it (Off / Auto / Always), shows "Searching the web…" while it does, and cites the pages (self-hosted SearXNG or Tavily) as links | [18](docs/features/18_web_search_grounding.md) |
| Voice conversation | Talk to a notebook in Arabic or English and hear the answer while it is written; barge-in, a model and voice picker, all local (Whisper with an Arabic-dialect model, tiny-voca, Piper, Kokoro) | [19](docs/features/19_voice_conversation.md) |
| Kubernetes | Several copies on a local cluster, scaling by CPU and queue length, updates without downtime; load-tested with up to 600 simulated users | [20](docs/features/20_kubernetes.md) |

**Not yet:** private Google Sheets, and the video tile in Studio. Each has a placeholder in [docs/roadmap](docs/roadmap/README.md).

## Releases

What each release added, newest first. The full notes (fixes, upgrade steps, known limits) are on each release's page.

| Release | Date | Highlights |
| --- | --- | --- |
| [V12.0](https://github.com/omarTBakr/notebookllm-minus/releases/tag/notebookllm-minus-V12.0) | 2026-12-27 | Many searches or sign-ins at once no longer freeze the app; runs as several copies on a local Kubernetes cluster that scales by itself; load-tested with up to 600 simulated users; Claude Haiku 5.5 measured beside Gemma 4. |
| [V11.0](https://github.com/omarTBakr/notebookllm-minus/releases/tag/notebookllm-minus-V11.0) | 2026-12-26 | Hybrid search (by meaning and by words, in English and Arabic); a vision model sees the PDF pages it answers from; measured on 985 questions of two public benchmarks; a PDF full of pictures no longer stops half-way. |
| [V10.0](https://github.com/omarTBakr/notebookllm-minus/releases/tag/notebookllm-minus-V10.0) | 2026-12-07 | Studio infographic (a tall poster in the deck's themes, `.png` and `.svg` downloads); each document's digest made once at ingest, so every Studio tile reads key points instead of every chunk; the app's logo blinks wherever something is still working. |
| [V9.0](https://github.com/omarTBakr/notebookllm-minus/releases/tag/notebookllm-minus-V9.0) | 2026-12-06 | Pick the slide deck's language (English or Arabic, whatever the sources are in); the deck's critic judges against a 14-rule blueprint, with code measuring the rules it can. |
| [V8.0](https://github.com/omarTBakr/notebookllm-minus/releases/tag/notebookllm-minus-V8.0) | 2026-12-06 | Studio slide deck: real 16:9 slides in three themes, nine layouts, figures from your own documents, a `.pptx` download that matches the screen, and a critic whose edits code checks before applying. |
| [V7.1](https://github.com/omarTBakr/notebookllm-minus/releases/tag/notebookllm-minus-V7.1) | 2026-12-05 | Web search becomes a tool the model decides to use: Off / Auto / Always per notebook, with a "Searching the web for …" pill. |
| [V7.0](https://github.com/omarTBakr/notebookllm-minus/releases/tag/notebookllm-minus-V7.0) | 2026-12-04 | A new end-to-end walkthrough video; answers name their language, so an Arabic question after English turns is answered in Arabic. |
| [V6.0](https://github.com/omarTBakr/notebookllm-minus/releases/tag/notebookllm-minus-V6.0) | 2026-12-04 | Talk to a notebook in Arabic and English (local Whisper and Piper/Kokoro voices); answers grounded in the web (SearXNG or Tavily); Studio reports and data tables; Word, PowerPoint, epub and HTML sources. |
| [V5.0](https://github.com/omarTBakr/notebookllm-minus/releases/tag/notebookllm-minus-V5.0) | 2026-11-12 | Accounts with per-user isolation, agentic answering (plan, research part by part, combine), reranking, guardrails, Langfuse tracing, searchable and citable pictures, Ragas evaluation and Locust load tests. |
| [V4.0](https://github.com/omarTBakr/notebookllm-minus/releases/tag/notebookllm-minus-V4.0) | 2026-10-03 | Links as sources (online PDFs, articles, YouTube, Google Sheets), spreadsheets row by row, Studio (mind map, flashcards, quiz), OpenRouter, and a three-tier code layout. |
| [V3.0](https://github.com/omarTBakr/notebookllm-minus/releases/tag/notebookllm-minus-V3.0) | 2026-09-04 | Ingestion moves to Celery workers with a progress bar, recorded task runs, a sweep for abandoned runs, Flower, and one copy of a document per notebook. |
| [V2.0](https://github.com/omarTBakr/notebookllm-minus/releases/tag/notebookllm-minus-V2.0) | 2026-08-25 | PostgreSQL + pgvector as a first-class backend with Alembic migrations; uploads no longer freeze the app; sentence-aware chunking. |
| [V1.0](https://github.com/omarTBakr/notebookllm-minus/releases/tag/notebookllm-minus-V1.0) | 2026-08-22 | The RAG core: upload, ask, get cited answers; local-first with Ollama and swappable providers; a bilingual web UI; live reasoning and streaming. |

## Configuration

`src/.env.example` documents every setting next to the values it accepts; a wrong value fails at
startup with the full list. The ones to set on day one:

| Setting | Does what |
| --- | --- |
| `DOCUMENT_DB_BACKEND` | `postgres` (+ pgvector, one service) or `mongo` (+ Qdrant) |
| `GENERATION_BACKEND` / `GENERATION_MODEL_ID` | the default chat model: `ollama`, `nvidia`, `openrouter`, `anthropic`, `openai`, `google`, `cohere` |
| `EMBEDDING_BACKEND` / `EMBEDDING_MODEL_ID` / `EMBEDDING_MODEL_SIZE` | the default embedder; the size **must match the model** |
| `OLLAMA_HOST` / `OLLAMA_PORT` | where `ollama serve` is listening |
| `<VENDOR>_API_KEY` | only for a backend you selected; a blank one stops the app at startup |
| `POSTPROCESS_ENABLED` / `POSTPROCESS_MODEL_ID` | repair extraction damage with a model at ingest |
| `RERANKER_ENABLED` | rerank retrieved passages with the `reranker` container |
| `GUARDRAILS_ENABLED` | check questions and answers with a guard model (the starting value; the switch in chat settings wins once used) |
| `MULTIMODAL_ENABLED` | pictures as sources; needs Ollama 0.40+ and `embeddinggemma-2:440m-q8_0-text-vision` |
| `LANGFUSE_ENABLED` | one trace per answer, and versioned prompts |
| `WEB_SEARCH_PROVIDER` / `TAVILY_API_KEY` | web-search grounding: `searxng` (the self-hosted `searxng` service) or `tavily` |
| `SPEECH_PROVIDER` / `SPEECH_URL` | voice mode: `local` and the speech service's address (`make voice` runs it on the host GPU) |

Each feature page lists the settings that belong to it.

## Architecture

Three tiers, each talking only to the one below it: `presentation/` (HTTP and the UI),
`application/` (services, providers, Celery jobs) and `data/` (repositories), plus `shared/` for
settings, enums and exceptions. Nothing above `application/providers/` or `data/repositories/`
names a vendor, which is what makes every backend swappable from `.env`.

- [Architecture, project structure and the API table](docs/architecture.md)
- Whole-system [sequence diagram](software_engineering/3_sequence_diagrams/system_overview.png)
  and [class diagram](software_engineering/4_class_diagrams/system_overview.png)
- [How a document is ingested](docs/features/03_ingestion_pipeline.md) ·
  [how a question is answered](docs/features/08_agentic_rag.md)

## Evaluation and load testing

These tools test the **running system** from the outside, over HTTP. They live in
[`evals/`](evals/README.md) with an environment of their own. Full write-up:
[evaluation and load testing](docs/features/17_evaluation_and_load_testing.md).

```bash
cp evals/.env.example evals/.env && uv sync --project evals
uv run --project evals python evals/retrieval_eval.py mmlongbench                     # search
uv run --project evals python evals/answer_eval.py ask mmlongbench --model local/gemma4:e4b    # answers
uv run --project evals python evals/ragas_eval.py                                    # a quick check
uv run --project evals locust -f evals/locustfile.py --host http://localhost:8081    # load
```

**Answers on public benchmarks.** 985 questions the app was never tuned on, answered once by
`gemma4:e4b` on one 8 GB laptop GPU and once by Claude Haiku 5.5 through its API, 2026-12-26
(judge `qwen3.5:9b`, a sample of its verdicts checked by hand):

| Benchmark | Questions | Gemma 4, local | Claude Haiku 5.5 |
| --- | --- | --- | --- |
| [MMLongBench-Doc](https://github.com/mayubo2333/MMLongBench-Doc): long PDFs with charts and tables | 835 | 38.7% (F1 32.3%) | **50.4%** (F1 47.1%) |
| of those, the PDF does not have the answer, and the app says so | 180 | **80.0%** | 68.3% |
| [FinanceBench](https://github.com/patronus-ai/financebench): company filings, many calculations | 150 | 38.0% | **61.3%** |

These are hard benchmarks: the MMLongBench-Doc paper reports an F1 of 44.9% for GPT-4o and 30.5% for
GPT-4V, under somewhat different conditions. The main weakness is answering "not found" when the
answer is there: 36% with Gemma 4, 15% with Haiku. Haiku's 985 answers cost about $1.50. [The full results](docs/features/17_evaluation_and_load_testing.md#results-2026-12-26-v110)
have the breakdown, the search scores and what each change was worth.

**Search on the same benchmarks**, checked against the pages people marked: a right page is among the
first five passages for 81% of the MMLongBench-Doc questions, 47% of FinanceBench and 98% of the
Arabic [MIRACL](https://huggingface.co/datasets/miracl/miracl) questions (200).

[Ragas](docs/features/17_evaluation_and_load_testing.md#answer-quality-ragas) also scores a small
sample dataset (12 questions), as a quick check that the whole loop works.

**Load with [Locust](docs/features/17_evaluation_and_load_testing.md#load-locust).** Simulated
signed-in users browse, search, ask and upload; tasks are tagged so cheap and expensive paths can
be loaded apart. On the local compose stack, 2026-12-26:

| Run | Requests | Failures | Median | 95th percentile |
| --- | --- | --- | --- | --- |
| Browse and search, 8 users, 45 s | 250 | 0 | 8 ms | 37 ms |
| Full streamed answers from a short document, 2 users, 75 s | 20 | 0 | 4.4 s | 6.3 s |

A small sample on one machine: a number to compare the next run against, not a limit.

**Heavier load, on a local [Kubernetes](docs/features/20_kubernetes.md) cluster**, one laptop, 2026-12-27.
Guardrails, picture search and ingest summaries were off:

| Test | One copy | Scaled out |
| --- | --- | --- |
| 600 people browsing | 212 requests/s, typical wait 1 s | **about 420 requests/s, 0.01 s** (4 copies) |
| 300 people browsing and searching | typical search 2.1–2.4 s | **0.33–0.38 s** (2 to 3 copies, automatic) |
| 20 PDFs uploaded at once, all searchable | 182–190 s | **100–111 s** (1 to 3 readers, automatic) |
| 8 people asking Gemma 4 | 24–26 s an answer | 24–29 s: no gain, one GPU writes every answer |

Updating the app with 200 people on it failed no request. The same tests found two freezes in the app,
now fixed; [the full results](docs/features/20_kubernetes.md#results-2026-12-27) include those.

## Development

Every build, run and test command is a make target (`make` lists them):

```bash
make install        # the uv environments: app, speech service, evals
make check          # Black and Ruff, then the app, speech-service and frontend suites
make build          # every Docker image;  make build-app  for the app alone
make up             # start the stack;     make up-app     to recreate the app after a change
make voice          # the speech service on the host GPU, for voice mode
git config core.hooksPath .githooks     # Black and Ruff on commit, once per checkout
```

Machine-specific settings (compose project name, ports another stack holds) go in a gitignored
`Makefile.local`.

More in [tests and code quality](docs/features/16_tests_and_code_quality.md).
