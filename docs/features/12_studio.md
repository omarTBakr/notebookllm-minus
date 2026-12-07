# Studio

## What it does

Generates a **mind map**, **flashcards**, a **quiz**, a **briefing report**, a **data table**, a
**slide deck** and an **infographic** from a notebook's own sources. Every node, card, question,
finding, table value, bullet and poster fact carries the chunk it came from, and opens that page,
passage or video moment.

## How it works

- **Summaries, never raw text.** A 222-page book is 694 chunks and about 470k characters, which
  does not fit a context window; as one-line summaries it is about 35k tokens, which does. So the
  model is given summaries, and each item carries the `chunk_order` of the summary it came from,
  the only thread back to a real page.
- **`SummaryService`** (`src/application/services/studio/SummaryService.py`) writes one-line
  summaries onto the chunks, a batch per model call. Ingestion runs it after a document is stored
  (`INGEST_SUMMARISE`), Studio runs it for whatever is still missing, and whichever runs first
  saves the other the call.
- **Document digests** (`DigestService`, table `asset_digests`). Every tile generates from each
  document's digest, never from every chunk summary: a 694-chunk book used to cost about 70
  generation calls per tile, and now costs about 5.
  - A digest is a document's key points, each citing the chunk it came from (and carrying that
    chunk's figure, so a slide still shows it). It is made once, at ingest, by whichever summary
    batch leaves the document fully summarised: each batch asks, and a claim (an insert that does
    nothing when the row exists) lets exactly one build it.
  - A document with no more chunks than `DIGEST_POINTS` (40) keeps its chunk summaries as its
    digest, with no call. A longer one is read in windows of 40 summaries; each window is asked
    for its share of the `DIGEST_POINTS` points (by size, at least 2), restated with their numbers
    and names and citing a summary by its window-local number, which code maps back to the real
    chunk. A point citing a number outside its window is dropped; a window whose call fails keeps
    evenly spaced summaries, so a digest always covers the whole document.
  - A document without a ready digest, or whose chunk count has changed, is digested by Studio
    (after summarising whatever chunks still lack a summary) and the digest is stored, unless
    chunks are still unsummarised, in which case it serves this run only. A digest is deleted
    wherever its document's chunks are: re-ingest, source removal, notebook deletion.
- **One streaming loop over the points** (`src/application/tasks/jobs/studio.py`,
  `celery-studio`). First every document has a digest, then the points are fed to the tile in
  batches of 3, then 10, so the first items arrive in seconds and the set fills while it is being
  read; items are appended in the database and the browser sees them on its next poll. A second
  run does no summarising and builds no digest, and a worker killed mid-run loses only the batch
  in flight. The log line says how many points, chunks, summarising calls and digests a run used.
