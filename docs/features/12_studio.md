# Studio

## What it does

Generates a **mind map**, **flashcards**, a **quiz**, a **briefing report**, a **data table** and a
**slide deck** from a notebook's own sources. Every node, card, question, finding, table value and
bullet carries the chunk it came from, and opens that page, passage or video moment.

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
  `FlashcardService`, `QuizService`, `MindMapService`, `ReportService`, `DataTableService` and
  `SlideDeckService` each declare their schema, prompt and item field (and `items_per_batch`, 3 by default, 8 for a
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
- **Slide decks** (`SlideDeckService`). Designed slides: a cover, an agenda for decks of four
  or more topics, one slide per topic in a layout, then takeaway cards.
  - Each batch yields short bullets (at most ~12 words, one fact each, keeping the source's
    numbers and names), each citing its chunk, so the deck fills while it is read. Until it is
    arranged, the panel shows them five to a slide.
  - A final pass sees every bullet and returns the deck's title and subtitle, the topic slides
    and 3–5 takeaways. Each slide has a headline that states its point ("Revenue grew 18%",
    not "Revenue"), a one-line kicker, its bullets by number, speaker notes, and a **layout**:
    `bullets`, `stat` (one big number), `compare` (two labelled columns), `quote` (one bullet
    shown large) or `image`. Code keeps a layout only if the content fits it: a stat's number
    must be in one of the slide's bullets, an image slide needs a figure. The number of slides
    scales with the bullets (at most one per two), so no slide is left holding one bullet.
  - **Figures** come from the documents: a bullet citing an image chunk brings that figure (its
    summary is the caption), a bullet citing text brings the figure the text was linked to at
    ingest. At most 4 per deck, none twice. Needs `MULTIMODAL_ENABLED`; without it there are
    no image slides.
  - **Critique**, up to `STUDIO_SLIDES_REVIEW_ROUNDS` (3) rounds. A critic call reads the deck,
    each bullet beside the summary of its source, scores it 1–5 on a rubric (headlines, focus,
    concise, fidelity, flow, takeaways) and returns up to 8 **edits**: `retitle`, `set_kicker`,
    `rewrite_bullet`, `move_bullet`, `drop_bullet`, `merge_into`, `set_layout`,
    `rewrite_takeaway`. Code applies the edits that pass their checks: real slide and bullet
    numbers, length limits, a rewrite may not add a number or name its bullet and source do not
    have, at most a quarter of the bullets dropped, a layout only where it fits, and an edit
    that changes nothing does not count. The loop stops when the average score is 4 or more,
    when no edit applies, or when the edits repeat. The outline is never redone for a critique:
    each round starts from the deck the last one left, which is what lets it converge. Only a
    structural fault code can see (too many slides, one-bullet slides, too few takeaways,
    bullets on no slide) sends the outline back, once. gemma4 does not always fix it, so code
    then repairs what is left by source document: a one-bullet slide joins the slide with the
    most bullets from the same document that has room, and so does a bullet on no slide. On the
    demo notebook the second outline still had eight one-bullet slides and 13 of 38 bullets on
    no slide. A critic call that fails keeps the deck.
    The log lists each round's scores and every applied and rejected edit.
  - The first version reviewed with free-text issues and remade the outline each round; on
    gemma4 it almost never approved, because each new outline changed something else.
  - **How it looks** is defined once, in `slide_theme.py`: three themes (Midnight, Paper, Ocean)
    with their colours, fonts and background art, where every box sits on the page (in percent
    of a 16:9 page) and the type sizes (in points of a 960-point page). The background pictures
    are drawn by `scripts/make_slide_backgrounds.py` and committed under `static/img/slides/`.
    The viewer gets all of it from `GET …/slide_deck/themes` and draws each slide in HTML from
    the same numbers the `.pptx` uses, so the two look the same. An Arabic deck mirrors every box
    and gets Arabic labels in both.
  - The panel shows the slide at the column's width with a thumbnail strip, a theme picker
    (remembered per browser), **Enlarge** (a large view over the page; click or ←/→ to move, Esc
    to close) and **Present** (full screen, citation chips hidden). Each bullet has a chip that
    opens its source. A finished deck has "Copy as Markdown" and **Download .pptx** in the chosen
    theme: python-pptx draws every slide on a blank page from the shared design, with the
    theme's background, the figures cut from their documents, and speaker notes holding the
    model's notes and the source names.
- **Quiz answers** are written by the model as text and matched to an option by code, because a
  model asked for the index of the right answer was mostly wrong.
- Output is schema-validated structured output; see
  [models and providers](07_models_and_providers.md#structured-output).
- A repeated request returns the run already going instead of starting a second.

## API

| Method | Path | |
| --- | --- | --- |
| `POST` | `/chat/chats/{chat_id}/studio/{kind}` | generate `mindmap`, `flashcards`, `quiz`, `report`, `data_table` or `slide_deck` (`202`, or `200` with the run already going) |
| `GET` | `/chat/chats/{chat_id}/studio/{kind}` | the latest set, with progress and, when it failed, the reason |
| `GET` | `/chat/chats/{chat_id}/studio/slide_deck/pptx?theme=` | the finished deck as `.pptx` in a theme (`midnight`, `paper`, `ocean`; another name gives the default). `404` with no deck, `409` while it is generating or failed |
| `GET` | `/chat/chats/{chat_id}/studio/slide_deck/themes` | the slide design the viewer draws from: themes, background art, box geometry, type sizes, labels |

## Data

`artifacts` (kind, status, items, error), migration `0009`; a new kind needs no migration; `chunk_summary` on chunks, `0008`.

## Settings

`INGEST_SUMMARISE` and `CELERY_QUEUE_STUDIO`. Generation uses the notebook's chat model, with
its thinking on.

| Setting | Does what |
| --- | --- |
| `STUDIO_NUM_CTX` | Ollama context window of the Studio client: prompt, thinking and JSON (default 16384; the 4096 default stopped a reasoning model mid-thought) |
| `STUDIO_MAX_TOKENS` | output cap of each Studio call (summaries, item batches, mind-map outline), thinking included (default 12288) |
| `STUDIO_SLIDES_REVIEW_ROUNDS` | critique rounds a slide deck gets: each is one critic call whose checked edits are applied (default 3, at most 5; 0 skips the critique) |
| `STUDIO_TASK_SOFT_TIME_LIMIT` | the Studio task's own soft time limit (default 1800 s); must be below `CELERY_TASK_TIME_LIMIT`. A run that hits it is marked failed and keeps its items |

## Tests

`tests/tasks/test_studio.py`, `test_ingest_summarise.py`, `tests/api/test_studio.py`,
`tests/domain/test_mind_map.py`, `tests/domain/test_report_and_table.py`, `tests/domain/test_slide_deck.py`, `tests/contracts/test_locale_prompts.py`,
`tests/frontend/artifact_items.test.mjs`, `tests/frontend/studio_export.test.mjs`.

## Diagrams

[Studio generation](../../software_engineering/3_sequence_diagrams/studio_generation.png) · [user stories](../../software_engineering/1_user_stories/05_memory_and_studio.png) · [use cases](../../software_engineering/2_use_case_diagrams/studio_and_memory.png)

## Known limits

- The **Audio Overview** card opens the spoken conversation with the notebook (an orb over the
  chat; see [voice conversation](19_voice_conversation.md)) when voice mode is set up. The video
  and infographic tiles are placeholders:
  [roadmap](../roadmap/studio_audio_slides_video_reports.md).
- A report or table is written from the one-line summaries, never the raw text, like every
  Studio set: a value the summary dropped cannot reach the table.
- The `.pptx` asks for IBM Plex Sans (and IBM Plex Sans Arabic), the app's own fonts. Python-pptx
  cannot embed fonts, so where Plex is not installed PowerPoint or LibreOffice uses a system
  font; the layout holds, the typeface differs from the app.
- The text is not shrunk to fit: the length limits keep it inside its boxes, and an unusually
  long headline in a narrow layout can still run over.
- The critic checks bullets against the one-line summaries, not the page itself. On gemma4 it
  scores most decks about 3.3 and keeps proposing headline rewrites, so a deck usually takes
  two or three rounds.
- Figures need multimodal ingest; a linked figure has no caption.
- A deck is written in the language of the chunk summaries. Those of the Arabic test document
  came out in English, so its deck did too; the right-to-left layout is covered by tests but
  was not seen live on a real Arabic notebook.
- The rewrite guard compares digits: a rewrite turning "thirty to fifty" into "30-50" is
  rejected as a new number, and so is "$549k" for a source saying "549,000".
- A bullet the repair moves keeps its new slide's title, which may not mention it; a document
  with only one bullet still gets a slide of its own.
- A deck whose run stopped before the final pass keeps each bullet's source summary on its item.
