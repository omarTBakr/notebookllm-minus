"""Download the public evaluation datasets into evals/datasets/ (git-ignored).

    uv run --project evals python evals/fetch_datasets.py                 # all three
    uv run --project evals python evals/fetch_datasets.py financebench

| Dataset      | Holds                                                   | Licence      |
| ------------ | ------------------------------------------------------- | ------------ |
| mmlongbench  | MMLongBench-Doc: 135 PDFs, 1,082 questions              | CC BY-NC 4.0 |
| financebench | FinanceBench open sample: 84 filings, 150 questions     | CC BY-NC 4.0 |
| miracl_ar    | MIRACL Arabic dev: queries and human-judged passages    | Apache 2.0   |

The first two may not be used commercially, so nothing they contain is
committed here: this script fetches them from their own repositories.

A file already there at its full size is skipped, so a stopped run can be
started again. Every dataset ends as the same shape, `questions.jsonl` with one
row per question, so the evaluations do not care where a question came from:

    {"id", "question", "answer", "documents": [...], "pages": [...],
     "answerable", "format", "evidence", "split", "group"}

`pages` are 1-based page numbers in the PDF, and `split` is "tune" or "test".
"""

from __future__ import annotations

import argparse
import ast
import gzip
import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

import httpx

HERE = Path(__file__).parent
DATASETS = HERE / "datasets"
AGENT = {"User-Agent": "dataset-fetch"}

MMLONG = "mayubo2333/MMLongBench-Doc"
FINANCE = "patronus-ai/financebench"
MIRACL = "https://huggingface.co/datasets/miracl/miracl/resolve/main/miracl-v1.0-ar"
MIRACL_CORPUS = "https://huggingface.co/datasets/miracl/miracl-corpus/resolve/main/miracl-corpus-v1.0-ar"

#: Documents whose questions choose the settings; the rest are only ever scored.
TUNE_DOCUMENTS = 27
MIRACL_QUERIES = 300


def raw(repo: str, path: str) -> str:
    return f"https://raw.githubusercontent.com/{repo}/main/{quote(path)}"


def tree(client: httpx.Client, repo: str) -> dict[str, int]:
    """Path -> size of every file in a GitHub repository."""
    response = client.get(f"https://api.github.com/repos/{repo}/git/trees/main", params={"recursive": 1})
    response.raise_for_status()
    return {item["path"]: item["size"] for item in response.json()["tree"] if item["type"] == "blob"}


def download(client: httpx.Client, url: str, target: Path, size: int | None = None) -> None:
    if target.is_file() and (size is None or target.stat().st_size == size):
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    with client.stream("GET", url) as response:
        response.raise_for_status()
        with part.open("wb") as out:
            for block in response.iter_bytes():
                out.write(block)
    if size is not None and part.stat().st_size != size:
        raise OSError(f"{url}: got {part.stat().st_size} bytes, expected {size}")
    part.rename(target)


def download_all(client: httpx.Client, jobs: list[tuple[str, Path, int]]) -> None:
    with ThreadPoolExecutor(4) as pool:
        for number, _ in enumerate(pool.map(lambda job: download(client, *job), jobs), start=1):
            if number % 20 == 0 or number == len(jobs):
                print(f"  {number}/{len(jobs)} files", flush=True)


