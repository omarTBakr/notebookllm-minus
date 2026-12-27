"""Upload many PDFs at once to the app on the k8s/ cluster, and time each stage.

    uv run --project evals python evals/k8s_burst.py --label one --workers 1
    uv run --project evals python evals/k8s_burst.py --label auto --autoscale

Each PDF goes into a notebook of its own, as if from that many people. The
stage times come from the app's own task table, read inside the cluster:
"read" is a document parsed and stored, "indexed" is its vectors stored too.
Reading is CPU work, so more worker copies can help; embedding is one model on
one graphics card, so they cannot.
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from notebook_client import NotebookClient

HERE = Path(__file__).parent
CLUSTER = HERE.parent / "k8s" / "cluster.sh"
MOST_BYTES = 9_000_000  # the app accepts 10 MB


def kubectl(*args: str) -> str:
    command = [str(CLUSTER), "kubectl", "-n", "notebookllm", *args]
    done = subprocess.run(command, capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(f"kubectl {args[0]}: {done.stderr.strip()[-300:]}")
    return done.stdout


def query(sql: str) -> list[list[str]]:
    out = kubectl("exec", "postgres-0", "--", "psql", "-U", "postgres", "-d", "notebookllm-minus", "-AtF,", "-c", sql)
    return [line.split(",") for line in out.splitlines() if line]


def restarts() -> int:
    """Times a reader copy was killed or crashed, over the copies there are now."""
    path = "jsonpath={.items[*].status.containerStatuses[0].restartCount}"
    return sum(int(n) for n in kubectl("get", "pods", "-l", "app=worker-process", "-o", path).split())


def ready_workers() -> int:
    return int(kubectl("get", "deploy", "worker-process", "-o", "jsonpath={.status.readyReplicas}") or 0)


def set_scaling(workers: int | None) -> None:
    """A fixed number of reader copies, or autoscaling from one when None."""
    subprocess.run([str(CLUSTER), "autoscale", "off"], check=True, capture_output=True)
    kubectl("scale", "deploy", "worker-process", f"--replicas={workers or 1}")
    while ready_workers() != (workers or 1):
        time.sleep(1)
    if workers is None:
        subprocess.run([str(CLUSTER), "autoscale", "on"], check=True, capture_output=True)
        time.sleep(15)


def documents(count: int) -> list[Path]:
    """*count* MMLongBench PDFs, evenly spread by size, the same ones every time."""
    found = (HERE / "datasets" / "mmlongbench" / "documents").glob("*.pdf")
    usable = sorted((p for p in found if p.stat().st_size < MOST_BYTES), key=lambda p: (p.stat().st_size, p.name))
    return [usable[i * len(usable) // count] for i in range(count)]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default="http://localhost:8090")
    parser.add_argument("--label", required=True)
    parser.add_argument("--files", type=int, default=20)
    parser.add_argument("--timeout", type=float, default=1500)
    scaling = parser.add_mutually_exclusive_group(required=True)
    scaling.add_argument("--workers", type=int)
    scaling.add_argument("--autoscale", action="store_true")
    args = parser.parse_args()

    set_scaling(None if args.autoscale else args.workers)

    client = NotebookClient(args.base_url)
    client.sign_in(f"burst-{uuid.uuid4().hex[:10]}@example.com", uuid.uuid4().hex)
    paths = documents(args.files)
    chats = [client.create_notebook(path.stem[:60]) for path in paths]

    seen, crashes, stop = [], [restarts()], threading.Event()

    def watch() -> None:
        while not stop.wait(3):
            seen.append((round(time.monotonic() - started, 1), ready_workers()))
            crashes.append(restarts())

    started = time.monotonic()
    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    with ThreadPoolExecutor(len(paths)) as pool:
        list(pool.map(client.upload, chats, paths))
    uploaded = time.monotonic() - started

    ids = ",".join(f"'{chat}'" for chat in chats)
    stages = f"""
        select project_id,
               extract(epoch from max(completed_at) filter (where task_name not like '%index%')
                                  - (select min(created_at) from task_executions where project_id in ({ids}))),
               extract(epoch from max(completed_at)
                                  - (select min(created_at) from task_executions where project_id in ({ids}))),
               count(*) filter (where status = 'SUCCESS'), count(*) filter (where status = 'FAILURE'), count(*)
        from task_executions where project_id in ({ids}) group by project_id"""
    while True:
        rows = query(stages)
        settled = [r for r in rows if int(r[3]) + int(r[4]) == int(r[5])]
        if len(settled) == len(paths) or any(int(r[4]) for r in rows):
            break
        if time.monotonic() - started > args.timeout:
            break
        time.sleep(3)
    stop.set()

    good = [r for r in rows if int(r[3]) == int(r[5])]
    read, indexed = [float(r[1]) for r in good], [float(r[2]) for r in good]
    result = {
        "label": args.label,
        "documents": len(paths),
        "finished": len(good),
        "upload_s": round(uploaded, 1),
        "all_read_s": round(max(read), 1),
        "median_read_s": round(statistics.median(read), 1),
        "all_indexed_s": round(max(indexed), 1),
        "median_indexed_s": round(statistics.median(indexed), 1),
        "most_workers": max((n for _, n in seen), default=0),
        "reader_crashes": max(crashes) - crashes[0],
        "workers_over_time": [s for i, s in enumerate(seen) if i == 0 or s[1] != seen[i - 1][1]],
    }
    out = HERE / "reports" / "k8s"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"burst_{args.label}.json").write_text(json.dumps(result, indent=1))
    print(json.dumps(result))


if __name__ == "__main__":
    main()
