"""Many searches sent in the same instant, to one notebook.

    uv run --project evals python evals/k8s_searches.py --label fixed --sizes 10 20 40

A steady load rarely lines searches up like this; a class told to search now
does. Uses EVAL_EMAIL, EVAL_PASSWORD and LOAD_CHAT_ID.
"""

import argparse
import asyncio
import json
import os
import statistics
import time
from pathlib import Path

import httpx

REPORTS = Path(__file__).parent / "reports" / "k8s"


async def main(args) -> None:
    account = {"email": os.environ["EVAL_EMAIL"], "password": os.environ["EVAL_PASSWORD"]}
    path = f"/nlp/index/search/{os.environ['LOAD_CHAT_ID']}"
    limits = httpx.Limits(max_connections=None)
    results = []

    async with httpx.AsyncClient(base_url=args.host, timeout=90, limits=limits) as client:
        (await client.post("/auth/login", json=account)).raise_for_status()

        async def search(index: int) -> tuple[float, int]:
            began = time.monotonic()
            body = {"text": f"What is the leave policy in year {index}?", "limit": 5}
            code = (await client.post(path, json=body)).status_code
            return time.monotonic() - began, code

        for size in args.sizes:
            answers = await asyncio.gather(*(search(i) for i in range(size)))
            seconds = [t for t, _ in answers]
            results.append(
                {
                    "at_once": size,
                    "failed": sum(code != 200 for _, code in answers),
                    "median_s": round(statistics.median(seconds), 2),
                    "longest_s": round(max(seconds), 2),
                }
            )
            print(args.label, results[-1], flush=True)
            await asyncio.sleep(2)

    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / f"searches_{args.label}.json").write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", required=True)
    parser.add_argument("--host", default="http://localhost:8090")
    parser.add_argument("--sizes", type=int, nargs="+", default=[10, 20, 40])
    asyncio.run(main(parser.parse_args()))
