# Template for Docker/env/.env.app: copy it there and fill in the REPLACE_ME values.
# Environment for the fastapi app and every Celery worker.
# Container-shaped: service names (pgvector, rabbitmq, redis) replace localhost.

# --- Application ---------------------------------------------------------------
# Required: the app refuses to start without these two.
APPLICATION_NAME="NotebookLLM-minus"
APP_VERSION="v2"

# --- Uploads -------------------------------------------------------------------
# MIME types accepted at upload.
ALLOWED_TYPES=["application/pdf", "text/plain", "text/markdown", "text/csv", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "application/vnd.openxmlformats-officedocument.presentationml.presentation", "application/epub+zip", "text/html", "image/png", "image/jpeg", "image/webp"]
# Largest upload, in bytes (50 MB). nginx caps at 64 MB.
MAX_FILE_SIZE=10485760
# Bytes per streaming read while saving an upload.
MAX_FILE_CHUNK_SIZE=65536

# --- Link sources (PDF, article or YouTube from a URL) -------------------------
# Seconds allowed to fetch a link, redirects and body included.
URL_FETCH_TIMEOUT=30
# Transcript languages to prefer for a YouTube video, in order.
YOUTUBE_TRANSCRIPT_LANGUAGES=["ar", "en"]
# http(s) proxy for transcript requests; YouTube blocks most cloud IPs.
YOUTUBE_PROXY_URL=""

# --- Document database ---------------------------------------------------------
# postgres (pgvector) | mongo (+ qdrant)
DOCUMENT_DB_BACKEND="postgres"

# Postgres. Container port 5432, not the published 5400.
POSTGRES_HOST="pgvector"
POSTGRES_PORT=5432
# Must match env/.env.postgres.
POSTGRES_USER="postgres"
POSTGRES_PASSWORD="REPLACE_ME"
POSTGRES_DB="notebookllm-minus"
# Connections per process: kept open, and extra under load.
POSTGRES_POOL_SIZE=5
POSTGRES_MAX_OVERFLOW=15

# Mongo. Only read when DOCUMENT_DB_BACKEND=mongo; must match env/.env.mongo.
MONGO_HOST="mongo"
MONGO_PORT=27017
MONGO_USER="root"
MONGO_PASSWORD="REPLACE_ME"
MONGO_DB_NAME="notebookllm_minus"

# --- Vector database (qdrant, mongo backend only) ------------------------------
VECTOR_DB_HOST="qdrant"
VECTOR_DB_PORT=6333
VECTOR_DB_DISTANCE_METHOD="cosine"

# --- LLM providers and API keys ------------------------------------------------
# Which provider answers chat and which one embeds:
# anthropic | openai | google | cohere | nvidia | openrouter | ollama
GENERATION_BACKEND="ollama"
# Changing the embedding provider means rebuilding the index.
EMBEDDING_BACKEND="ollama"

# Host's Ollama, reached from the container (localhost would be the container).
OLLAMA_HOST="host.docker.internal"
OLLAMA_PORT=11434
# A second Ollama over the network; its models join the picker. Unset = local only.
# OLLAMA_CLOUD_BASE_URL="https://your-host.example"

# Fill in the key for each backend you select; a blank one fails startup.
NVIDIA_API_KEY=""
ANTHROPIC_API_KEY=""
# Only needed for an identity-linked Anthropic key.
ANTHROPIC_WORKSPACE_ID=""
OPENAI_API_KEY=""
COHERE_API_KEY=""
GOOGLE_API_KEY=""
# Google model offered in the model picker.
GOOGLE_MODEL_ID="gemini-3.6-flash"
# OpenRouter: the `openrouter` chat/embedding backend (its models join the picker;
# ids are <publisher>/<model>) and the OCR extractor. OPENROUTER_MODEL is the OCR's.
OPENROUTER_API_KEY=""
OPENROUTER_MODEL="minimax/minimax-m3:free"

# --- Generation ----------------------------------------------------------------
# Chat model id for GENERATION_BACKEND (an Ollama tag, or a provider's model id).
GENERATION_MODEL_ID="gemma4:e4b"
GENERATION_DEFAULT_MAX_TOKENS=4096
GENERATION_DEFAULT_TEMPERATURE=0.1
# Let reasoning models think before answering.
GENERATION_THINKING="true"

# --- Embedding -----------------------------------------------------------------
# Vector width is fixed per collection: changing either means a reindex.
# bge-m3 reads Arabic as well as English (ollama pull bge-m3).
EMBEDDING_MODEL_ID="bge-m3"
EMBEDDING_MODEL_SIZE=1024

