"""Score search on the public datasets, with no judge model.

    uv run --project evals python evals/fetch_datasets.py
    uv run --project evals python evals/retrieval_eval.py mmlongbench                 # the tuning documents
    uv run --project evals python evals/retrieval_eval.py financebench --split test
    uv run --project evals python evals/retrieval_eval.py miracl_ar --setups vector,hybrid

People marked which pages (or, in MIRACL, which passages) hold each answer, so
a search is right when it returns text from one of them. That makes a run
quick, free and repeatable, which a judge model is not.

| Score     | Means                                                             |
| --------- | ----------------------------------------------------------------- |
| recall@k  | share of the marked pages found in the first k passages           |
| hit@k     | share of questions with at least one marked page in the first k   |
| MRR       | 1 / the rank of the first right passage, averaged                 |

Each setup is asked through POST /nlp/index/search on the running stack, so
one indexed notebook is compared with itself. Notebooks are made on the first
run and remembered in evals/reports/notebooks.json; `--label` keeps separate
ones, for a stack that indexes differently (another embedding model, titles).

MMLongBench asks about one named document, so its searches are limited to that
source. A FinanceBench question searches every filing of its company, and has
to find the right year itself.
"""

from __future__ import annotations

import argparse
import csv
import filecmp
import json
import os
import re
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from notebook_client import NotebookClient, NotebookError
from ragas_eval import load_env

HERE = Path(__file__).parent
DATASETS = HERE / "datasets"
REPORTS = HERE / "reports"
NOTEBOOKS = REPORTS / "notebooks.json"

SETUPS = {
    "vector": {"hybrid": False, "rerank": False},
    "hybrid": {"hybrid": True, "rerank": False},
    "vector+rerank": {"hybrid": False, "rerank": True},
    "hybrid+rerank": {"hybrid": True, "rerank": True},
}
#: MMLongBench-Doc publishes digitalmeasurementframework….pdf a second time under
#: this name, so the PDF its 10 questions ask about is missing. Left out before
#: the test questions were first asked.
WRONG_FILE = "dr-vorapptchapter1emissionsources-121120210508-phpapp02_95.pdf"

#: Files read at the same time.
TOGETHER = 3

CUTS = (5, 20)
DEPTH = max(CUTS)

Target = tuple[str, int | str]


def read_rows(dataset: str, split: str) -> list[dict]:
    path = DATASETS / dataset / "questions.jsonl"
    if not path.is_file():
        sys.exit(f"{path} does not exist; run evals/fetch_datasets.py {dataset}")
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    return [row for row in rows if split in ("all", row["split"]) and WRONG_FILE not in row["documents"]]


# --- notebooks ---------------------------------------------------------------------------


def group_of(dataset: str, row: dict) -> str:
    """The notebook a question is asked in."""
    return row["group"] if dataset == "financebench" else dataset


def passages_table(folder: Path) -> Path:
    """MIRACL's passages as one spreadsheet, whose rows the app keeps apart."""
    table = folder / "passages.csv"
    if not table.is_file():
        with table.open("w", newline="", encoding="utf-8") as out:
            writer = csv.writer(out)
            writer.writerow(["العنوان", "النص"])
            for line in (folder / "passages.jsonl").read_text().splitlines():
                passage = json.loads(line)
                writer.writerow([passage["title"], " ".join(passage["text"].split())])
    return table


def documents_for(dataset: str, rows: list[dict]) -> dict[str, list[Path]]:
    folder = DATASETS / dataset
    if dataset == "miracl_ar":
        return {dataset: [passages_table(folder)]}
    needed = defaultdict(set)
    for row in rows:
        needed[group_of(dataset, row)] |= set(row["documents"])
    return {group: [folder / "documents" / name for name in sorted(names)] for group, names in needed.items()}


