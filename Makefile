# NotebookLLM-minus: one place for the commands that build, run and test everything.
#
#   make            list the targets
#   make check      lint + every test suite (what CI runs, plus the frontend)
#   make build      build every Docker image
#   make up         start the stack
#   make voice      speech service on the host GPU (blocks; run it in its own terminal)
#
# Machine-specific settings (compose project name, ports another stack holds)
# go in Makefile.local, which is gitignored. For example:
#
#   PROJECT = nlm-e2e
#   GRAFANA_PORT = 3010
#   PROMETHEUS_PORT = 9092
#   POSTGRES_EXPORTER_PORT = 9188

-include Makefile.local

# The compose project the running containers belong to. Without it, compose
# names the project after the directory ("docker") and starts a second stack.
PROJECT ?= notebookllm-minus
export COMPOSE_PROJECT_NAME := $(PROJECT)

# Passed to compose only when set, so the compose defaults apply otherwise.
ifdef GRAFANA_PORT
export GRAFANA_PORT
endif
ifdef PROMETHEUS_PORT
export PROMETHEUS_PORT
endif
ifdef POSTGRES_EXPORTER_PORT
export POSTGRES_EXPORTER_PORT
endif
ifdef NGINX_PORT
export NGINX_PORT
endif

COMPOSE := cd Docker && docker compose
PY      := src/.venv/bin/python
LINTED  := src tests speech evals
# Where the host speech service keeps its models. The bake-off cache already
# holds them; speech/.models is run-host.sh's own default.
SPEECH_MODELS_DIR ?= $(if $(wildcard evals/speech/.cache/whisper),$(CURDIR)/evals/speech/.cache,$(CURDIR)/speech/.models)
SPEECH_PORT ?= 8090

.DEFAULT_GOAL := help
.PHONY: help install check lint format test test-app test-speech test-frontend \
        build build-app build-speech up up-app down restart-app ps logs health \
        voice voice-arabic-model voice-docker voice-docker-down voice-health voice-check nginx-reload uml

help: ## list the targets
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z_-]+:.*## / {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)
	@echo "  compose project: $(PROJECT)  (override in Makefile.local or PROJECT=...)"

# --- set up -------------------------------------------------------------------

install: ## create the virtualenvs: app, speech service, evals (uv, from the lock files)
	uv sync --locked --project src
	uv sync --locked --project speech
	uv sync --locked --project evals/speech

# --- quality --------------------------------------------------------------------

check: lint test ## lint, then every test suite

lint: ## black --check and ruff, with the project config
	$(PY) -m black --config src/pyproject.toml --check $(LINTED)
	$(PY) -m ruff check --config src/pyproject.toml $(LINTED)

format: ## black and ruff --fix, with the project config
	$(PY) -m black --config src/pyproject.toml $(LINTED)
	$(PY) -m ruff check --config src/pyproject.toml --fix $(LINTED)

test: test-app test-speech test-frontend ## all three suites

test-app: ## the app suite (no network, models or database)
	$(PY) -m pytest -q

test-speech: ## the speech service suite (its own uv project)
	cd speech && uv run python -m pytest -q

test-frontend: ## the browser modules, under node
	node --test tests/frontend/*.test.mjs

# --- images -----------------------------------------------------------------------

build: ## build every image, the speech service included
	$(COMPOSE) --profile voice build

build-app: ## rebuild only the app image (10-15 min on the external drive)
	$(COMPOSE) build fastapi

build-speech: ## rebuild only the speech service image
	$(COMPOSE) --profile voice build speech

# --- the stack ----------------------------------------------------------------------

up: ## start the stack (without the speech container)
	$(COMPOSE) up -d

up-app: ## recreate the app container: picks up a new image or a changed env/.env.app
	$(COMPOSE) up -d --no-deps fastapi

down: ## stop the stack (volumes are kept)
	$(COMPOSE) --profile voice down

restart-app: up-app ## alias of up-app

ps: ## containers and their health
	@docker ps --format '{{.Names}}\t{{.Status}}' | grep -v basir | sort

logs: ## follow the app's log
	docker logs -f --tail 100 fastapi-app

health: ## the app through nginx
	@curl -s -o /dev/null -w "/base/health %{http_code}\n" http://localhost:$${NGINX_PORT:-8081}/base/health

nginx-reload: ## re-read services/nginx/gateway.conf without a restart
	docker exec nginx nginx -t && docker exec nginx nginx -s reload

# --- voice mode -----------------------------------------------------------------------

voice: ## speech service on the host with the GPU, port 8090 (blocks)
	SPEECH_MODELS_DIR="$(SPEECH_MODELS_DIR)" SPEECH_PORT=$(SPEECH_PORT) bash speech/run-host.sh

voice-arabic-model: ## one-time: convert the Arabic-dialectal Whisper into the models folder (~3.2 GB download)
	SPEECH_MODELS_DIR="$(SPEECH_MODELS_DIR)" bash speech/convert_arabic_whisper.sh

voice-docker: ## speech service in Docker instead (CPU only, port 8000 inside the network)
	$(COMPOSE) --profile voice up -d --build speech

voice-docker-down: ## stop the speech container
	$(COMPOSE) --profile voice stop speech

voice-health: ## is the host speech service ready?
	@curl -s localhost:$(SPEECH_PORT)/health || echo "not running on :$(SPEECH_PORT)"

voice-check: ## is the app set up for voice, and can it reach the speech service?
	@echo "SPEECH_PROVIDER=$$(docker exec fastapi-app printenv SPEECH_PROVIDER)"
	@echo "SPEECH_URL=$$(docker exec fastapi-app printenv SPEECH_URL)"
	@echo "VOICE_CHAT_MODEL=$$(docker exec fastapi-app printenv VOICE_CHAT_MODEL)"
	@docker exec fastapi-app python -c "import os, sys, urllib.request; u = os.environ.get('SPEECH_URL', ''); p = os.environ.get('SPEECH_PROVIDER', ''); \
	sys.exit('voice mode is off: set SPEECH_PROVIDER=local and SPEECH_URL in Docker/env/.env.app, then make up-app') if not (p and u) else None; \
	print(u + '/health ->', urllib.request.urlopen(u + '/health', timeout=5).read().decode()[:160])"

# --- docs ------------------------------------------------------------------------------

uml: ## render every PlantUML diagram to PNG
	bash software_engineering/render.sh