# --- Chat and retrieval --------------------------------------------------------
# Answer language when the question does not decide it.
DEFAULT_LANG="en"
# Previous messages sent with each question.
CHAT_HISTORY_LIMIT=10
# Passages retrieved per question.
RETRIEVAL_TOP_K=5
# Similarity floor a passage must clear (0.0 = keep all top-k).
RETRIEVAL_MIN_SCORE=0.0

# --- Agentic answering (plan, split complex questions, combine) ---------------
AGENTIC_RAG_ENABLED=true
AGENTIC_MAX_SUB_QUERIES=3
AGENTIC_SUBANSWER_MAX_TOKENS=4096

# --- Guardrails (input + output checks, workers celery-guardrail-input/-output)
GUARDRAILS_ENABLED=false
# Provider-qualified model ids; empty uses GENERATION_MODEL_ID.
GUARDRAIL_INPUT_MODEL=
GUARDRAIL_OUTPUT_MODEL=
# A batch is judged when this many checks are waiting, or after this long.
GUARDRAIL_BATCH_SIZE=8
GUARDRAIL_BATCH_MAX_WAIT_S=0.25
GUARDRAIL_TIMEOUT_S=20
# open: an undecidable check lets the text through; closed: it refuses.
GUARDRAIL_FAIL_MODE="open"
GUARDRAIL_OUTPUT_CHUNK_CHARS=400
# The first passage is shorter, so the reader sees text after one quick check.
GUARDRAIL_OUTPUT_FIRST_CHUNK_CHARS=120

# --- Web search (a notebook's "Ground with web search") ------------------------
# "" = off | searxng = the `searxng` service, free | tavily = needs TAVILY_API_KEY
# (the question is sent to Tavily). This is the default engine; with a key below
# as well, chat settings > Search engine switches between the two. Get a key at
# https://app.tavily.com, paste it after TAVILY_API_KEY=, then `make up-app`.
WEB_SEARCH_PROVIDER=searxng
SEARXNG_URL=http://searxng:8080
TAVILY_API_KEY=
WEB_SEARCH_MAX_RESULTS=5
WEB_SEARCH_FETCH_PAGES=3
WEB_SEARCH_MAX_CHARS=4000
WEB_SEARCH_TIMEOUT_S=15

# --- Voice mode (talk to a notebook; the `speech` service, profile `voice`) ----
# "" = off (no microphone button) | local = the speech service.
# In Docker: http://speech:8000 (CPU). On the host with the GPU
# (speech/run-host.sh): http://host.docker.internal:8090.
SPEECH_PROVIDER=
SPEECH_URL=http://speech:8000
SPEECH_TIMEOUT_S=30
# How long a voice session waits for a speech service still loading its models.
SPEECH_WARMUP_WAIT_S=90
# The model for voice turns when the browser picks none (the voice settings' choice wins);
# empty uses the notebook's.
VOICE_CHAT_MODEL=

# --- Reranking (the `reranker` service: llama.cpp + bge-reranker-v2-m3 GGUF) --
RERANKER_ENABLED=true
RERANKER_PROVIDER="llamacpp"
RERANKER_URL="http://reranker:8080"
RERANKER_MODEL_ID="BAAI/bge-reranker-v2-m3"
RERANKER_TIMEOUT_S=10
RERANK_CANDIDATES=20
RERANK_MIN_SCORE=0.0

# --- Images (multimodal retrieval; host Ollama >= 0.40 with the model pulled) --
MULTIMODAL_ENABLED=true
IMAGE_EMBEDDING_BACKEND="ollama"
IMAGE_EMBEDDING_MODEL_ID="embeddinggemma-2:440m-q8_0-text-vision"
IMAGE_EMBEDDING_SIZE=768
IMAGE_CAPTION_MODEL_ID="local/gemma3:4b"
IMAGE_TOP_K=4
IMAGE_MAX_PER_ANSWER=4
# Whole PDF pages shown to a vision model with each answer; 0 sends none.
PAGE_IMAGES_PER_ANSWER=5
# Only for IMAGE_EMBEDDING_BACKEND="llamacpp": where that llama-server listens.
# IMAGE_EMBEDDING_URL="http://embedder:8080"
# Defaults shown; uncomment to change. What counts as a figure, how large a
# picture is sent to a model, and the largest picture the composer accepts.
# IMAGE_MIN_SIDE_PX=96
# IMAGE_MIN_AREA_RATIO=0.02
# IMAGE_MAX_REPEAT=3
# IMAGE_MAX_SIDE_PX=1024
# IMAGE_MIN_SCORE=0.0
# IMAGE_EMBEDDING_TIMEOUT_S=60
# IMAGE_QUERY_MAX_BYTES=5242880
# Figure <-> passage links: partners remembered per chunk at ingest, and added
# to one answer.
LINKS_ENABLED=true
# LINK_MAX_TEXT_PER_IMAGE=2
# LINK_MAX_IMAGES_PER_TEXT=2
LINK_MAX_IMAGES_PER_ANSWER=2
LINK_MAX_PASSAGES_PER_ANSWER=2