def write_questions(folder: Path, rows: list[dict]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "questions.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    print(f"  {len(rows)} questions, {sum(r['split'] == 'tune' for r in rows)} of them for tuning")


def tuning_documents(names: set[str], count: int) -> set[str]:
    """A fixed choice of documents that no one picked: the lowest name hashes."""
    return set(sorted(names, key=lambda name: hashlib.sha256(name.encode()).hexdigest())[:count])


def mmlongbench(client: httpx.Client, folder: Path) -> None:
    samples = client.get(raw(MMLONG, "data/samples.json")).raise_for_status().json()
    sizes = tree(client, MMLONG)
    names = {row["doc_id"] for row in samples}
    download_all(
        client,
        [
            (raw(MMLONG, f"data/documents/{name}"), folder / "documents" / name, sizes[f"data/documents/{name}"])
            for name in sorted(names)
        ],
    )

    tune = tuning_documents(names, TUNE_DOCUMENTS)
    write_questions(
        folder,
        [
            {
                "id": f"mmlong-{number:04}",
                "question": row["question"],
                "answer": row["answer"],
                "documents": [row["doc_id"]],
                "pages": [[row["doc_id"], int(page)] for page in ast.literal_eval(row["evidence_pages"])],
                "answerable": row["answer"] != "Not answerable",
                "format": row["answer_format"],
                "evidence": sorted(ast.literal_eval(row["evidence_sources"])),
                "split": "tune" if row["doc_id"] in tune else "test",
                "group": row["doc_type"],
            }
            for number, row in enumerate(samples)
        ],
    )


def financebench(client: httpx.Client, folder: Path) -> None:
    text = client.get(raw(FINANCE, "data/financebench_open_source.jsonl")).raise_for_status().text
    samples = [json.loads(line) for line in text.splitlines() if line.strip()]
    sizes = tree(client, FINANCE)
    names = sorted({row["doc_name"] for row in samples} | {e["doc_name"] for r in samples for e in r["evidence"]})
    download_all(
        client,
        [
            (raw(FINANCE, f"pdfs/{name}.pdf"), folder / "documents" / f"{name}.pdf", sizes[f"pdfs/{name}.pdf"])
            for name in names
        ],
    )
    write_questions(
        folder,
        [
            {
                "id": row["financebench_id"],
                "question": row["question"],
                "answer": row["answer"],
                "documents": sorted({f"{e['doc_name']}.pdf" for e in row["evidence"]} | {f"{row['doc_name']}.pdf"}),
                # evidence_page_num is 0-based in the source file.
                "pages": sorted({(f"{e['doc_name']}.pdf", int(e["evidence_page_num"]) + 1) for e in row["evidence"]}),
                "answerable": True,
                "format": row["question_type"],
                "evidence": [],
                "split": "test",
                "group": row["company"],
            }
            for row in samples
        ],
    )


def miracl_ar(client: httpx.Client, folder: Path) -> None:
    """Queries with a judged-relevant passage, over every passage a person judged.

    The full corpus is two million passages. The judged ones are the hard
    pool: they are what real search systems returned for these questions, so
    the wrong ones look right.
    """
    topics = client.get(f"{MIRACL}/topics/topics.miracl-v1.0-ar-dev.tsv").raise_for_status().text
    qrels = client.get(f"{MIRACL}/qrels/qrels.miracl-v1.0-ar-dev.tsv").raise_for_status().text
    questions = dict(line.split("\t", 1) for line in topics.splitlines() if line.strip())

    judged: dict[str, dict[str, int]] = {}
    for line in qrels.splitlines():
        query, _, passage, relevant = line.split("\t")
        judged.setdefault(query, {})[passage] = int(relevant)

    usable = [q for q, marks in judged.items() if any(marks.values()) and q in questions]
    chosen = sorted(usable, key=lambda q: hashlib.sha256(q.encode()).hexdigest())[:MIRACL_QUERIES]
    wanted = {passage for query in chosen for passage in judged[query]}

    passages = {}
    for number in range(5):
        shard = folder / "corpus" / f"docs-{number}.jsonl.gz"
        download(client, f"{MIRACL_CORPUS}/docs-{number}.jsonl.gz", shard)
        with gzip.open(shard, "rt", encoding="utf-8") as lines:
            for line in lines:
                row = json.loads(line)
                if row["docid"] in wanted:
                    passages[row["docid"]] = row
        print(f"  corpus part {number + 1}/5, {len(passages)}/{len(wanted)} passages found", flush=True)

    (folder / "passages.jsonl").write_text(
        "".join(json.dumps(passages[key], ensure_ascii=False) + "\n" for key in sorted(passages))
    )
    write_questions(
        folder,
        [
            {
                "id": f"miracl-{query}",
                "question": questions[query],
                "answer": None,
                "documents": [],
                "passages": sorted(p for p, relevant in judged[query].items() if relevant),
                "pages": [],
                "answerable": True,
                "format": "passage",
                "evidence": [],
                "split": "tune" if number < MIRACL_QUERIES // 3 else "test",
                "group": "ar",
            }
            for number, query in enumerate(chosen)
        ],
    )


FETCH = {"mmlongbench": mmlongbench, "financebench": financebench, "miracl_ar": miracl_ar}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("names", nargs="*", metavar="dataset", help=f"from: {', '.join(FETCH)} (default: all)")
    names = parser.parse_args().names or list(FETCH)
    if unknown := set(names) - set(FETCH):
        sys.exit(f"unknown dataset(s): {', '.join(sorted(unknown))}")

    with httpx.Client(headers=AGENT, follow_redirects=True, timeout=120) as client:
        for name in names:
            print(name, flush=True)
            FETCH[name](client, DATASETS / name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
