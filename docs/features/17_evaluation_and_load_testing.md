# Evaluation and load testing

## What it does

Tests the **running system** from the outside, end to end. Two public benchmarks score its search
and its written answers on 985 questions it was never tuned on. Ragas scores how good the answers
are: whether they are supported by the passages they cite, whether retrieval found what was
needed, whether they match a reference answer. Locust loads the system with many signed-in users
at once and reports throughput, latency percentiles and failures.

The unit suite ([tests and code quality](16_tests_and_code_quality.md)) runs on fakes and proves
the code does what it says. These tools prove the deployed stack, with its real models, stores and
workers, does what a user needs.

## How it works

Everything is under [`evals/`](../../evals/README.md), a small uv project with its own
environment, so the application's dependencies and image do not carry Ragas or Locust.

| File | Holds |
| --- | --- |
| `evals/notebook_client.py` | a plain HTTP client: sign in, make a notebook, upload, wait for indexing, ask and read the event stream, read a cited passage back |
| `evals/fetch_datasets.py` | downloads the public datasets; nothing from them is committed |
| `evals/retrieval_eval.py` | scores search alone against the pages people marked; no judge |
| `evals/answer_eval.py` / `evals/grading.py` | asks, grades and reports the written answers; MMLongBench's scoring rules |
| `evals/picture_check.py` | whether a model really reads the page pictures it is sent |
| `evals/compose.eval.yml` / `evals/reranker-gpu.sh` | the stack's settings for a run, and the reranker on the graphics card |
| `evals/ragas_eval.py` | the Ragas run and its report |
| `evals/locustfile.py` | the simulated user and its tagged tasks |
| `evals/datasets/sample/` | an invented handbook and twelve questions with reference answers |

### Search and answers on public datasets

