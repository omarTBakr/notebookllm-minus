"""How long browsing takes while many people sign in at the same moment.

    uv run --project evals python evals/k8s_signins.py --label before

Browsers ask for a page every half second for the whole run. Part of the way in,
--signins people sign in together. Uses EVAL_EMAIL and EVAL_PASSWORD.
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


def summary(seconds: list[float]) -> dict:
    ordered = sorted(seconds)
    return {
        "requests": len(ordered),
        "median_ms": round(statistics.median(ordered) * 1000),
        "p95_ms": round(ordered[int(len(ordered) * 0.95) - 1] * 1000),
        "longest_ms": round(ordered[-1] * 1000),
    }


async def main(args) -> None:
    account = {"email": os.environ["EVAL_EMAIL"], "password": os.environ["EVAL_PASSWORD"]}
    limits = httpx.Limits(max_connections=None)
    calls: list[tuple[float, float, int]] = []

    async with httpx.AsyncClient(base_url=args.host, timeout=60, limits=limits) as client:
        (await client.post("/auth/login", json=account)).raise_for_status()
        start = time.monotonic()

        async def browse(index: int) -> None:
            await asyncio.sleep(index / args.browsers / 2)
            while time.monotonic() - start < args.seconds:
                began = time.monotonic()
                code = (await client.get("/auth/me")).status_code
                calls.append((began - start, time.monotonic() - began, code))
                await asyncio.sleep(0.5)

        async def sign_in() -> tuple[float, int]:
            began = time.monotonic()
            async with httpx.AsyncClient(base_url=args.host, timeout=60) as own:
                code = (await own.post("/auth/login", json=account)).status_code
            return time.monotonic() - began, code

        browsers = [asyncio.create_task(browse(i)) for i in range(args.browsers)]
        await asyncio.sleep(args.quiet)
        storm_began = time.monotonic() - start
        signed_in = await asyncio.gather(*(sign_in() for _ in range(args.signins)))
        storm_ended = time.monotonic() - start
        await asyncio.gather(*browsers)

    # A page counts as during the sign-ins if any part of its wait was.
    during = [t for began, t, _ in calls if began < storm_ended and began + t > storm_began]
    quiet = [t for began, t, _ in calls if began + t <= storm_began]
    result = {
        "label": args.label,
        "browsing_before": summary(quiet),
        "browsing_during": summary(during),
        "signins": summary([t for t, _ in signed_in]),
        "failed_browsing": sum(code != 200 for *_, code in calls),
        "failed_signins": sum(code != 200 for _, code in signed_in),
    }
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / f"signins_{args.label}.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", required=True)
    parser.add_argument("--host", default="http://localhost:8090")
    parser.add_argument("--browsers", type=int, default=30)
    parser.add_argument("--signins", type=int, default=100)
    parser.add_argument("--quiet", type=float, default=6)
    parser.add_argument("--seconds", type=float, default=30)
    asyncio.run(main(parser.parse_args()))
