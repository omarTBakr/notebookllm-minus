# Kubernetes and load

## What it does

Runs the app as several copies on a small Kubernetes cluster, adds copies when it is busy, replaces
ones that crash, and updates it without downtime. The cluster runs on one laptop, to learn from and
to measure. [Docker Compose](15_deployment.md) stays the normal way to run the app.

In short, from the [measurements](#results-2026-12-27):

- **It helps** browsing, search and uploads, which wait for CPU.
- **It does not help** answers, which wait for the one graphics card.
- Loading the app this hard exposed [two freezes in the app itself](#what-the-load-exposed), both fixed.

## How it works

`k8s/cluster.sh up` makes a [k3d](https://k3d.io) cluster and starts everything; the commands are in
[`k8s/README.md`](../../k8s/README.md).

- **The API** runs as 2 copies behind Traefik. Kubernetes asks each copy three things: has it
  started, is it alive (`/base/health`), and can it serve now (`/base/ready`, which checks the
  database). A copy that is not ready gets no requests.
- **Workers**: one Deployment per Celery queue, as in Compose, and exactly one `beat`. An uploaded
  file is in Postgres, so any copy can read any document.
- **API copies scale by CPU**, 2 to 4, with a HorizontalPodAutoscaler.
- **Document readers scale by queue length**, 1 to 3, with [KEDA](https://keda.sh) reading RabbitMQ.
  CPU would be the wrong signal: a busy reader looks the same with nothing waiting and with fifty
  documents waiting.
- **Updates** start a new copy and wait until it is ready before stopping an old one. A stopping copy
  has 180 seconds to finish the answers it is streaming.
- **A crashed job goes back to its queue** (`CELERY_TASK_ACKS_LATE`), and another reader takes it.
- **Safe as several copies**: failed sign-ins are counted in Redis, so four copies do not allow four
  times the guesses; migrations take a Postgres lock; sign-in sessions were already in the database.
- **Ollama stays on the host**, because containers on this machine cannot use the graphics card.

**Switched off on the laptop**, because each calls a model for every document or question:
guardrails, pictures as sources, Arabic text repair after parsing, and chunk summaries at ingest.
Prometheus, Grafana, Langfuse, web search and voice are not in the cluster. So the numbers below are
for a lighter app than the full one.

## Results, 2026-12-27

One laptop, the cluster limited to 8 GB, `gemma4:e4b` and `bge-m3` on one 8 GB GPU. Each speed test
ran three times and the ranges show all three, unless noted. Each API copy may use one CPU.

### Many people at once

| 600 people browsing | Requests per second | Typical wait |
| --- | --- | --- |
| 1 copy | 211–214 | 1.0–1.1 s |
| 2 copies | 365–382 | 0.14–0.20 s |
| 4 copies | 415–423 | 0.01 s |
| automatic, 2 to 4 | 426–432 | 0.02 s |

With 4 copies the simulated people asked for little more than this, so the real limit may be higher.

| 300 people browsing and searching | Requests per second | Typical search | 95% of searches within |
| --- | --- | --- | --- |
| 1 copy | 90–95 | 2.1–2.4 s | 3.8–5.0 s |
| 2 copies | 153–158 | 0.50–0.54 s | 1.0–1.3 s |
| automatic, 2 to 4 | 168–173 | 0.33–0.38 s | 0.8 s |

Automatic scaling reached 3 copies here, not 4: three document readers were still running, and the
fourth copy had no memory left to start in. So on this machine the two limits, 4 API copies and 3
readers, cannot both be reached at once.

One request of the 37,747 in the automatic runs failed, with a 502. The likely cause is the app closing
an idle connection just as Traefik reused it: uvicorn closed them after 5 seconds, Traefik keeps them
for 90. Copies now keep them for 120 seconds. One failure is too rare to prove that was it.

### Many uploads at once

20 PDFs from MMLongBench-Doc, uploaded together, each to its own notebook:

| Document readers | All read | All searchable |
| --- | --- | --- |
| 1 | 157–158 s | 182–190 s |
| 3 | 68–71 s | 96–103 s |
| automatic, 1 to 3 | 75–81 s | 100–111 s |

Reading gets about twice as fast. Making the text searchable does not: that is the GPU again.

### Answers

| People asking Gemma at once | 1 API copy | 4 API copies |
| --- | --- | --- |
| 2 (one run) | 16 s | 13 s |
| 4 (one run) | 17 s | 18 s |
| 8 | 24–26 s | 24–29 s |

No gain. With 2 people each run had only 7 or 8 answers, too few to read anything into. More copies
of the API only queue at the same graphics card; faster answers need a second one, or a hosted model.

### Crashes and updates

| While people used the app | Result |
| --- | --- |
| Update to a new version, 200 people, 3 times | no failed request |
| Update while 4 people waited for answers, once | all 7 answers finished |
| Delete one of 2 API copies, 3 times | no failed request |
| Kill one API process outright, 3 times | 44–70 of about 4,000 requests failed (1–2%), all within about a second |
| Kill a document reader during 20 uploads, once | all 20 finished |

### What the load exposed

**Searches could freeze the app.** Each search held one database connection while waiting for a
second. With enough of them in the same instant all connections were held, and nothing moved for 30
seconds. The check that needed them now happens once per notebook and process.

| Searches in the same instant, 1 copy | Before (2 runs) | After (3 runs) |
| --- | --- | --- |
| 10 | 0.4 s, none failed | 0.3 s, none failed |
| 20 | 30 s, 5 and 20 failed | 0.4 s, none failed |
| 40 | 30 and 88 s, 17 and 37 failed | 0.6–0.7 s, none failed |

Times are the slowest search. It took searches arriving together: 50 people searching at their own
pace did not freeze the old version in three runs. The copies here have 15 connections each. The
default is 20, so elsewhere it would take a few more.

**Many sign-ins froze everyone else.** Checking a password is slow on purpose, and it stopped every
other request meanwhile. It now runs beside them, two at a time.

| 100 people sign in together, 1 copy | Before | After |
| --- | --- | --- |
| Opening a page meanwhile, typical | 7.6–10.9 s | 0.4 s |
| Signing in, typical | 10.1–10.7 s | 9.2–9.3 s |
| Signing in, slowest | 11.9–12.4 s | 17.5–17.7 s |

Signing in is not faster: the work is the same, and it now shares the CPU.

### What broke in the cluster

- Reading scanned PDFs used too much memory and the reader was killed, again and again. OCR sizes
  itself by CPUs and not by memory. Fixed with one document at a time per reader and
  `OCR_WORKERS=2`; every document still finished.
- Without memory kept back for Kubernetes itself, a full cluster stopped answering at all. 1 GB is
  now reserved.
- Four readers did not fit in 8 GB, and Kubernetes stopped one to make room. The limit is three.
- A new reader found nothing to do, because the first had already claimed four documents. Readers now
  claim one at a time (`--prefetch-multiplier=1`).

## Running the load tests

Raw results go to `evals/reports/k8s/` (gitignored). The scripts need an account in the cluster:
set `EVAL_EMAIL`, `EVAL_PASSWORD` and, for searches, `LOAD_CHAT_ID`.

```bash
uv run --project evals python evals/k8s_burst.py --label auto --autoscale      # 20 PDFs
uv run --project evals python evals/k8s_searches.py --label now                # searches in one instant
uv run --project evals python evals/k8s_signins.py --label now                 # 100 sign-ins at once
LOAD_ONE_LOGIN=1 uv run --project evals locust -f evals/locustfile.py --host http://localhost:8090 \
    --headless --users 300 --spawn-rate 50 --run-time 30s --tags browse search --only-summary
```

`LOAD_ONE_LOGIN` lets all simulated people share one sign-in; otherwise a short run mostly measures
password checks.

## Settings

| Setting | Does what |
| --- | --- |
| `POSTGRES_POOL_SIZE` / `POSTGRES_MAX_OVERFLOW` | database connections each process may open: 5 and 15 by default |

All copies together must stay under Postgres's `max_connections`, 250 in the cluster.

## API

`GET /base/ready`: 200 when the database answers, 503 when it does not. Public, like `/base/health`.

## Tests

`tests/configuration/test_kubernetes.py` (every queue has a worker, connections at full scale fit),
`tests/persistence/test_postgres_pool.py`, `tests/domain/test_passwords.py`,
`tests/domain/test_login_limiter.py`, `tests/api/test_base.py`, `tests/api/test_auth.py`. GitHub Actions
checks the YAML against the Kubernetes schemas (`kubernetes-check.yml`).

## Diagrams

[the cluster](../../software_engineering/4_class_diagrams/kubernetes_deployment.png),
[a burst of uploads](../../software_engineering/3_sequence_diagrams/kubernetes_scaling.png)

## Known limits

- One machine: if the laptop stops, everything stops. More machines were not tested.
- Postgres, RabbitMQ and Redis run as one copy each, with no backups.
- Browsing people here ask for small pages from a nearly empty database.
- No HTTPS, and it is not deployed anywhere.
