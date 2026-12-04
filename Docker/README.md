# Running NotebookLLM-minus in Docker

The application, its datastores, and the observability stack around them. Everything here is
driven from `docker-compose.yml`; run every command from **this directory**.

- [Quick start](#quick-start)
- [What is in here](#what-is-in-here)
- [The image](#the-image)
- [Services and ports](#services-and-ports)
- [Configuration](#configuration)
- [Choosing a database backend](#choosing-a-database-backend)
- [Message broker \& cache](#message-broker--cache)
- [Observability](#observability)
- [Things that will catch you out](#things-that-will-catch-you-out)
- [Troubleshooting](#troubleshooting)

## Quick start

```bash
cd Docker

cp -r env.example env                     # then fill in every file — see Configuration
cp -r services.example services           # public clone only (the private repo tracks services/); set requirepass in redis.conf

docker compose config                     # parses and resolves; fastest way to catch a typo
docker compose up -d --build
```

No `--env-file` flags and nothing to export, on this or any other compose command: each
service reads its own file in `env/` through `env_file:`, and `.env` here (the nginx host port,
nothing secret) is read by compose automatically. This needs Docker Compose ≥ 2.24
(`docker compose version`), for the optional `env_file` entry on postgres-exporter.

Then:

| | |
| --- | --- |
| the app | http://localhost:8081 — through nginx (`NGINX_PORT` in `.env`) |
| host ports | `GRAFANA_PORT`, `PROMETHEUS_PORT`, `POSTGRES_EXPORTER_PORT` in `.env` move Grafana, Prometheus and the Postgres exporter off 3000, 9090 and 9187 when another stack holds them |
| dashboards, traces, tasks, queues | the **Visualization** button in the app's top bar. It stays hidden until `env/.env.app` has `VISUALIZATION_ENABLED=true` (with the `VISUALIZATION_*` URLs and `CELERY_MANAGEMENT_PATH_PREFIX`) and `env/.env.grafana` has the sub-path and embedding lines; copy both blocks from `env.example/` into an older env |
| Grafana | http://localhost:3000/grafana/ — `admin` / `admin` on first boot; also at `/grafana/` inside the app |
| Prometheus | http://localhost:9090 — check `/targets` first |
| Langfuse | http://localhost:3001 — profile `langfuse`, see [Observability](#observability) |
| Reranker | http://localhost:8082 — llama.cpp `llama-server` with `bge-reranker-v2-m3` (Q8_0 GGUF, ~640 MB downloaded on first start, ~1 GB RAM) |
| Speech (voice mode) | profile `voice`, no host port: `docker compose --profile voice up -d speech`. Whisper turbo and the Piper/Kokoro voices on the CPU, ~2 GB downloaded on first start, ~2.75 GB RAM. For the GPU, run `make voice` (`speech/run-host.sh`) on the host instead. The app needs `SPEECH_PROVIDER=local` and `SPEECH_URL` in `env/.env.app`; nginx passes the voice WebSocket through. See [voice conversation: try it](../docs/features/19_voice_conversation.md#try-it-on-this-machine) |

`docker compose down` stops it; `docker compose down -v` also destroys the databases.

## What is in here

```
Docker/
├── docker-compose.yml            the whole stack
├── services/                     each service's checked-in config, one directory apiece
│   ├── nginx/gateway.conf        reverse proxy: the app, the tools under /grafana/ /flower/ /rabbitmq/, Langfuse on :3001
│   ├── prometheus/prometheus.yml scrape targets
│   ├── grafana/                  provisioning + dashboards
│   ├── rabbitmq/rabbitmq.conf    broker config: ports, vhost, memory/disk limits
│   ├── redis/redis.conf          cache config: auth, persistence, eviction policy
│   └── notebookllm-minus/        the application image
│       ├── Dockerfile
│       └── Dockerfile.dockerignore
├── services.example/             scrubbed copy of services/ for the public repo
├── .env                          compose's own settings: NGINX_PORT only, no secrets
├── env/                          per-service environment, each read through env_file:
│   ├── .env.app                  the application's own configuration
│   ├── .env.grafana
│   ├── .env.rabbitmq             first-boot broker credentials
│   ├── .env.redis                cache password + connection details
│   ├── .env.postgres             POSTGRES_USER/PASSWORD/DB: pgvector and postgres-exporter
│   ├── .env.postgres-exporter    optional; a DATA_SOURCE_NAME here overrides the default
│   └── .env.mongo                MONGO_INITDB_ROOT_*: mongo (profile mongo only)
└── env.example/                  templates for env/ — placeholders, no real values
```

## The image

Multi-stage, `python:3.12-slim` with the `uv` binary copied in from its own published image at
a pinned tag. Debian rather than Alpine deliberately: Alpine is musl, so PyPI's manylinux
wheels do not apply and `asyncpg`, `pydantic-core` and the tokenizers under langchain would all
compile from source.

**The build context is the repository root, not this directory** — the application lives in
`src/` and the lockfile with it. Compose handles this (`context: ..`), but a manual build must
too:

```bash
docker build -f services/notebookllm-minus/Dockerfile -t notebookllm-minus ..
```

### The ignore file is named `Dockerfile.dockerignore`, not `.dockerignore`

Because the context is the repository root, a `.dockerignore` would have to live *there* to be
found. BuildKit checks for `<dockerfile-name>.dockerignore` beside the Dockerfile first, which
is why it sits here under that name.

**This only works under BuildKit.** BuildKit is the default in modern Docker, but a build
forced through the classic builder (`DOCKER_BUILDKIT=0`) will not find it and will ship the
local `.venv/` — several hundred megabytes — into the build context. If the first line of build
output reports a context in the hundreds of MB rather than single digits, this is why.

## Services and ports

| service | image | host port | notes |
| --- | --- | --- | --- |
| `nginx` | `nginx:1.27-alpine` | 8081 (`NGINX_PORT`) | reverse proxy; denies `/metrics` |
| `fastapi` | built here | — (8000 inside the network) | the application; reached only through nginx |
| `pgvector` | `pgvector/pgvector:0.8.6-pg18-trixie` | 5400 | documents *and* vectors |
| `mongo` | `mongo:8.2` | 27017 | profile `mongo` only |
| `qdrant` | `qdrant/qdrant:v1.12.4` | 6333 | profile `mongo` only |
| `rabbitmq` | `rabbitmq:4.1-management-alpine` | 5672, 15672 | AMQP + management UI; not yet used by the app |
| `redis` | `redis:7.4-alpine` | 6379 | cache/session store; not yet used by the app |
| `prometheus` | `prom/prometheus:v3.1.0` | 9090 | |
| `grafana` | `grafana/grafana:11.4.0` | 3000 | |
| `postgres-exporter` | `prometheuscommunity/postgres-exporter:v0.16.0` | 9187 | |

`node-exporter` runs on the host as a `systemd --user` unit, not as a container — see
[Observability](#observability). `cadvisor` and an NVIDIA exporter are not part of this
compose file; see the "host-level exporters" comment block in `docker-compose.yml` for why.

Every image is pinned. `latest` on a database is a way to discover a breaking change during an
outage.

## Configuration

Every file in `env/` is listed as `env_file:` on the service that reads it and injected as that
container's environment. Compose loads them itself, so no command ever needs `--env-file`:

```
env/.env.app                the application           the one you will actually edit
env/.env.postgres           pgvector, postgres-exporter   POSTGRES_USER  POSTGRES_PASSWORD  POSTGRES_DB
env/.env.mongo              mongo                     MONGO_INITDB_ROOT_USERNAME  MONGO_INITDB_ROOT_PASSWORD
env/.env.rabbitmq, .env.redis, .env.grafana, .env.postgres-exporter   their own service
```

`env/.env.postgres` uses the Postgres image's own names, which are also the names
`env/.env.app` uses for the same server — the values must match there. postgres-exporter reads
the same file and maps it onto its `DATA_SOURCE_*` variables at start-up, so the credentials
exist in one place.

**`.env`** (in this directory, not in `env/`) is the one file compose reads for `${...}`
substitution, automatically. It holds only `NGINX_PORT`: a port mapping cannot come from
`env_file:`, and it is no secret. Credentials are kept out of it on purpose — they stay in
`env/`, which is what the public repository never receives.

**What is committed where.** The real files in `env/` (and `services/`) are tracked in the
**private** repository, on purpose, so the deploy machine can `git pull` a working
configuration. They are **never** pushed to the public repository: what the public side carries
is `env.example/` and `services.example/`, which hold placeholders (`REPLACE_ME__...`) and no
real values. When you add a variable to a real file, add it to its template in the same
change.

The image ships **no** `src/.env`; configuration comes entirely from `env/.env.app`. Several
settings have no defaults — `APPLICATION_NAME`, `APP_VERSION`, `ALLOWED_TYPES`,
`MAX_FILE_CHUNK_SIZE`, `GENERATION_MODEL_ID`, `EMBEDDING_MODEL_ID`, `EMBEDDING_MODEL_SIZE` —
so the app fails startup validation if they are missing, naming what it wanted.

Values inside `env/.env.app` are **container-shaped, not host-shaped**:

| host | container |
| --- | --- |
| `POSTGRES_HOST=localhost`, port `5400` | `POSTGRES_HOST=pgvector`, port `5432` |
| `OLLAMA_HOST=localhost`, port `11434` | `OLLAMA_HOST=host.docker.internal`, port `11434` |

Ollama runs on the host, not in this stack. `host.docker.internal` is not automatic on Linux,
so the `fastapi` service maps it to the docker bridge gateway via `extra_hosts`.

`env/` is tracked in this repo (it mirrors the deploy machine on purpose, including
credentials); `env.example/` is the blanked public template new services are copied from.

## Choosing a database backend

The app supports two, picked by `DOCUMENT_DB_BACKEND` in `env/.env.app`:

- **`postgres`** (default) — documents and vectors both in pgvector. One service. Nothing extra
  to start.
- **`mongo`** — documents in MongoDB, vectors in Qdrant. Two services, behind a compose profile
  so they do not start when unused:

  ```bash
  docker compose --profile mongo up -d
  ```

They keep separate data. Switching backends does not migrate anything.

The Postgres schema is owned by Alembic and applied at startup under an advisory lock, so
nothing needs running by hand.

## Message broker & cache

RabbitMQ and Redis start with the rest of the stack — they are **not behind a profile** —
but nothing in `src/` publishes to the broker or reads from the cache yet. They exist so a
task queue or a cache layer has somewhere to run when that code is written; today they are
idle infrastructure, healthy and reachable, doing nothing.

Same two-layer split as the app's own config:

- **`services/rabbitmq/rabbitmq.conf`** and **`services/redis/redis.conf`** — broker/server behaviour (ports,
  memory limits, persistence, eviction policy), mounted read-only, restart to apply.
- **`env/.env.rabbitmq`** and **`env/.env.redis`** — credentials and connection details,
  injected as container environment.

**Action required before the first `docker compose up`** — the templates in `env.example/`
ship `REPLACE_ME__...` placeholders (each with the command that generates a value) that must
become real values. In the private repo's `env/` they are already filled in:

| variable | file | why it matters |
| --- | --- | --- |
| `RABBITMQ_DEFAULT_USER` / `RABBITMQ_DEFAULT_PASS` | `env/.env.rabbitmq` | only honoured the *first* time the container boots against an empty `rabbitmq` volume — changing it later does nothing until the volume is dropped |
| `RABBITMQ_ERLANG_COOKIE` | `env/.env.rabbitmq` | must stay stable across restarts or the node cannot rejoin its own persisted data; `openssl rand -hex 32` |
| `REDIS_PASSWORD` (env) ↔ `requirepass` (conf) | `env/.env.redis` and `services/redis/redis.conf` | **must match exactly** — Redis reads its own password from `redis.conf`, not from the environment, so these are two independent settings a human has to keep in sync. A mismatch is `NOAUTH`/`WRONGPASS` from any client, including the healthcheck |

The Redis healthcheck (`redis-cli -a $$REDIS_PASSWORD ping`) and the RabbitMQ one
(`rabbitmq-diagnostics ping`) are what `fastapi`'s `depends_on: condition: service_healthy`
waits on — a wrong password fails the healthcheck, not just a client connection, so
`docker compose ps` shows it directly rather than the app failing later with a vague error.

Ports on the host: AMQP `5672`, RabbitMQ's management UI `15672` (browse to `/rabbitmq/` on it, log in with
`RABBITMQ_DEFAULT_USER`/`RABBITMQ_DEFAULT_PASS`), Redis `6379`. All three are also reachable
inside the `backend` network at their service names (`rabbitmq`, `redis`) — that is what a
future `RABBITMQ_HOST=rabbitmq` / `REDIS_HOST=redis` in `env/.env.app` would point at.

## Observability

Prometheus scrapes; Grafana draws. Targets are in `services/prometheus/prometheus.yml`:

`prometheus` · `notebookllm` (the app's `/metrics`) · `postgres` · `node` · `qdrant`

The app's own metrics are defined in one file, `src/shared/utils/metrics.py`. Beyond the usual HTTP
rate/errors/duration, they cover the parts that actually cost time here: per-stage ingest
duration, embedding latency and batch size, generation time-to-first-token and token counts,
retrieval latency and hit counts, and whether an answer was grounded.

Labels are deliberately bounded — `provider`, `model`, `stage` — and never carry a `chat_id`
or `asset_id`. Each distinct label value is a separate time series that is never reclaimed;
labelling by notebook id is the standard way to kill a Prometheus instance.

**Two dashboards are provisioned automatically**, along with the Prometheus data source — no
manual import, and nothing to add by hand:

| dashboard | what it is for |
| --- | --- |
| **NotebookLLM-minus — FastAPI Observability** | the app. Request rate, error share, p99 latency, requests in flight, plus ingest-stage duration and embedding/generation latency. A **PostgreSQL** row at the bottom carries database size, connections against the pool ceiling, insert/fetch rates and cache hit ratio — enough to tell whether a slow upload was the database or the model. |
| **PostgreSQL — notebookllm-minus** | the database in depth: 35 panels of connection, transaction, lock and I/O detail. Where you go when the row above says something is wrong. |
| **Host (node exporter) — notebookllm-minus** | the machine: CPU, memory, disk, network. 140 panels (Node Exporter Full, 1860). |

Both are adapted from community dashboards (16110 and 9628) with their queries rewritten onto
this project's metric names — `http_requests_total` rather than `fastapi_requests_total`,
`handler` rather than `path`, and a `$job` variable in place of `$app_name`.

`Docker/services/grafana/dashboards/` is watched on a 30-second interval, so editing a JSON there
updates Grafana without a restart.

**Four panels on the PostgreSQL dashboard are permanently empty**, and it is not a
misconfiguration: *Buffers (bgwriter)* and *Checkpoint Stats* read `pg_stat_bgwriter`
columns that PostgreSQL 17 moved to `pg_stat_checkpointer`. This runs PostgreSQL 18, so the
exporter's `stat_bgwriter` collector finds nothing — enabling it changes nothing, which is why
it is not enabled. *Lock tables* is empty for a related reason. `--collector.postmaster` **is**
enabled, because the *Start Time* panel needs it and it does work.

### Guardrails

With `GUARDRAILS_ENABLED=true` in `.env.app`, a guard model checks every question before the
answer model sees it, and checks the answer passage by passage as it streams. Each stage has
its own queue and worker, `celery-guardrail-input` and `celery-guardrail-output`. Checks are
micro-batched: a batch is judged as soon as `GUARDRAIL_BATCH_SIZE` checks are waiting **or**
`GUARDRAIL_BATCH_MAX_WAIT_S` has passed, so a lone request never waits for the batch to fill.

Watch `guardrail_batch_size`, `guardrail_wait_seconds` and `guardrail_verdicts_total` in
Prometheus. A `source="fail_mode"` verdict means a check could not complete (worker down,
timeout, guard output unparseable) and `GUARDRAIL_FAIL_MODE` decided instead.

### LLM tracing and prompt versions: Langfuse

Prometheus answers "how slow, how often". Langfuse answers "what did the model actually see and
say": one trace per chat answer, with the input guardrail, the query plan, each retrieval and
rerank, each sub-answer, the streamed synthesis and every output-guardrail check nested under it,
plus token usage per generation and the prompt version that produced it. Worker tasks (ingest
correction, Studio, memory, guardrail batches) continue the trace that queued them.

It is a compose profile, because it adds six containers (web, worker, postgres, clickhouse,
minio, redis):

```bash
cp env.example/.env.langfuse env/.env.langfuse     # fill in every REPLACE_ME
docker compose --profile langfuse up -d            # or COMPOSE_PROFILES=langfuse in Docker/.env
```

The UI is on **http://localhost:3001**. The `LANGFUSE_INIT_*` values create the org, project,
API keys and first user on first boot. Copy the two project keys into `env/.env.app` and set
`LANGFUSE_ENABLED=true` there. Then push the prompts once:

```bash
docker compose exec fastapi python ../scripts/langfuse_seed_prompts.py   # or locally: cd src && uv run python ../scripts/langfuse_seed_prompts.py
```

From then on, a prompt edited in the Langfuse UI goes live when the `production` label is moved
to it, within `LANGFUSE_PROMPT_CACHE_TTL` seconds and with no deploy. The locale files in
`src/application/prompts/locales/` stay the fallback: with Langfuse off or unreachable, the app
serves them unchanged. `LANGFUSE_CAPTURE_IO=false` keeps traces but redacts prompt and answer
text.

**`node_exporter` runs on the host, not as a container.** Docker Desktop's VM refuses the
`/` slave-propagation mount the container needs, and would report the VM rather than the
machine even if it did not. It is a `systemd --user` unit:

```bash
systemctl --user status node_exporter        # ~/.config/systemd/user/node_exporter.service
curl -s localhost:9100/metrics | head        # the binary is ~/.local/bin/node_exporter
loginctl enable-linger $USER                 # keep it running when logged out
```

Prometheus reaches it at `host.docker.internal:9100`, which resolves from Desktop's containers.
If the `node` target goes down, check the user service first — nothing in compose can restart it.

**`/nlp/health` is deliberately not scraped.** It performs a real embedding inference on every
call, so a 15-second scrape would fire a GPU inference four times a minute forever, pinning the
embedding model in VRAM and evicting the chat model. It stays an on-demand tool.

## Things that will catch you out

**The app has no host port of its own.** Everything goes through nginx on `NGINX_PORT` (8081),
which denies `/metrics` and forwards the client's address and scheme. Prometheus still reaches
the app internally at `fastapi:8000`. For a quick look from the host without nginx, use
`docker compose exec fastapi python -c "..."` or temporarily add a `ports:` block back.

**Everyone signs in.** The app is behind email + password accounts (`/login`). Each account
sees only its own notebooks. Set `AUTH_COOKIE_SECURE=true` in `env/.env.app` once the site is
served over HTTPS, and keep `DOCS_ENABLED=false` in production: `/docs` lists every route.

**One uvicorn worker, on purpose.** The lifespan builds a single provider cache and runs
Alembic under an advisory lock, and the Prometheus counters are per-process. With `--workers N`
a scrape hits one worker at random, counters appear to jump backwards, and `rate()` produces
nonsense. Scale with more containers; Prometheus will `sum()` them.

**GPU memory is the real constraint on a small card.** On an 8 GB GPU, `qwen3-embedding:8b`
(6.2 GB) and `gemma4:e4b` (9.6 GB) cannot both be resident, so Ollama evicts one to load the
other. A slow upload usually shows up as `nvidia_smi_memory_used_bytes` churning, not as
anything in the application metrics. `nvidia-exporter` needs the NVIDIA container toolkit
(`nvidia-ctk runtime configure --runtime=docker`); without it that one service fails to start
and the `gpu` scrape target sits DOWN.

**cAdvisor is the heaviest thing in the stack.** It runs privileged with `--housekeeping_interval=30s`
and `--docker_only=true` to keep it from using more CPU than the app it is watching. Drop it if
you do not need per-container graphs.

**Uploads are capped twice.** `MAX_FILE_SIZE` in `env/.env.app` (50 MB) and
`client_max_body_size` in `services/nginx/gateway.conf` (64 MB). Raise the app's and nginx will reject the
request with a 413 before the app ever sees it.

**A citation's highlight needs `PDF_LOADER=pymupdf` set in `env/.env.app` — it is not
inherited from anywhere.** This is the same class of failure as the `OLLAMA_HOST` one above:
`PDF_LOADER` defaults to `pymupdf` in `Settings` itself, but if `env/.env.app` was copied
from an older `env.example/` (or hand-edited before this default existed) and never got the
line added, nothing errors — uploads still work, citations still open at the right page, the
highlight is just silently never computed. Check it is actually present in the file the
container reads, not only in `.env.example`.

Real cost once it is set: pymupdf's word-by-word parsing is ~19x slower than `pypdf`, though
it runs in parallel across a process pool sized to how many CPUs the container can actually
use — checking both a `--cpus` quota and a `--cpuset-cpus` pin and taking the smaller, since
a quota alone is invisible to the usual affinity check. A container with no CPU limit set (the
default in this compose file) sees the host's full core count; one capped with `--cpus` or
`deploy.resources.limits.cpus` sees close to the serial cost once that quota is small. See
`PDF_LOADER` in `src/shared/utils/config.py` for the measurements.

## Troubleshooting

**Compose says `env file ... env/.env.X not found`** — that file is missing from `env/`; copy
it from `env.example/` and fill it in. If the missing file is `env/.env.nginx`, something is
still passing the old `--env-file` flags (a shell with `COMPOSE_ENV_FILES` exported, or a
systemd unit written before they were dropped) — remove them; nothing needs them now.

**`docker compose config` fails** — a YAML problem, and it names the line. Fix this before
anything else; nothing downstream will work.

**The app exits at startup** with a pydantic validation error — a required key is missing from
`env/.env.app`. The error names it.

**The app cannot reach Ollama** — from inside the container `localhost` is the container.
`OLLAMA_HOST` must be `host.docker.internal`, not `localhost`, and `ollama serve` must be
running on the host. (A stray `OLLAMA_BASE_URL` line does nothing — it is not a real setting
any more and is silently ignored, which is exactly the failure mode this fixes: `OLLAMA_HOST`
then keeps its `localhost` default and the app dials itself instead of the host.)

**A Prometheus target is DOWN** — check `http://localhost:9090/targets`. Targets are addressed
by compose service name on the `backend` network, so a DOWN target usually means that service
failed to start rather than a config error. `docker compose logs <service>`.

**Grafana shows "no data"** — almost always the data source URL. It must be
`http://prometheus:9090`, not `localhost:9090`.

**The build ships hundreds of megabytes of context** — BuildKit is disabled, so
`Dockerfile.dockerignore` is being ignored. See [The image](#the-image).
