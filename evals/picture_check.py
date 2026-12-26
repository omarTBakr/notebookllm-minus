"""Does the answer model really read the page pictures it is sent?

    uv run --project src python evals/picture_check.py --model gemma4:e4b

Draws pages whose values are random and appear only in the picture, never in
the passage text, and builds the request with the app's own prompt code. Each
question goes out twice, with the pictures and without them:

- received: the model's own count of input tokens must rise with the pictures;
- used:     the value is right with the pictures and not without them.

The page that holds the answer sits among others, as in a real answer. Needs
Ollama only, not the running app.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import random
import re
import sys
import time
from pathlib import Path

os.environ.setdefault("LANGFUSE_ENABLED", "false")
os.environ.setdefault("LANGFUSE_PROMPTS_ENABLED", "false")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
# The app's classes need its settings to import; the committed examples will do.
for line in (ROOT / "Docker/env.example/.env.app").read_text().splitlines():
    name, separator, value = line.partition("=")
    if separator and name.isidentifier():
        os.environ.setdefault(name, value.split(" #")[0].strip().strip("\"'"))

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from application.prompts.template_parser import TemplateParser  # noqa: E402
from application.providers.chatting.OllamaChatProvider import (  # noqa: E402
    OllamaChatProvider,
)
from application.services.rag.ChatService import ChatService  # noqa: E402

SIZE = (791, 1024)  # a letter page at the app's IMAGE_MAX_SIDE_PX
COLOURS = {"red": "#d03030", "green": "#2f9e44", "blue": "#1c6dd0", "orange": "#f08c00", "purple": "#7b3fb5"}
PLACES = ["Harbour", "Station", "Museum", "Library", "Market"]


def page(title: str):
    image = Image.new("RGB", SIZE, "white")
    draw = ImageDraw.Draw(image)
    draw.text((70, 60), title, fill="black", font=ImageFont.load_default(30))
    return image, draw


def bars(rng):
    image, draw = page("Visitors by place, in thousands")
    values = rng.sample(range(12, 97), len(PLACES))
    for i, (place, value) in enumerate(zip(PLACES, values)):
        x = 80 + i * 130
        draw.rectangle([x, 800 - value * 6, x + 80, 800], fill="#1c6dd0")
        draw.text((x + 22, 762 - value * 6), str(value), fill="black", font=ImageFont.load_default(28))
        draw.text((x - 8, 815), place, fill="black", font=ImageFont.load_default(22))
    i = rng.randrange(len(PLACES))
    return image, f"How many thousand visitors did the {PLACES[i]} have in the chart?", str(values[i])


def table(rng):
    image, draw = page("Staff per site and year")
    font, years = ImageFont.load_default(26), ["2021", "2022", "2023"]
    cells = {(p, y): rng.randrange(110, 990) for p in PLACES for y in years}
    for column, year in enumerate(years):
        draw.text((300 + column * 140, 170), year, fill="black", font=font)
    for row, place in enumerate(PLACES):
        y = 230 + row * 60
        draw.line([70, y - 12, 720, y - 12], fill="grey")
        draw.text((80, y), place, fill="black", font=font)
        for column, year in enumerate(years):
            draw.text((300 + column * 140, y), str(cells[place, year]), fill="black", font=font)
    place, year = rng.choice(PLACES), rng.choice(years)
    return image, f"How many staff did the {place} have in {year}?", str(cells[place, year])


def colour(rng):
    image, draw = page("Lines of the tram network")
    names = rng.sample(list(COLOURS), 4)
    for i, name in enumerate(names):
        draw.line([250, 220 + i * 120, 700, 220 + i * 120], fill=COLOURS[name], width=18)
        draw.text((70, 205 + i * 120), f"{PLACES[i]} line", fill="black", font=ImageFont.load_default(26))
    i = rng.randrange(4)
    return image, f"What colour is the {PLACES[i]} line on the map?", names[i]


def count(rng):
    image, draw = page("Parking places at the depot")
    number = rng.randrange(3, 8)
    for i in range(number):
        x, y = 90 + (i % 4) * 165, 220 + (i // 4) * 200
        draw.ellipse([x, y, x + 110, y + 110], fill="#f08c00")
    return image, "How many orange circles are drawn on the depot page?", str(number)


KINDS = {"chart": bars, "table": table, "colour": colour, "count": count}
WORDS = {"3": "three", "4": "four", "5": "five", "6": "six", "7": "seven"}


def is_right(reply: str, expected: str) -> bool:
    text = re.sub(r"\[[\d, ]+\]", " ", reply.lower())
    return any(re.search(rf"\b{re.escape(form)}\b", text) for form in {expected, WORDS.get(expected, expected)})


def png(image) -> tuple[bytes, str]:
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue(), "image/png"


class Counting(OllamaChatProvider):
    """The app's provider, remembering the input size the model reported."""

    def _log_usage(self, input_tokens, output_tokens):
        self.input_tokens = input_tokens
        super()._log_usage(input_tokens, output_tokens)


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--model", default="gemma4:e4b")
    parser.add_argument("--base-url", default="http://localhost:11434")
    parser.add_argument("--rounds", type=int, default=4, help="questions of each kind")
    parser.add_argument("--pages", type=int, default=5, help="pictures per question; one holds the answer")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    rng, prompts = random.Random(args.seed), TemplateParser(lang="en", default_lang="en")
    client = Counting(model_id=args.model, base_url=args.base_url, thinking=False, num_ctx=16384)
    chat = ChatService(generation_client=client, nlp_controller=None, vision=True)

    rows = []
    for number in range(args.rounds * len(KINDS)):
        kind = list(KINDS)[number % len(KINDS)]
        target, question, expected = KINDS[kind](rng)
        # The others are of other kinds, so only one page can answer.
        others = [k for k in KINDS if k != kind]
        drawn = [KINDS[others[i % len(others)]](rng)[0] for i in range(args.pages - 1)]
        place = rng.randrange(args.pages)
        drawn.insert(place, target)
        hits = [
            {
                "id": str(i),
                "text": f"This page of the yearly report shows a figure. Section {i + 1}.",
                "metadata": {"source": "report.pdf"},
                "page_label": str(i + 10),
            }
            for i in range(args.pages)
        ]
        labels = [
            prompts.get("rag", "page_image_label", {"page": i + 10, "documents": f"[{i + 1}]"})
            for i in range(args.pages)
        ]
        row = {"kind": kind, "question": question, "expected": expected, "place": place + 1}
        for name, shown in (("with", True), ("without", False)):
            system, user = chat.build_prompt(question, hits, [], "en")
            bare = len(user)
            if shown:
                user = chat._with_labels(prompts, user, labels)
            started = time.monotonic()
            reply = await client.generate_text(
                prompt=user,
                chat_history=[client.construct_message("system", system)],
                max_tokens=200,
                temperature=0.0,
                **({"images": [png(image) for image in drawn]} if shown else {}),
            )
            row[name] = {
                "reply": reply,
                "right": is_right(reply, expected),
                "cited": f"[{place + 1}]" in reply,
                "tokens": client.input_tokens,
                "note_chars": len(user) - bare,
                "seconds": round(time.monotonic() - started, 1),
            }
        rows.append(row)
        print(f"{kind:7} want {expected:>6} | with: {reply_line(row['with'])} | without: {reply_line(row['without'])}")

    # What the note itself costs in tokens, at a generous 3 characters each,
    # is not counted as a picture.
    added = [(r["with"]["tokens"] - r["without"]["tokens"] - r["with"]["note_chars"] / 3) / args.pages for r in rows]
    summary = {
        "model": args.model,
        "questions": len(rows),
        "pages_per_question": args.pages,
        "tokens_added_per_picture_at_least": round(min(added)),
        "right_with_pictures": sum(r["with"]["right"] for r in rows),
        "right_without_pictures": sum(r["without"]["right"] for r in rows),
        "cited_the_right_page": sum(r["with"]["cited"] for r in rows),
        "by_kind": {k: f"{sum(r['with']['right'] for r in rows if r['kind'] == k)}/{args.rounds}" for k in KINDS},
    }
    print(json.dumps(summary, indent=2))
    if args.out:
        args.out.write_text(json.dumps({"summary": summary, "rows": rows}, indent=2, ensure_ascii=False))

    received = summary["tokens_added_per_picture_at_least"] > 50
    used = summary["right_with_pictures"] >= 0.75 * len(rows) and summary["right_without_pictures"] <= 0.25 * len(rows)
    print(f"received: {'yes' if received else 'NO'}, used: {'yes' if used else 'NO'}")
    return 0 if received and used else 1


def reply_line(result: dict) -> str:
    return f"{'ok ' if result['right'] else 'NO '}{result['reply'].strip()[:60]!r}"


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
