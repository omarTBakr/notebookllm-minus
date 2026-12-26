"""Score the app's written answers on MMLongBench-Doc and FinanceBench.

    uv run --project evals python evals/answer_eval.py ask   mmlongbench --model local/gemma4:e4b
    uv run --project evals python evals/answer_eval.py grade mmlongbench --model local/gemma4:e4b
    uv run --project evals python evals/answer_eval.py report mmlongbench --model local/gemma4:e4b

Three steps, so the answer model and the judge never need the GPU together.
Every answer and every grade is written as it arrives: a stopped run continues
where it was, and nothing is asked twice. Notebooks come from retrieval_eval.py.

Each question is asked without the notebook's earlier questions. The judge must
not be the model that answered; `grade` refuses that. `sample` prints verdicts
to check by hand, chosen the same way every time.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from grading import NOT_ANSWERABLE, Judge, rule_score
from notebook_client import NotebookClient, NotebookError
from ragas_eval import load_env
from retrieval_eval import REPORTS, group_of, prepare, progress, read_rows

HERE = Path(__file__).parent


def read_done(path: Path) -> dict[str, dict]:
    if not path.is_file():
        return {}
    return {row["id"]: row for row in map(json.loads, path.read_text().splitlines())}


def each(rows: list[dict], work, path: Path, workers: int) -> None:
    """Run *work* on every row not yet in *path*, saving each result at once."""
    done = read_done(path)
    todo = [row for row in rows if row["id"] not in done]
    print(f"{len(rows) - len(todo)} already done, {len(todo)} to go", flush=True)
    lock, finished = threading.Lock(), 0

    def run(row):
        nonlocal finished
        result = work(row)
        with lock:
            finished += 1
            # An error is not written, so the next run tries that question again.
            if result.get("error"):
                print(f"  {row['id']}: {result['error'][:200]}", flush=True)
            else:
                with path.open("a") as out:
                    out.write(json.dumps({"id": row["id"], **result}, ensure_ascii=False) + "\n")
            if finished % 10 == 0 or finished == len(todo):
                print(progress(finished, len(todo)), flush=True)

    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(run, todo))


def ask(args, rows: list[dict], answers: Path) -> None:
    client = NotebookClient(args.base_url)
    client.sign_in(os.environ["EVAL_EMAIL"], os.environ["EVAL_PASSWORD"])
    notebooks = prepare(client, args.dataset, rows, args.label, args.index_timeout)
    for notebook in notebooks.values():
        client.set_answer_model(notebook["chat_id"], args.model)

    def one(row: dict) -> dict:
        notebook = notebooks[group_of(args.dataset, row)]
        scope = [notebook["sources"][row["documents"][0]]] if args.dataset == "mmlongbench" else None
        try:
            answer = client.ask(notebook["chat_id"], row["question"], asset_ids=scope, use_history=False)
        except (NotebookError, OSError) as exc:
            return {"error": str(exc)}
        if answer.error or not answer.text:
            return {"error": answer.error or "empty answer"}
        return {"answer": answer.text, "citations": answer.citations, "seconds": round(answer.total_s, 1)}

    each(rows, one, answers, args.workers)


def grade(args, rows: list[dict], answers: Path, grades: Path) -> None:
    if args.judge in args.model:
        sys.exit(f"{args.judge} wrote these answers; choose another judge")
    judge = Judge(args.judge, args.judge_base_url)
    replies = read_done(answers)

    def one(row: dict) -> dict:
        reply = replies[row["id"]]["answer"]
        try:
            if args.dataset == "financebench":
                return judge.verdict(row["question"], row["answer"], reply)
            short = judge.extract(row["question"], reply, row["format"])
        except Exception as exc:  # noqa: BLE001
            return {"error": f"judge: {exc}"}
        return {"extracted": short, "score": rule_score(row["answer"], short, row["format"])}

    each([row for row in rows if row["id"] in replies], one, grades, args.judge_workers)


def report(args, rows: list[dict], answers: Path, grades: Path) -> None:
    graded, replies = read_done(grades), read_done(answers)
    kept = [(row, graded[row["id"]]) for row in rows if row["id"] in graded]
    if not kept:
        sys.exit("nothing graded yet")
    seconds = sorted(replies[row["id"]]["seconds"] for row, _ in kept)
    out = {"dataset": args.dataset, "split": args.split, "model": args.model, "judge": args.judge}
    out |= {"questions": len(rows), "graded": len(kept), "median_seconds": seconds[len(seconds) // 2]}

    if args.dataset == "financebench":
        for verdict in ("correct", "wrong", "refused"):
            out[verdict] = round(sum(g["verdict"] == verdict for _, g in kept) / len(kept), 4)
    else:
        share = lambda pairs: round(sum(g["score"] for _, g in pairs) / len(pairs), 4) if pairs else None  # noqa: E731
        answerable = [(r, g) for r, g in kept if r["answerable"]]
        impossible = [(r, g) for r, g in kept if not r["answerable"]]
        claims = [(r, g) for r, g in kept if g["extracted"] != NOT_ANSWERABLE]
        precision = sum(g["score"] for _, g in claims) / len(claims) if claims else 0.0
        recall = sum(g["score"] for _, g in answerable) / len(answerable) if answerable else 0.0
        out["accuracy"] = share(kept)
        out["f1"] = round(2 * precision * recall / (precision + recall), 4) if precision + recall else 0.0
        out["answerable"] = {"questions": len(answerable), "accuracy": share(answerable)}
        out["honest_refusals"] = {"questions": len(impossible), "share": share(impossible)}
        refused = sum(g["extracted"] == NOT_ANSWERABLE for _, g in answerable)
        out["wrong_refusals"] = round(refused / len(answerable), 4) if answerable else None
        kinds = sorted({kind for r, _ in answerable for kind in r["evidence"]})
        out["by_evidence"] = {
            re.sub(r"\s*\(.*", "", kind): {
                "questions": sum(kind in r["evidence"] for r, _ in answerable),
                "accuracy": share([(r, g) for r, g in answerable if kind in r["evidence"]]),
            }
            for kind in kinds
        }
    text = json.dumps(out, indent=2, ensure_ascii=False)
    grades.with_name(grades.name.replace("grades_", "result_").replace(".jsonl", ".json")).write_text(text)
    print(text)


def sample(rows: list[dict], answers: Path, grades: Path, count: int) -> None:
    graded, replies = read_done(grades), read_done(answers)
    chosen = sorted((r for r in rows if r["id"] in graded), key=lambda r: hashlib.sha256(r["id"].encode()).hexdigest())
    for row in chosen[:count]:
        grade_ = {key: value for key, value in graded[row["id"]].items() if key != "id"}
        print(f"\n### {row['id']}\nQ: {row['question']}\nREFERENCE: {row['answer']}\nGRADE: {grade_}")
        print(f"REPLY: {replies[row['id']]['answer'][:1200]}")


def main() -> int:
    load_env(HERE / ".env")
    env = os.environ.get
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("step", choices=["ask", "grade", "report", "sample"])
    parser.add_argument("dataset", choices=["mmlongbench", "financebench"])
    parser.add_argument("--model", required=True, help="the answer model, as the app names it: local/gemma4:e4b")
    parser.add_argument("--split", choices=["tune", "test", "all"], default="tune")
    parser.add_argument("--label", default="default", help="which notebooks to use, as in retrieval_eval.py")
    parser.add_argument("--run", default="", help="a name for a changed setup, so its answers are kept apart")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--workers", type=int, default=2, help="questions asked at the same time")
    parser.add_argument("--judge", default="qwen3.5:9b")
    parser.add_argument("--judge-workers", type=int, default=2)
    parser.add_argument("--judge-base-url", default=env("RAGAS_JUDGE_BASE_URL", "http://localhost:11434"))
    parser.add_argument("--base-url", default=env("EVAL_BASE_URL", "http://localhost:8081"))
    parser.add_argument("--index-timeout", type=int, default=3600)
    args = parser.parse_args()

    rows = read_rows(args.dataset, args.split)[: args.limit]
    parts = [args.dataset, args.split, args.label, args.run, re.sub(r"[^\w.]+", "-", args.model)]
    name = "_".join(part for part in parts if part)
    REPORTS.mkdir(parents=True, exist_ok=True)
    answers, grades = REPORTS / f"answers_{name}.jsonl", REPORTS / f"grades_{name}.jsonl"

    if args.step == "ask":
        ask(args, rows, answers)
    elif args.step == "grade":
        grade(args, rows, answers, grades)
    elif args.step == "report":
        report(args, rows, answers, grades)
    else:
        sample(rows, answers, grades, args.limit or 50)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except NotebookError as exc:
        sys.exit(str(exc))
