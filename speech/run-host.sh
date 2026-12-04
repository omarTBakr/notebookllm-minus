#!/usr/bin/env bash
# Run the speech service on this machine rather than in Docker, so Whisper can
# use the GPU when it is free (Docker Desktop on Linux cannot pass one in).
# The app then reaches it at SPEECH_URL=http://host.docker.internal:8090.
#
#   speech/run-host.sh                 models in speech/.models (gitignored)
#   SPEECH_MODELS_DIR=/path speech/run-host.sh
set -euo pipefail
cd "$(dirname "$0")"
uv sync --locked --group cuda --quiet
site=$(uv run --no-sync python -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')
export LD_LIBRARY_PATH="$site/nvidia/cublas/lib:$site/nvidia/cudnn/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export SPEECH_MODELS_DIR="${SPEECH_MODELS_DIR:-$PWD/.models}"
export SPEECH_PORT="${SPEECH_PORT:-8090}"
exec uv run --no-sync python -m speech_service.app