- **`ArtifactService`** holds what the kinds share: numbering the summaries, calling the model,
  translating the answer back into real citations, refusing what cannot be traced.
  `FlashcardService`, `QuizService`, `MindMapService`, `ReportService`, `DataTableService`,
  `SlideDeckService` and `InfographicService` each declare their schema, prompt and item field (and
  `items_per_batch`, 3 by default, 8 for a table's one-fact items, 6 for a poster's facts). The
  checks code makes on generated words (numbers compared by value, the language counted in words,
  a number's unit) live in `text_checks.py`, shared by the deck and the poster.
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
  - **The language is asked for.** Before each new deck (and on Generate again) the panel asks
    "Which language should the slides be in?" — English or العربية, the last choice
    highlighted. The choice goes to `POST …/studio/slide_deck?language=ar` and the worker writes
    the bullets, outline and critique with that locale's prompts, whatever language the sources
    or their summaries are in. The chunk summaries themselves stay in the notebook's language:
    they are cached on the chunks and shared by every tile. The first item records
    `deck_language`.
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
  - **Critique against a blueprint**, up to `STUDIO_SLIDES_REVIEW_ROUNDS` (3) rounds. The
    blueprint is a list of numbered rules of a good deck (`BLUEPRINT` in the service, spelled
    out in each locale's `slides_review_prompt`):

    | Rule | Area | Asks |
    | --- | --- | --- |
    | D1 | flow | an overview first, details by theme, implications last |
    | D2 | focus | no two slides make the same point |
    | D3 | takeaways | 3–5 takeaways, conclusions, never a copy of one bullet |
    | S1 | headlines | the title is a claim stating the point, at most 8 words |
    | S2 | headlines | the kicker adds context, never repeats the title |
    | S3 | focus | one idea per slide |
    | S4 | focus | 2–5 bullets per slide |
    | S5 | focus | the layout fits the content |
    | B1 | concise | one fact, at most 12 words |
    | B2 | concise | bullets on a slide are parallel |
    | B3 | concise | no bullet repeats another |
    | B4 | fidelity | every number and name is supported by the source |
    | B5 | concise | no filler ("the document says") |
    | L1 | language | every text is in the deck's language |

    Code measures what it can (`blueprint_check`): wrong language (counted in words; a
    capitalised Latin word is a name, so "تأسست Northwind عام 1998" is Arabic), titles over 10
    words, a kicker repeating its title, one-bullet slides, two slides or two bullets saying
    the same thing (shared words, and the same numbers), bullets over 16 words, filler, the
    takeaway count and takeaways copying a bullet. The critic is given those as certain, plus
    what happened to its last round's edits (applied, or rejected and why, so it does not send
    them again). It returns **findings** (rule, slide, problem), a 1–5 **score** per area, and up
    to 8 **edits**, each naming the rule it fixes: `retitle`, `set_kicker`, `rewrite_bullet`,
    `move_bullet`, `drop_bullet`, `merge_into`, `set_layout`, `rewrite_takeaway`. Every edit
    field is required (gemma4 leaves out a field that has a default). Bullets are numbered 1…N
    down the deck, as the critic reads them, and mapped back by code.
  - Code applies the edits that pass their checks: real slide and bullet numbers, length
    limits, the deck's language, a rewrite may not add a number or name its bullet and source
    do not have (numbers are compared by value: "$549k", "549,000" and "٥٤٩ ألف" are one
    number), at most a quarter of the bullets dropped, no merge or move that puts more than 5
    bullets on a slide, a layout only where it fits, and an edit that changes nothing does not
    count. A new headline loses its full stop. The loop stops when the average score is 4 or
    more **and** nothing measured is left, when no edit applies, or when the edits repeat.
  - The outline is never redone for a critique: each round starts from the deck the last one
    left, which is what lets it converge. Only a structural fault code can see (too many
    slides, one-bullet slides, too few takeaways, bullets on no slide) sends the outline back,
    once. gemma4 does not always fix it, so code then repairs what is left by source document:
    a one-bullet slide joins the slide with the most bullets from the same document that has
    room, and so does a bullet on no slide. On the demo notebook the second outline still had
    eight one-bullet slides and 13 of 38 bullets on no slide. A critic call that fails keeps
    the deck. The log lists each round's scores, the measured problems before and after, the
    rules the critic found broken, and every applied and rejected edit with its rule.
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
- **Infographics** (`InfographicService`). One tall poster: a headline, then up to six blocks,
  then the takeaway and the sources.
  - **The language is asked for**, as for a deck: "Which language should the infographic be
    in?" before each new poster and on Generate again, remembered separately from the deck's
    choice. It goes to `POST …/studio/infographic?language=ar`; the first item records
    `info_language`.
  - Each batch yields facts of at most ~14 words, each with its `kind` (`stat`, `date`, `step`,
    `point`) and, kept apart, the number as the source writes it (`value`, with `label`) and the
    `date`. Until the poster is laid out, the panel draws them as one list.
  - A final pass sees every fact and returns a title, a subtitle, a takeaway and blocks naming
    their facts. Code keeps a block only if its facts can carry it (`fit_blocks`):

    | Block | Drawn as | Kept when |
    | --- | --- | --- |
    | `stats` | number tiles | 2–4 facts that each hold a number; one stats block per poster |
    | `chart` | horizontal bars | 3–8 facts whose numbers share a unit (percent, one currency, or plain counts); the bars are measured by code from the numbers, never given by the model |
    | `timeline` | dated events on a line | 3–6 facts with a year; sorted by code |
    | `steps` | numbered stages | 3–6 facts, in the model's order |
    | `compare` | two labelled columns | both labels given and 2–3 facts a side |
    | `points` | a list | always; the fallback |

    A block that does not fit becomes points when it still has two facts. A fact sits in one
    block; facts no block claims close the poster under "More from your sources" (at most 6).
    A bare year is a date, never a quantity, so it is not charted.
  - **Checks, then one repair round.** Code checks the words (`check_poster`): the title,
    subtitle, takeaway, headings and labels in the language asked for; no number in the title,
    subtitle or takeaway that no fact gives (compared by value); titles over 10 words, headings
    over 6, a takeaway over 25; fewer than two blocks drawn; more than half the facts in no
    block; and every block it had to refuse, with the reason. If anything is found, the outline
    is asked for once more with the problems listed, and the outline with fewer problems is
    kept. What is still wrong is settled by code: a title with an invented number or in the
    wrong language gives way to the first block's heading, and such a subtitle or takeaway is
    left out. The log lists the blocks kept and refused, the problems, and which outline won.
  - **How it looks.** `infographic_svg.js` draws the poster as an SVG 1080 units wide in one of
    the slide deck's three themes (from `GET …/slide_deck/themes`, so there is still one design),
    with the theme picker remembered per browser. The app shows that SVG itself: each fact opens
    its source on click, and **Enlarge** shows the poster at reading size over the page. **Download
    .svg** is the same picture with the app's IBM Plex Sans Arabic fonts embedded (it carries
    Latin too), and **Download .png** is painted from that SVG in the browser at twice the size,
    so the files match the screen without a server-side renderer. An Arabic poster runs right to
    left with every box mirrored. "Copy as Markdown" gives the blocks as headings and lists.
- **Quiz answers** are written by the model as text and matched to an option by code, because a
  model asked for the index of the right answer was mostly wrong.