def with_copies(sources: dict[str, str], paths: list[Path]) -> dict[str, str]:
    """*sources*, plus the files the app did not store because it had the same bytes."""
    copies = {}
    for path in paths:
        if path.name in sources:
            continue
        for twin in path.parent.iterdir():
            if twin.name in sources and filecmp.cmp(path, twin, shallow=False):
                copies[path.name] = sources[twin.name]
    return sources | copies


def prepare(client: NotebookClient, dataset: str, rows: list[dict], label: str, timeout: int) -> dict[str, dict]:
    """The notebooks these questions need, filled with whatever is still missing."""
    known = json.loads(NOTEBOOKS.read_text()) if NOTEBOOKS.is_file() else {}
    mine = known.setdefault(label, {}).setdefault(dataset, {})
    REPORTS.mkdir(parents=True, exist_ok=True)

    groups = documents_for(dataset, rows)
    ready = {}
    for number, (group, paths) in enumerate(sorted(groups.items()), start=1):
        if group not in mine:
            title = f"eval {label} {group}"[:80]
            chat_id = client.create_notebook(title, "ar" if dataset == "miracl_ar" else "en")
            mine[group] = {"chat_id": chat_id, "read": []}
        notebook = mine[group]
        chat_id = notebook["chat_id"]

        waiting = [path for path in paths if path.name not in notebook["read"]]
        for start in range(0, len(waiting), TOGETHER):
            batch = waiting[start : start + TOGETHER]
            started = time.monotonic()
            for path in batch:
                client.upload(chat_id, path)
            client.wait_until_indexed(chat_id, timeout=timeout)
            # Only now, so that a stopped run never counts a half-read file.
            notebook["read"] += [path.name for path in batch]
            NOTEBOOKS.write_text(json.dumps(known, indent=2))
            print(
                f"  notebook {number}/{len(groups)}: {sum(p.name in notebook['read'] for p in paths)}/{len(paths)} files read, "
                f"the last {len(batch)} in {time.monotonic() - started:.0f}s",
                flush=True,
            )
        ready[group] = {"chat_id": chat_id, "sources": with_copies(client.sources(chat_id), paths)}
    return ready


# --- scoring -----------------------------------------------------------------------------


class Locator:
    """The page or row of a passage, asked once each and kept on disk."""

    def __init__(self, client: NotebookClient, path: Path) -> None:
        self.client = client
        self.path = path
        self.known = json.loads(path.read_text()) if path.is_file() else {}

    def __call__(self, chat_id: str, hit: dict) -> int | None:
        asset_id, order = hit["metadata"].get("asset_id"), hit["metadata"].get("chunk_order")
        key = f"{asset_id}:{order}"
        if key not in self.known:
            place = self.client.locate(chat_id, asset_id, order)
            self.known[key] = place["row"] if place.get("row") is not None else place.get("page_number")
        return self.known[key]

    def save(self) -> None:
        self.path.write_text(json.dumps(self.known))


def score(found: list[Target], wanted: set[Target]) -> dict[str, float]:
    ranks = [rank for rank, target in enumerate(found, start=1) if target in wanted]
    out = {"mrr": 1 / ranks[0] if ranks else 0.0}
    for cut in CUTS:
        out[f"recall@{cut}"] = len(set(found[:cut]) & wanted) / len(wanted)
        out[f"hit@{cut}"] = float(bool(ranks) and ranks[0] <= cut)
    return out


def averages(records: list[dict], setup: str) -> dict[str, float]:
    kept = [record["setups"][setup] for record in records]
    return {name: round(sum(r[name] for r in kept) / len(kept), 4) for name in kept[0]} if kept else {}


def progress(done: int, total: int) -> str:
    filled = round(20 * done / total)
    return f"{'█' * filled}{'░' * (20 - filled)} {done}/{total}"