# --- Ingestion (parsing and chunking) ------------------------------------------
# pymupdf: slower (~2.3 s/page) but the only loader that yields citation highlights.
PDF_LOADER="pymupdf"
# Pages per queue message, the unit of parsing and retry.
PDF_BATCH_PAGES=10
# Chunks shorter than this are merged into a neighbour on the same page.
MIN_CHUNK_CHARS=100
# Chunks embedded per request to the embedding model.
CHUNKING_BATCH_SIZE=512

# --- OCR (pages with no usable text layer) -------------------------------------
# qalam's word-break gap, as a fraction of the type size (upstream: 0.25).
# Needs the patched qalam build; stock qalam ignores it.
QALAM_WORD_GAP=0.15
# OCR pages with no usable text layer (scans, pictures of text) with
# tesseract-best. qalam picks the pages; costs ~1s per such page.
OCR_UNREADABLE_PAGES=true
# Where the image installs the tessdata_best models.
TESSDATA_BEST="/usr/share/tessdata-best"
# Pages OCR'd in parallel. 0 = sized from the container's CPUs and memory.
OCR_WORKERS=0

# --- Text post-processing (repair split and fused words with an LLM) -----------
POSTPROCESS_ENABLED=true
# <source>/<model>. NIM ids keep their publisher, hence nvidia/nvidia/...
POSTPROCESS_MODEL_ID="nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b"
# Pages per model call. Larger calls truncate long Arabic pages.
POSTPROCESS_PAGES_PER_CALL=5
# Model calls in flight per batch (4 hosted, 2 for a local Ollama).
POSTPROCESS_CONCURRENCY=4
# Context window; Ollama only.
POSTPROCESS_NUM_CTX=16384
# Studio keeps the model's thinking on: a window for prompt + thinking + JSON
# (Ollama only), and an output cap for one call, thinking included.
STUDIO_NUM_CTX=16384
STUDIO_MAX_TOKENS=12288
# Critique rounds for a slide deck (each scores it and applies checked edits; 0 skips, at most 5).
STUDIO_SLIDES_REVIEW_ROUNDS=3
# The answering clients' window (answer, planner, sub-answers); Ollama's default
# 4096 is filled by a grounded prompt. Same as STUDIO_NUM_CTX to avoid reloads.
CHAT_NUM_CTX=16384
# Studio's own soft time limit (a fresh notebook's set can take 10-15 min);
# below CELERY_TASK_TIME_LIMIT (1860).
STUDIO_TASK_SOFT_TIME_LIMIT=1800
# Output cap per call. Higher only feeds repetition loops.
POSTPROCESS_MAX_TOKENS=12288
# Reject a repair whose length differs from the original by more than this ratio.
POSTPROCESS_LENGTH_TOLERANCE=0.5

# --- Chunk summaries (what Studio generates from) ------------------------------
# Summarise each chunk of a new document right after it is stored, with the
# notebook's own model, so Studio's first flashcards skip the summarising pass.
# Off: Studio still summarises on first use.
INGEST_SUMMARISE=true

# --- Celery broker (RabbitMQ) --------------------------------------------------
# Must match RABBITMQ_DEFAULT_USER / _PASS in env/.env.rabbitmq.
CELERY_USERNAME="appuser"
CELERY_PASSWORD="REPLACE_ME__same_as_RABBITMQ_DEFAULT_PASS"
CELERY_HOST="rabbitmq"
CELERY_PORT=5672
CELERY_VHOST="/"
CELERY_MANAGEMENT_PORT=15672
# Matches management.path_prefix in services/rabbitmq/rabbitmq.conf.
CELERY_MANAGEMENT_PATH_PREFIX="/rabbitmq"

# --- Celery result backend (Redis) ---------------------------------------------
# Password must match REDIS_PASSWORD in env/.env.redis.
CELERY_BACKEND_HOST="redis"
CELERY_BACKEND_PORT=6379
CELERY_BACKEND_PASSWORD="REPLACE_ME__same_as_REDIS_PASSWORD"
CELERY_BACKEND_DB=0

