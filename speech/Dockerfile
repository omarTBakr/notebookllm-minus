# The speech service (voice mode): Whisper large-v3-turbo for speech to text,
# Piper and Kokoro voices for text to speech, Silero VAD. CPU only: Docker
# Desktop on Linux cannot pass an NVIDIA GPU into a container, so for the GPU
# run speech/run-host.sh on the host instead and point SPEECH_URL at it.
#
# Build context is speech/ alone, so the build never scans the whole repository.
# Models are not in the image: they download into the `speech_models` volume
# on first start (about 2 GB) and are checked against catalog.py's pins.

ARG PYTHON_IMAGE=python:3.12-slim

FROM ${PYTHON_IMAGE} AS builder
COPY --from=ghcr.io/astral-sh/uv:0.11.32 /uv /bin/
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0
WORKDIR /app
# --no-default-groups: neither the test tools nor the CUDA libraries.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-install-project --no-default-groups

FROM ${PYTHON_IMAGE}
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY speech_service ./speech_service
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    SPEECH_MODELS_DIR=/models \
    HF_HUB_DISABLE_TELEMETRY=1
EXPOSE 8000
CMD ["python", "-m", "speech_service.app"]