def main() -> int:
    load_env(HERE / ".env")
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("dataset", choices=["mmlongbench", "financebench", "miracl_ar"])
    parser.add_argument("--split", choices=["tune", "test", "all"], default="tune")
    parser.add_argument("--setups", default="vector,hybrid", help=f"from: {', '.join(SETUPS)}")
    parser.add_argument("--label", default="default", help="which set of notebooks to use")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--prepare-only", action="store_true", help="upload and index, then stop")
    parser.add_argument("--base-url", default=os.environ.get("EVAL_BASE_URL", "http://localhost:8081"))
    parser.add_argument("--index-timeout", type=int, default=3600)
    args = parser.parse_args()

    setups = args.setups.split(",")
    if unknown := set(setups) - set(SETUPS):
        sys.exit(f"unknown setup(s): {', '.join(sorted(unknown))}")

    rows = read_rows(args.dataset, args.split)
    client = NotebookClient(args.base_url)
    client.sign_in(os.environ["EVAL_EMAIL"], os.environ["EVAL_PASSWORD"])
    notebooks = prepare(client, args.dataset, rows, args.label, args.index_timeout)
    if args.prepare_only:
        return 0

    # Questions with nothing to find (their answer is "not in the document").
    rows = [row for row in rows if row["pages"] or row.get("passages")][: args.limit]
    order = {}
    if args.dataset == "miracl_ar":
        lines = (DATASETS / args.dataset / "passages.jsonl").read_text().splitlines()
        # The header is row 1 of the file.
        order = {json.loads(line)["docid"]: number for number, line in enumerate(lines, start=2)}

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = REPORTS / f"retrieval_{args.dataset}_{args.label}_{args.split}_{stamp}.json"
    locate = Locator(client, REPORTS / f"places_{args.label}.json")
    records, seconds = [], defaultdict(list)

    for number, row in enumerate(rows, start=1):
        notebook = notebooks[group_of(args.dataset, row)]
        # The question's own documents last: of two names for one file, its is right.
        own = {name: notebook["sources"][name] for name in row["documents"]}
        names = {asset_id: name for name, asset_id in [*notebook["sources"].items(), *own.items()]}
        if order:
            wanted = {("passages.csv", order[passage]) for passage in row["passages"]}
        else:
            wanted = {(name, page) for name, page in row["pages"]}
        scope = [notebook["sources"][row["documents"][0]]] if args.dataset == "mmlongbench" else None

        record = {"id": row["id"], "group": row["group"], "evidence": row["evidence"], "setups": {}, "found": {}}
        for setup in setups:
            started = time.monotonic()
            hits = client.search(notebook["chat_id"], row["question"], DEPTH, scope, **SETUPS[setup])
            seconds[setup].append(time.monotonic() - started)
            found = [(names.get(h["metadata"].get("asset_id"), "?"), locate(notebook["chat_id"], h)) for h in hits]
            record["setups"][setup] = score(found, wanted)
            record["found"][setup] = found
        records.append(record)

        if number % 25 == 0 or number == len(rows):
            print(progress(number, len(rows)), flush=True)
            locate.save()

    parts = {"all": records}
    for kind in sorted({kind for record in records for kind in record["evidence"]}):
        parts[re.sub(r"\s*\(.*", "", kind)] = [r for r in records if kind in r["evidence"]]
    summary = {
        "dataset": args.dataset,
        "split": args.split,
        "label": args.label,
        "run": stamp,
        "questions": len(records),
        "scores": {part: {s: averages(rs, s) for s in setups} | {"questions": len(rs)} for part, rs in parts.items()},
        "median_seconds": {s: round(sorted(v)[len(v) // 2], 3) for s, v in seconds.items()},
    }
    out.write_text(json.dumps({"summary": summary, "records": records}, ensure_ascii=False, indent=1))

    for part, scores in summary["scores"].items():
        print(f"\n{part} ({scores['questions']} questions)")
        for setup in setups:
            print(f"  {setup:14}" + "  ".join(f"{name} {value:.3f}" for name, value in scores[setup].items()))
    print(f"\nmedian seconds per search: {summary['median_seconds']}\n{out}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except NotebookError as exc:
        sys.exit(str(exc))
