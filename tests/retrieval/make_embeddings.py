"""Embed corpus.json with the default model, through a local Ollama.

    python tests/retrieval/make_embeddings.py

Run it after changing corpus.json. The vectors are stored so that the check
needs no model: half precision, base64, about 2 KB each.
"""

import base64
import json
import struct
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
MODEL = "bge-m3"


def main() -> None:
    corpus = json.loads((HERE / "corpus.json").read_text())
    texts = [row["text"] for row in corpus["passages"] + corpus["questions"]]
    request = urllib.request.Request(
        "http://localhost:11434/api/embed",
        json.dumps({"model": MODEL, "input": texts}).encode(),
        {"Content-Type": "application/json"},
    )
    vectors = json.load(urllib.request.urlopen(request, timeout=300))["embeddings"]
    packed = {t: base64.b64encode(struct.pack(f"<{len(v)}e", *v)).decode() for t, v in zip(texts, vectors)}
    (HERE / "embeddings.json").write_text(json.dumps({"model": MODEL, "vectors": packed}, ensure_ascii=False, indent=0))


if __name__ == "__main__":
    main()