# --- Celery tasks and workers --------------------------------------------------
# Prefix for queue and task names.
CELERY_PROJECT_NAME="notebookllm"
# Parse batches per worker at once. Memory-bound; 0 = one per CPU.
CELERY_WORKER_CONCURRENCY=2
# Fixed when a queue is first declared; changing it needs the queue deleted.
CELERY_TASK_QUEUE_TYPE="quorum"
# Acknowledge after the task finishes, so a killed worker's job is redelivered.
CELERY_TASK_ACKS_LATE=true
# Seconds before a task is asked to stop. Must stay below CELERY_TASK_TIME_LIMIT (1860).
CELERY_TASK_SOFT_TIME_LIMIT=540
# Report STARTED instead of PENDING once a worker picks a task up.
CELERY_TASK_TRACK_STARTED=true
# Seconds a finished result stays readable (7 days).
CELERY_RESULT_EXPIRES=604800
# Task events; Flower shows nothing without them.
CELERY_WORKER_SEND_TASK_EVENTS=true
CELERY_TASK_SEND_SENT_EVENT=true
# Hours between runs of the task-table cleanup.
CELERY_MAINTENANCE_INTERVAL_HOURS=24
# Days a finished task row is kept.
CELERY_TASK_RETENTION_DAYS=7

# --- Flower (Celery dashboard, http://localhost:5555) --------------------------
# Must match the 5555 port mapping in docker-compose.yml.
FLOWER_PORT=5555
# Uncomment with user:password to require a login. Never set it empty: that locks everyone out.
# FLOWER_BASIC_AUTH="admin:change-me"
# Keep task history across restarts.
FLOWER_PERSISTENT=true
FLOWER_DB="/app/flower/flower.db"
FLOWER_MAX_TASKS=10000
# Seconds before an offline worker is dropped from the list.
FLOWER_PURGE_OFFLINE_WORKERS=300

# --- Logging and metrics -------------------------------------------------------
LOG_LEVEL="INFO"
# json: structured lines survive the docker log driver.
LOG_FORMAT="text"
LOG_TO_CONSOLE=true
# Off in containers; docker collects stdout.
LOG_TO_FILE=true
# Log file location and rotation; only used when LOG_TO_FILE=true.
LOG_DIR="logs"
LOG_FILE_NAME="notebookllm-minus.log"
LOG_MAX_BYTES=10485760
LOG_BACKUP_COUNT=5

# Prometheus scrape endpoint.
METRICS_ENABLED=true
METRICS_PATH="/metrics"
WORKER_METRICS_PORT=9808

# --- Accounts (email + password; HttpOnly session cookie) ---------------------
AUTH_COOKIE_NAME="nlm_session"
# true once nginx (or a proxy in front of it) serves HTTPS.
AUTH_COOKIE_SECURE=false
AUTH_SESSION_DAYS=14
AUTH_PASSWORD_MIN_LENGTH=8
AUTH_LOGIN_MAX_FAILURES=5
AUTH_LOGIN_LOCKOUT_MINUTES=15
DOCS_ENABLED=false

# --- Visualization (Grafana, Langfuse, Flower, RabbitMQ inside the app) --------
# nginx serves the first three under these paths, behind the app's sign-in.
VISUALIZATION_ENABLED=true
VISUALIZATION_GRAFANA_URL="/grafana/"
VISUALIZATION_FLOWER_URL="/flower/"
VISUALIZATION_RABBITMQ_URL="/rabbitmq/"
# Langfuse as the browser reaches it; must match NEXTAUTH_URL in .env.langfuse.
# Empty hides the tab (for a stack run without --profile langfuse).
VISUALIZATION_LANGFUSE_URL="http://localhost:3001"
VISUALIZATION_LANGFUSE_PROJECT_ID="notebookllm-minus"

# --- Tracing + prompt versioning (Langfuse, http://localhost:3001) ------------
# Create a project in the Langfuse UI and paste its keys here.
LANGFUSE_ENABLED=false
LANGFUSE_HOST="http://langfuse-web:3000"
LANGFUSE_PUBLIC_KEY=""
LANGFUSE_SECRET_KEY=""
LANGFUSE_ENVIRONMENT="production"
LANGFUSE_SAMPLE_RATE=1.0
LANGFUSE_CAPTURE_IO=true
LANGFUSE_PROMPTS_ENABLED=true
LANGFUSE_PROMPT_LABEL="production"
LANGFUSE_PROMPT_CACHE_TTL=60
# USD per million tokens per "<backend>/<model>" (wildcards allowed); Ollama = 0.
# MODEL_PRICES={"nvidia/meta/*": {"input": 0.02, "output": 0.05}}
