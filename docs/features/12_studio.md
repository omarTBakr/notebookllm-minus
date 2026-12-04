# Studio

## What it does

Generates a **mind map**, **flashcards**, a **quiz**, a **briefing report** and a **data table**
from a notebook's own sources. Every node, card, question, finding and table value carries the
chunk it came from, and opens that page, passage or video moment.

## How it works

- **Summaries, never raw text.** A 222-page book is 694 chunks and about 470k characters, which
  does not fit a context window; as one-line summaries it is about 35k tokens, which does. So the
  model is given summaries, and each item carries the `chunk_order` of the summary it came from,
  the only thread back to a real page.
- **`SummaryService`** (`src/application/services/studio/SummaryService.py`) writes one-line
  summaries onto the chunks, a batch per model call. Ingestion runs it after a document is stored
  (`INGEST_SUMMARISE`), Studio runs it for whatever is still missing, and whichever runs first
  saves the other the call.
- **One streaming loop** (`src/application/tasks/jobs/studio.py`, `celery-studio`). The first
  batch produces items in seconds and the set fills while it is being read; items are appended in
  the database and the browser sees them on its next poll. A second run does no summarising, and
  a worker killed mid-run loses only the batch in flight.
- **`ArtifactService`** holds what the kinds share: numbering the summaries, calling the model,
  translating the answer back into real citations, refusing what cannot be traced.
  `FlashcardService`, `QuizService`, `MindMapService`, `ReportService` and `DataTableService`
  each declare their schema, prompt and item field (and `items_per_batch`, 3 by default, 8 for a
  table's one-fact items).
- **Reports** (`ReportService`).
  - Each batch yields findings: a heading, two or three sentences, and a citation.
  - A final pass sees every finding and returns a title, an executive summary, and the sections
    they belong under. Findings no section claims go under "Other findings".
  - The title and summary ride on the first item (`report_title`, `report_summary`), so every
    item still cites a chunk.
  - The panel shows the findings while they arrive and the full document once arranged, with
    "Copy as Markdown" and a `.md` download, both numbered and listing their sources.
- **Data tables** (`DataTableService`).
  - Each batch yields facts (subject, attribute, value, citation), so a long table fills while
    it is read.
  - A final pass sees every distinct attribute name and groups the ones that mean the same thing
    under column headings. The pivot is done in code: one row per subject, at most 8 columns
    (the most filled), a subject's first value per column, and every cell citing its fact.
  - A failed final pass keeps the long table.
  - The panel scrolls both ways with the header and subject column fixed, and downloads a
    `.csv`. A value starting with `=`, `+`, `-` or `@` is prefixed with `'`, so a spreadsheet
    does not run it as a formula.
- **Quiz answers** are written by the model as text and matched to an option by code, because a
  model asked for the index of the right answer was mostly wrong.
- Output is schema-validated structured output; see
  [models and providers](07_models_and_providers.md#structured-output).
- A repeated request returns the run already going instead of starting a second.

## API

| Method | Path | |
| --- | --- | --- |
| `POST` | `/chat/chats/{chat_id}/studio/{kind}` | generate `mindmap`, `flashcards`, `quiz`, `report` or `data_table` (`202`, or `200` with the run already going) |
| `GET` | `/chat/chats/{chat_id}/studio/{kind}` | the latest set, with progress and, when it failed, the reason |

## Data

`artifacts` (kind, status, items, error), migration `0009`; `chunk_summary` on chunks, `0008`.

## Settings

`INGEST_SUMMARISE` and `CELERY_QUEUE_STUDIO`. Generation uses the notebook's chat model, with
its thinking on.

| Setting | Does what |
| --- | --- |
| `STUDIO_NUM_CTX` | Ollama context window of the Studio client: prompt, thinking and JSON (default 16384; the 4096 default stopped a reasoning model mid-thought) |
| `STUDIO_MAX_TOKENS` | output cap of each Studio call (summaries, item batches, mind-map outline), thinking included (default 12288) |
| `STUDIO_TASK_SOFT_TIME_LIMIT` | the Studio task's own soft time limit (default 1800 s); must be below `CELERY_TASK_TIME_LIMIT`. A run that hits it is marked failed and keeps its items |

## Tests

`tests/tasks/test_studio.py`, `test_ingest_summarise.py`, `tests/api/test_studio.py`,
`tests/domain/test_mind_map.py`, `tests/domain/test_report_and_table.py`, `tests/contracts/test_quiz_schema.py`,
`tests/frontend/artifact_items.test.mjs`, `tests/frontend/studio_export.test.mjs`.

## Diagrams

[Studio generation](../../software_engineering/3_sequence_diagrams/studio_generation.png) · [user stories](../../software_engineering/1_user_stories/05_memory_and_studio.png) · [use cases](../../software_engineering/2_use_case_diagrams/studio_and_memory.png)

## Known limits

- The **Audio Overview** card opens the spoken conversation with the notebook (an orb over the
  chat; see [voice conversation](19_voice_conversation.md)) when voice mode is set up. Slide
  deck, video and infographic tiles are placeholders:
  [roadmap](../roadmap/studio_audio_slides_video_reports.md).
- A report or table is written from the one-line summaries, never the raw text, like every
  Studio set: a value the summary dropped cannot reach the table.