| Dataset | Asks about | Used for | Licence |
| --- | --- | --- | --- |
| [MMLongBench-Doc](https://github.com/mayubo2333/MMLongBench-Doc) | 135 long PDFs: reports, papers, slides, brochures; text, tables, charts and figures; about a fifth have no answer in the PDF | search, answers | CC BY-NC 4.0 |
| [FinanceBench](https://github.com/patronus-ai/financebench) (open sample) | 84 company filings, 150 questions, many needing a calculation | search, answers | CC BY-NC 4.0 |
| [MIRACL](https://huggingface.co/datasets/miracl/miracl) Arabic (dev) | 300 Arabic questions over Wikipedia passages people judged | search | Apache 2.0 |

- **Tuning and test documents are kept apart.** Every choice was made on 27 of the MMLongBench PDFs
  (237 questions) and 100 of the Arabic questions. The other 108 PDFs, FinanceBench and the other
  200 Arabic questions were left for the final run, made once.
- **Ten questions are left out.** MMLongBench publishes the same file twice, a marketing deck also
  under the name of a chapter on emission sources, so those ten ask about a document that is not
  there. They were removed before any test question was asked. That leaves 835.
- **Search needs no judge**: a search is right when it returns text from a page people marked.
- **Answers** are scored the way each benchmark does it. For MMLongBench a judge model extracts the
  short answer and the benchmark's own rules compare it; for FinanceBench the judge says correct,
  wrong or refused. The judge is `qwen3.5:9b`, never the model that wrote the answer.
- Each question is asked as the first one in its notebook (`use_history: false`), and an MMLongBench
  question is limited to the PDF it names (`asset_ids`).

### Answer quality (Ragas)

`ragas_eval.py` signs in, makes a notebook, uploads the dataset's documents, waits for the
workers, and asks each question through `POST /chat/chats/{id}/message`, the same stream the
browser reads. A citation carries where a passage is, not its text, so the passages are read
back through `/locate`, as the viewer does on a click. A judge model then scores each record.

| Metric | Asks | Points at |
| --- | --- | --- |
| `faithfulness` | is every claim supported by the cited passages? | the answer model and prompt |
| `answer_relevancy` | does the answer address the question? | the answer model and planner |
| `context_precision` | are useful passages ranked above useless ones? | the reranker |
| `context_recall` | do the passages hold what the reference needs? | chunking, the embedder, `top_k` |
| `factual_correctness` | same facts as the reference? | the whole chain |

Each metric runs over the records it applies to: one that needs a reference skips lines without
one, and a question with no answer or no passages is counted as unanswered, not scored as zero.
`--min METRIC=SCORE` exits 1 when a mean is below it.

The judge is a local Ollama model or any OpenAI-compatible API. **Scores from different judges
are not comparable**; keep one for a series of runs.

### Load (Locust)

One user class, `NotebookUser`: it signs in once, then mostly reads and sometimes asks.

| Tag | Does | Loads |
| --- | --- | --- |
| `browse` | open a notebook, list sources and messages, poll ingest progress | the API, auth, the database |
| `search` | `POST /nlp/index/search` | the embedder and the vector store |
| `ask` | a full streamed answer | planner, retrieval, reranker, the chat model |
| `ingest` | upload a small unique note | the Celery ingest pipeline |

Locust times a request when its response starts, which for a stream is the headers. So an answer
is reported as three rows: `stream opened`, `answer: first token` and `answer: complete`.

## Running it

```bash
cp evals/.env.example evals/.env && uv sync --project evals

uv run --project evals python evals/fetch_datasets.py
uv run --project evals python evals/retrieval_eval.py mmlongbench --split test
for step in ask grade report; do
  uv run --project evals python evals/answer_eval.py $step mmlongbench --split test --model local/gemma4:e4b
done

uv run --project evals python evals/ragas_eval.py --min faithfulness=0.8

uv run --project evals locust -f evals/locustfile.py --host http://localhost:8081 \
    --headless --users 20 --spawn-rate 2 --run-time 3m --tags browse search \
    --csv evals/reports/load --html evals/reports/load.html
```

## Settings

In `evals/.env`, not the application's settings.

| Setting | Does what |
| --- | --- |
| `EVAL_BASE_URL` | the running stack (`http://localhost:8081` through nginx) |
| `EVAL_EMAIL` / `EVAL_PASSWORD` | a test account, signed up on first use |
| `RAGAS_JUDGE_BACKEND` / `RAGAS_JUDGE_MODEL` / `RAGAS_EMBED_MODEL` | `ollama` or `openai`, and the judge's chat and embedding models |
| `RAGAS_JUDGE_BASE_URL` / `RAGAS_JUDGE_API_KEY` | where the judge is, and its key for a hosted one |
| `LOAD_CHAT_ID` | a notebook every simulated user shares; empty = each makes its own |

## Tests

`tests/domain/test_answer_grading.py` covers the scoring rules, and `tests/retrieval/` runs the real
search code over a small invented corpus on every push (`.github/workflows/search-check.yml`).
`tests/evals/test_eval_tooling.py` covers the pure parts: stream parsing, the questions file,
thresholds and means. The tools themselves need a live stack and are not part of the suite.

## Diagrams

[Evaluation and load](../../software_engineering/3_sequence_diagrams/evaluation_and_load.png)

## Results, 2026-12-26 (V11.0)

One final run per answer model on the test questions, on one laptop (RTX, 8 GB): `gemma4:e4b` on
local Ollama, then `claude-haiku-5-5` through Anthropic's API. Everything else was the same:
`bge-m3` embeddings, hybrid search, reranker, planning on, 5 passages and up to 5 page pictures per answer, guardrails off, four questions at a time, reranker on the graphics card.

### Answers

| MMLongBench-Doc, 835 questions, 108 PDFs | Gemma 4, local | Claude Haiku 5.5 |
| --- | --- | --- |
| Right overall | 38.7% (95% range 35 to 42%) | **50.4%** (47 to 54%) |
| Right when the PDF has the answer (655) | 27.3% | **45.5%** |
| Correctly says the PDF does not have it (180) | **80.0%** | 68.3% |
| Wrongly says the PDF does not have it | 36.3% | **15.4%** |
| F1, the benchmark's own score | 32.3% | **47.1%** |
| Median time per answer | 13.2 s | **10.2 s** |

| Evidence | Chart | Figure | Table | Text | Layout |
| --- | --- | --- | --- | --- | --- |
| Questions | 145 | 230 | 169 | 235 | 83 |
| Right, Gemma 4 | 19.1% | 25.8% | 27.6% | 29.0% | 18.5% |
| Right, Haiku 5.5 | **47.8%** | **39.5%** | **53.0%** | **43.7%** | **34.5%** |

| FinanceBench, 150 questions, 84 filings | Gemma 4, local | Claude Haiku 5.5 |
| --- | --- | --- |
| Correct | 38.0% (95% range 31 to 46%) | **61.3%** (53 to 69%) |
| Median time per answer | 19.3 s | **10.6 s** |

How to read them:

- **Haiku 5.5 is clearly better on both**: by 11.8 points on MMLongBench-Doc (95% range 8 to 15) and
  23.3 on FinanceBench (15 to 31), compared question by question. It gains most on charts and tables.
- **Gemma 4 is more careful** when the PDF has no answer, costs nothing, and keeps the documents on
  the machine. Haiku's 985 answers cost about $1.50 (9.2 million tokens in, 1.2 million out).
- **They are hard benchmarks, and these are modest scores.** The MMLongBench-Doc paper reports an F1
  of 44.9% for GPT-4o and 30.5% for GPT-4V. That is a rough comparison: those models were shown the
  pages directly, another model extracted the answers, and all of the benchmark's questions were used.
- **The biggest weakness is saying "not found" when the answer is there**, for about a third of the
  questions with Gemma 4 and 15% with Haiku. On FinanceBench Gemma 4 often reports that a
  ratio "is not in the documents" instead of working it out from the balance sheet.
- **Gemma 4's scores held up on unseen PDFs**: 37.0% on the tuning questions, 38.7% on the test ones.
- **The judge was checked by hand**, against a careful reading. For Gemma 4, 48 of 50 MMLongBench
  verdicts and 28 of 30 FinanceBench verdicts agreed; for Haiku, 34 of 35 and 13 of 15. The
  benchmark's strict text matching also failed 6 of Haiku's 35 answers that a person would accept,
  so its MMLongBench score is probably a little low.
- **FinanceBench is reported only as correct or not.** The judge often calls an answer that says "the
  documents do not say" wrong instead of not found, for both models, so that split is not reliable.
- **No open model larger than Gemma 4 was measured.** A run with NVIDIA's `nemotron-3.5-super-vl-120b-a12b` stopped at
  the free limit after 198 questions, while NVIDIA was also refusing pictures. It is not reported.

### What each change was worth (tuning questions)

| Setup, 237 questions | Right overall | Answerable | Correct "not found" | Median |
| --- | --- | --- | --- | --- |
| 5 passages, text only | 35.2% | 24.7% | 85.4% | 10.8 s |
| 12 passages, text only | 36.9% | 27.8% | 80.5% | 14.6 s |
| **5 passages + page pictures (the default)** | **37.0%** | **27.9%** | 80.5% | 13.9 s |
| the same, with a long "read every picture" prompt and page numbers printed on them | 35.8% | 26.5% | 80.5% | 13.4 s |
| page pictures, planning off | 38.7% | 31.0% | 75.6% | 9.1 s |

These gaps are small enough to be chance. Page pictures are kept because charts and tables need
them; planning is kept because it makes follow-up and multi-part questions work, which these
single questions do not test.

### Search

Share of questions with a right page among the first 5 passages (hit@5), on the test questions. The
last column is what an answer uses.

| Dataset | Questions | By meaning | Hybrid | By meaning + reranker | **Hybrid + reranker** |
| --- | --- | --- | --- | --- | --- |
| MMLongBench-Doc | 652 | 76.5% | 79.6% | 79.9% | **81.3%** |
| FinanceBench | 150 | 37.3% | 36.0% | 45.3% | **47.3%** |
| MIRACL Arabic | 200 | 96.0% | 96.0% | 98.0% | **98.0%** |

- **With `bge-m3`, keyword search adds little on these questions**: one or two points with the
  reranker, which could be chance, and nothing in Arabic. Without a reranker it even lowers the
  order of the Arabic results (MRR 0.84 against 0.91). It is on because it costs a few
  milliseconds and helps where embeddings are weak: with `nomic-embed-text`, hit@5 on the Arabic
  tuning questions went from 35% to 68%, and with the reranker from 50% to 98%.
- **The reranker is worth more**, most of all on FinanceBench.
- **FinanceBench is hard to search**: a question looks through every filing of its company and has
  to find the right year. For more than half of them, no right page is among the five passages an
  answer uses, which caps the answers.
- Median time per search, reranker on the graphics card: 0.26 s, or 0.06 s without the reranker.

### Load

On the local compose stack, one short document, guardrails off, reranker on the CPU:

| Run | Requests | Failures | Median | 95th percentile |
| --- | --- | --- | --- | --- |
| `browse` + `search`, 8 users, 45 s | 250 | 0 | 8 ms | 37 ms |
| `search` alone, within that run | 30 | 0 | 23 ms | 130 ms |
| `ask`, 2 users, 75 s: first token | 20 | 0 | 3.9 s | 5.0 s |
| `ask`, 2 users, 75 s: answer complete | 20 | 0 | 4.4 s | 6.3 s |

These answers come from a short text file, with no page pictures. On long PDFs an answer takes about
13 s (above).

Up to 600 users, on Kubernetes with 1 to 4 copies of the app: [Kubernetes and load](20_kubernetes.md#results-2026-12-27).

## First measurements

Measured on 2026-11-12 against the local compose stack, as a first baseline. Small sample; read
them as "the loop works", not as a benchmark.

**Ragas**, sample dataset, judge `llama3.1:8b` with `nomic-embed-text` on local Ollama. All
twelve questions were answered with cited passages, and all twelve were scored on every metric.

| Metric | Mean |
| --- | --- |
| `faithfulness` | 0.944 |
| `answer_relevancy` | 0.903 |
| `context_precision` | 0.968 |
| `context_recall` | 0.931 |
| `factual_correctness` | 0.832 |

Ingesting the document took 115 s from upload to answerable. A question took 13 s on average.

**Locust**

| Run | Requests | Failures | Median | 95th percentile |
| --- | --- | --- | --- | --- |
| `browse` + `search`, 8 users, 45 s | 203 | 0 | 9 ms | 59 ms |
| `search` alone, within that run | 29 | 0 | 20 ms | 30 ms |
| `ask`, 2 users, 75 s: answer complete | 7 | 0 | 13 s | 22 s |

**The first token arrived with the last** in these runs. In both tools the time to the first piece
of answer text equalled the time to the end of the answer, to within a few hundredths of a
second. The cause was the output guardrail: every answer was shorter than one 400-character
passage, so it was judged and released only after the model had finished. The guard was changed
in 2026-12 to use a shorter first passage and to release each verdict as soon as it is back.

A live probe after that change (three questions, gemma4 on one local Ollama) still measured first
token about equal to total on a short answer: 153 s and 153 s. Ollama ran one slot, so each
verdict waited behind the answer it was judging, and it reloaded the model between the answer's
context size and the judge's. The judge now asks for the answer model's context. Text appearing
before the end on one GPU also needs `OLLAMA_NUM_PARALLEL` of 2 or more, or a separate small
guard model; see [guardrails](10_guardrails.md).

## Known limits

- `ragas` 0.4 imports a module `langchain-community` 0.4 removed, so `evals/` pins
  `langchain-community` below 0.4. The metric classes used work with any LangChain chat model
  and are deprecated for removal in `ragas` 1.0, so `ragas` is pinned below 1.0 too.
- A small local judge is slow and sometimes returns output Ragas cannot parse; those records
  show as not scored.
- The sample dataset is twelve questions on one short document: enough to prove the loop, too
  small to rank two configurations. Use the public datasets for that.
- The public datasets take hours to index and about 75 minutes to answer on one graphics card.
  When models are first loaded together, 8 GB can run out and an answer goes out without its
  pictures; ask a few questions one at a time first, and look for "without the" in the app's log.
- MMLongBench-Doc and FinanceBench are for non-commercial use.
- Neither tool runs in CI: both need the stack and a model.
