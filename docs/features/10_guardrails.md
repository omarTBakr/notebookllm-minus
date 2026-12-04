# Guardrails

## What it does

A guard model checks the question before the answer model sees it, and checks the answer passage
by passage as it streams. A flagged question gets a refusal instead of an answer; a flagged
passage stops the stream, and the reader keeps what had already passed.

## How it works

`src/application/guardrails/`:

| Module | Holds |
| --- | --- |
| `base.py` | `ModelGuardrail` (a LangChain `AgentMiddleware`), `InputGuardrail.abefore_model`, `OutputGuardrail.aafter_model` |
| `stream.py` | `guard_stream`: the output guardrail on a streamed answer |
| `dispatch.py` | `CeleryGuardrailDispatcher`: the API side of the batched queues |
| `judge.py` | `judge_batch`: the worker side, one guard-model call per batch |
| `verdict.py` | `Verdict` and the guard model's answer schema |

- **Output, without losing streaming.** The answer is cut into passages of at least
  `GUARDRAIL_OUTPUT_CHUNK_CHARS`, each ending at a sentence boundary, and each is judged while
  the model writes the next. The first passage is shorter (`GUARDRAIL_OUTPUT_FIRST_CHUNK_CHARS`),
  so the reader sees text after one quick check rather than after a whole passage. A passage
  reaches the reader only once its own check has passed, and always in order. The guard waits on
  the model and on the oldest verdict at once, so a passage is released as soon as its verdict is
  back, not when the model next writes something.
- **Why answers once arrived in one piece.** Before 2026-12, the first passage was a full 400
  characters and a verdict was only looked at when the model sent its next token. Most chat
  answers are shorter than 400 characters, so the whole answer became one passage judged after
  the model had finished: time to first token equalled the total. The judge also shares the answer
  model when `GUARDRAIL_OUTPUT_MODEL` is unset. Measured live on 2026-12-01, Ollama ran one slot
  (`n_slots = 1`), so each verdict queued behind the answer it was judging. The judge also asked
  for Ollama's default 4096 context while answers ran at `CHAT_NUM_CTX`, and Ollama reloads a
  model whenever its context changes. A judge on the answer model now asks for `CHAT_NUM_CTX`,
  so the reloads stop. To see text before the answer finishes on a single local GPU, also run
  Ollama with `OLLAMA_NUM_PARALLEL=2` or more, or give the guard a small model of its own
  (`GUARDRAIL_OUTPUT_MODEL`).
- **Micro-batching** (`src/application/tasks/jobs/guardrails.py`). Each stage is a
  celery-batches task on its own queue with its own worker and model. A batch goes when
  `GUARDRAIL_BATCH_SIZE` checks are waiting or `GUARDRAIL_BATCH_MAX_WAIT_S` has passed, whichever
  comes first, so a lone request never waits for the batch to fill. One guard-model call judges
  the whole batch.
- **Waiting without blocking.** This is the one place the API waits on a Celery result. Both
  halves are blocking calls, so they run on a thread pool of their own, not asyncio's default.
- **Fail mode.** A check that cannot complete (worker down, timeout, unparseable verdict) lets
  the text through when `GUARDRAIL_FAIL_MODE=open`, logged and counted, or refuses when `closed`.

**Deployment rules**, enforced in `Docker/docker-compose.yml`: each queue has its own worker; the
worker's prefetch must be at least `GUARDRAIL_BATCH_SIZE` or a batch never fills; `acks_late` is
off, because a check is short and safe to lose.

## The switch in chat settings

Chat settings has a **Safety checks (guardrails)** switch. It is global: one value for every
notebook and every user, and any signed-in user can flip it (there is no admin role).

- It is stored in the database, in the `app_settings` table (migration `0014_app_settings`; a
  collection of the same name on Mongo), under the key `guardrails_enabled`.
- Until someone flips it, `GUARDRAILS_ENABLED` from `.env` decides. The API says which one is in
  force: `GET /chat/app-settings` returns `{"guardrails_enabled": …, "source": "db" | "env"}`, and
  `PUT /chat/app-settings {"guardrails_enabled": false}` changes it.
- Each answer reads it (typed: `routes/chat/messages.py`; spoken: per turn in
  `routes/chat/voice.py`), through `AppSettingsService` with a 5 s per-process cache. So other
  uvicorn workers follow a change within 5 s, and the worker that made it follows at once.
- **Off answers faster.** Nothing checks the question before retrieval, and the answer streams
  without waiting on a verdict per passage. On this machine (2026-12-04) a spoken answer started
  4.3–5.8 s after the question with them off, and 16–29 s with them on. Each change is logged at
  INFO with the user's id.
- The guard workers keep running either way; they only judge what they are sent.

## Settings

| Setting | Does what |
| --- | --- |
| `GUARDRAILS_ENABLED` | both stages on or off, until the switch in chat settings is used (then the stored value wins) |
| `GUARDRAIL_INPUT_MODEL` / `GUARDRAIL_OUTPUT_MODEL` | provider-qualified ids; unset uses `GENERATION_MODEL_ID`. Thinking is always off |
| `GUARDRAIL_BATCH_SIZE` / `GUARDRAIL_BATCH_MAX_WAIT_S` | the N and the T of the micro-batch |
| `GUARDRAIL_TIMEOUT_S` | how long the API waits for a verdict |
| `GUARDRAIL_FAIL_MODE` | `open` or `closed` |
| `GUARDRAIL_OUTPUT_CHUNK_CHARS` | passage size; smaller is safer and costs more checks |
| `GUARDRAIL_OUTPUT_FIRST_CHUNK_CHARS` | the first passage's size (default 120, capped at the above), so text shows early |
| `CELERY_QUEUE_GUARDRAIL_INPUT` / `_OUTPUT` | the two queues |

## Tests

`tests/guardrails/test_guardrails.py`, `test_guardrail_integration.py` (a real in-process worker),
`tests/api/test_app_settings.py` (the global switch: env fallback, stored value, cache, API).

## Diagrams

[Guardrail micro-batching](../../software_engineering/3_sequence_diagrams/guardrail_microbatch.png) · [class diagram](../../software_engineering/4_class_diagrams/guardrails_and_tasks.png) ·
[user stories](../../software_engineering/1_user_stories/04_guardrails.png) · [chat with guardrails](../../software_engineering/2_use_case_diagrams/chat.png)

## Known limits

`test_a_lone_request_is_flushed_by_the_timer_not_held_for_the_batch` is timing-based and can fail
on a heavily loaded disk; see [cleanup follow-ups](../roadmap/cleanup_followups.md).