- Output is schema-validated structured output; see
  [models and providers](07_models_and_providers.md#structured-output).
- A repeated request returns the run already going instead of starting a second.

## API

| Method | Path | |
| --- | --- | --- |
| `POST` | `/chat/chats/{chat_id}/studio/{kind}` | generate `mindmap`, `flashcards`, `quiz`, `report`, `data_table`, `slide_deck` or `infographic` (`202`, or `200` with the run already going). `?language=en\|ar` writes it in that language instead of the notebook's (`400` for another) |
| `GET` | `/chat/chats/{chat_id}/studio/{kind}` | the latest set, with progress and, when it failed, the reason |
| `GET` | `/chat/chats/{chat_id}/studio/slide_deck/pptx?theme=` | the finished deck as `.pptx` in a theme (`midnight`, `paper`, `ocean`; another name gives the default). `404` with no deck, `409` while it is generating or failed |
| `GET` | `/chat/chats/{chat_id}/studio/slide_deck/themes` | the slide design the viewer draws from: themes, background art, box geometry, type sizes, labels |

## Data

`artifacts` (kind, status, items, error), migration `0009`; a new kind needs no migration; `chunk_summary` on chunks, `0008`; `asset_digests` (one row per document: points, language, chunk count, status), `0016`, and a Mongo collection of the same name, unique on `asset_id`.

## Settings

`INGEST_SUMMARISE` and `CELERY_QUEUE_STUDIO`. Generation uses the notebook's chat model, with
its thinking on.

| Setting | Does what |
| --- | --- |
| `STUDIO_NUM_CTX` | Ollama context window of the Studio client: prompt, thinking and JSON (default 16384; the 4096 default stopped a reasoning model mid-thought) |
| `STUDIO_MAX_TOKENS` | output cap of each Studio call (summaries, item batches, mind-map outline), thinking included (default 12288) |
| `DIGEST_POINTS` | key points in each document's digest, which every tile generates from (default 40, 10–200). A document with no more chunks than this keeps its chunk summaries |
| `STUDIO_SLIDES_REVIEW_ROUNDS` | critique rounds a slide deck gets: each is one critic call whose checked edits are applied (default 3, at most 5; 0 skips the critique) |
| `STUDIO_TASK_SOFT_TIME_LIMIT` | the Studio task's own soft time limit (default 1800 s); must be below `CELERY_TASK_TIME_LIMIT`. A run that hits it is marked failed and keeps its items |

## Tests

`tests/tasks/test_studio.py`, `test_ingest_summarise.py`, `tests/api/test_studio.py`,
`tests/domain/test_mind_map.py`, `tests/domain/test_report_and_table.py`, `tests/domain/test_slide_deck.py`, `tests/domain/test_infographic.py`, `tests/domain/test_digest.py`, `tests/contracts/test_locale_prompts.py`,
`tests/frontend/artifact_items.test.mjs`, `tests/frontend/studio_export.test.mjs`, `tests/frontend/infographic_svg.test.mjs`.

## Diagrams

[Studio generation](../../software_engineering/3_sequence_diagrams/studio_generation.png) · [user stories](../../software_engineering/1_user_stories/05_memory_and_studio.png) · [use cases](../../software_engineering/2_use_case_diagrams/studio_and_memory.png)

## Known limits

- The **Audio Overview** card opens the spoken conversation with the notebook (an orb over the
  chat; see [voice conversation](19_voice_conversation.md)) when voice mode is set up. The video
  tile is a placeholder:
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
- The chunk summaries of a notebook are written once, in its language, and shared by every
  tile; a deck in another language is translated from them, so it can only say what an
  English summary of an Arabic page kept.
- The rewrite guard compares numbers, not words: a rewrite turning "thirty to fifty" into
  "30-50" is rejected as a new number.
- On gemma4 the critic finds many rules broken and scores most decks 2.7–3.4, so a deck
  usually runs all three rounds. It sometimes aims an edit one bullet off on the first slide;
  the number and name guard rejects such a rewrite. It notices topics mixed on one slide (S3)
  but rarely fixes them, and a notebook of six or seven bullets can keep a one-bullet slide.
- A bullet the repair moves keeps its new slide's title, which may not mention it; a document
  with only one bullet still gets a slide of its own.
- A deck whose run stopped before the final pass keeps each bullet's source summary on its item.
- An infographic is written from the one-line summaries too, so it can only chart the numbers
  they kept. Text on the poster is wrapped by an estimate of character widths, not measured, so
  an unusually long word can run close to a card's edge.
- The PNG is painted by the browser from the SVG; a browser that will not draw an SVG with
  embedded fonts onto a canvas says so and the `.svg` still downloads.
- Every tile draws on the digests, so a long document's flashcards, quiz or table can only
  cover what its `DIGEST_POINTS` points kept: a 694-chunk book gives about 40 points, not 694
  summaries. Raise `DIGEST_POINTS` for wider coverage at the cost of more generation calls; an
  existing digest is not remade when the setting changes, only when its document does.
