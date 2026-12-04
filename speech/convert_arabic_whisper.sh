#!/usr/bin/env bash
# Convert oddadmix's Arabic-dialectal Whisper (large-v3-turbo fine-tune) to
# CTranslate2 into the speech models folder. Run once; the speech service then
# transcribes Arabic with it (stt.WhisperTranscriber).
#
#   SPEECH_MODELS_DIR=... speech/convert_arabic_whisper.sh     (make voice-arabic-model)
#
# Downloads ~3.2 GB (the float32 weights) and runs torch + transformers +
# ctranslate2 in a throwaway uv environment; nothing is installed in the
# speech service itself. The repositories and revisions are pinned in
# speech_service/catalog.py.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
models="${SPEECH_MODELS_DIR:-$here/.models}"
pin() { "$here/.venv/bin/python" -c "from speech_service import catalog; print(catalog.$1)" 2>/dev/null || (cd "$here" && uv run python -c "from speech_service import catalog; print(catalog.$1)"); }

repo="$(cd "$here" && pin ARABIC_WHISPER_REPO)"
revision="$(cd "$here" && pin ARABIC_WHISPER_REVISION)"
tokenizer_repo="$(cd "$here" && pin ARABIC_WHISPER_TOKENIZER_REPO)"
tokenizer_revision="$(cd "$here" && pin ARABIC_WHISPER_TOKENIZER_REVISION)"
out="$models/$(cd "$here" && pin ARABIC_WHISPER_DIRNAME)"

if [ -f "$out/model.bin" ]; then
  echo "already converted: $out"
  exit 0
fi

work="$models/.convert-arabic-whisper"
mkdir -p "$work"
export HF_HOME="$work/hf"

cd "$work"
uv run --no-project --python 3.12 \
  --index https://download.pytorch.org/whl/cpu --index-strategy unsafe-best-match \
  --with torch --with "transformers>=4.45,<5" --with "ctranslate2>=4.4" --with huggingface_hub \
  python - "$repo" "$revision" "$tokenizer_repo" "$tokenizer_revision" "$out" <<'PY'
import sys
from pathlib import Path

from huggingface_hub import hf_hub_download, snapshot_download
import ctranslate2.converters as converters

repo, revision, tokenizer_repo, tokenizer_revision, out = sys.argv[1:]
weights = Path(snapshot_download(repo, revision=revision, allow_patterns=["config.json", "generation_config.json", "model.safetensors"]))
local = Path("local"); local.mkdir(exist_ok=True)
for name in ("config.json", "generation_config.json", "model.safetensors"):
    link = local / name
    if link.exists() or link.is_symlink():
        link.unlink()
    link.symlink_to(weights / name)
# The base model's tokenizer: same vocabulary, in a format the converter reads.
for name in ("tokenizer.json", "tokenizer_config.json", "vocab.json", "merges.txt", "added_tokens.json",
             "special_tokens_map.json", "normalizer.json", "preprocessor_config.json"):
    (local / name).write_bytes(Path(hf_hub_download(tokenizer_repo, name, revision=tokenizer_revision)).read_bytes())
partial = Path(out + ".part")
converters.TransformersConverter(str(local), copy_files=["tokenizer.json", "preprocessor_config.json"]).convert(
    str(partial), quantization="float16", force=True)
partial.rename(out)
print("converted:", out)
PY
rm -rf "$work"
