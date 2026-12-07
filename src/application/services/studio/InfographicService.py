"""Infographics: short facts that cite a page, laid out as one tall poster.

Built in two passes, like the report. The batches produce facts -- each with
the number or date it turns on kept apart -- so the poster fills while it is
read. The poster itself needs the whole notebook, so `finalize` sees every fact
at once and asks for an outline: a title, a subtitle, a takeaway, and blocks
(stats, a chart, a timeline, steps, a comparison, points) naming their facts.

Code then decides what the facts can carry (`fit_blocks`). A chart is kept
only when three or more of its facts hold a number in one unit, and its bars
are measured from those numbers by code: a model asked for bar lengths will
draw whatever looks right. A timeline needs three dates and is sorted here. A
block that does not fit becomes a list of points rather than a wrong picture.

Then code checks the words (`check_poster`) with the slide deck's helpers: the
language asked for, no number the facts never gave, headlines short enough to
read. If anything is found the outline is asked for once more with the
problems listed, and the outline with fewer problems is kept. Whatever is left
is settled by code -- a title with an invented number gives way to the first
block's heading -- because a poster is one glance and a second repair round
would cost more than it buys.

What is stored: the facts that made it onto the poster, block by block, each
with ``block`` (its block's index) and ``block_type``; a chart or stat fact
also carries ``number`` and ``unit``, a comparison fact its ``side``. The first
item carries the header (``info_title``, ``info_subtitle``, ``info_takeaway``,
``info_language``) and ``info_blocks``, for the reason ReportService gives for
``report_title``. How it looks is the viewer's business (infographic_svg.js),
in the slide deck's themes.
"""

import re
from collections import Counter
from dataclasses import dataclass, field

from data.models import InfoFactSet, InfographicOutline
from shared.enums import ArtifactKind
from shared.exceptions import StructuredOutputError
from shared.utils import get_logger, get_settings

from ..llm.structured_generation import generate_structured
from .ArtifactService import ArtifactService
from .text_checks import new_numbers, number_values, unit_of, wrong_language

logger = get_logger(__name__)

#: Facts the outline call is shown, and characters of each one.
MAX_FACTS = 120
FACT_PREVIEW_CHARS = 160

#: Blocks on one poster, besides the closing "more from your sources".
MAX_BLOCKS = 6
#: Facts a block of each type holds at most, and needs at least.
MOST = {"stats": 4, "chart": 8, "timeline": 6, "steps": 6, "compare": 6, "points": 6}
LEAST = {"stats": 2, "chart": 3, "timeline": 3, "steps": 3, "compare": 4, "points": 1}
#: Facts a side of a comparison holds at least, and at most.
SIDE_LEAST, SIDE_MOST = 2, 3

#: Words a headline may run to before it stops reading at a glance.
WORDS_MAX = {"title": 10, "heading": 6, "subtitle": 20, "takeaway": 25}

HEADER_FIELDS = ("info_title", "info_subtitle", "info_takeaway", "info_language", "info_blocks")

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_YEAR = re.compile(r"(?<!\d)(1[5-9]\d\d|20\d\d)(?!\d)")
_BARE_YEAR = re.compile(r"\s*(?:1[5-9]|20)\d\d\s*")


class InfographicService(ArtifactService):
    schema = InfoFactSet
    prompt_key = "infographic_prompt"
    field = "facts"
    kind = ArtifactKind.INFOGRAPHIC
    # One fact is short; a poster wants many to choose from.
    items_per_batch = 6

    async def finalize(self, client, parser, items: list[dict]) -> list[dict] | None:
        if not items:
            return None

        considered = items[:MAX_FACTS]
        facts = "\n".join(
            parser.get("studio", "infographic_fact_prompt", {"num": num, "text": fact_line(item)})
            for num, item in enumerate(considered, start=1)
        )
        base_prompt = parser.get("studio", "infographic_outline_prompt", {"facts": facts})
        language = getattr(parser, "lang", "") or ""

        outline = await self._outline(client, base_prompt)
        if outline is None:
            # No outline at all: the facts stay, and the viewer draws a list.
            logger.warning("Infographic: no outline could be made; keeping the facts as generated")
            return None

        fit = fit_blocks(outline, considered)
        findings = check_poster(outline, fit, considered, language)
        logger.info(
            "Infographic outline: %d block(s) kept (%s), %d refused, %d fact(s) left over; %d problem(s)",
            len(fit.blocks),
            ", ".join(b.type for b in fit.blocks) or "none",
            len(fit.refused),
            len(fit.leftover),
            len(findings),
        )

        if findings:
            for line in findings:
                logger.info("  problem: %s", line)
            repair = parser.get(
                "studio", "infographic_repair_prompt", {"issues": "\n".join(f"- {line}" for line in findings)}
            )
            second = await self._outline(client, base_prompt + "\n\n" + repair)
            if second is not None:
                second_fit = fit_blocks(second, considered)
                second_findings = check_poster(second, second_fit, considered, language)
                better = len(second_findings) < len(findings)
                logger.info(
                    "Infographic repair: %d -> %d problem(s); keeping the %s outline",
                    len(findings),
                    len(second_findings),
                    "repaired" if better else "first",
                )
                if better:
                    outline, fit, findings = second, second_fit, second_findings

        header = settle(outline, fit, considered, language)
        other = parser.get("studio", "infographic_other_heading")
        return arrange(considered, fit, header, language, other)

    async def _outline(self, client, prompt: str) -> InfographicOutline | None:
        try:
            return await generate_structured(
                client, prompt, InfographicOutline, max_tokens=get_settings().STUDIO_MAX_TOKENS
            )
        except StructuredOutputError as exc:
            logger.warning("Infographic outline failed: %s", exc)
            return None


# --- what a fact holds -------------------------------------------------------------------


def fact_line(item: dict) -> str:
    """A fact as the outline call sees it: its text, then its number or date."""
    detail = [part for part in (item.get("value", ""), item.get("date", "")) if part and part not in item["text"]]
    text = item["text"][:FACT_PREVIEW_CHARS]
    return f"({item.get('kind', 'point')}) {text}" + (f" [{' | '.join(detail)}]" if detail else "")


def number_of(item: dict) -> tuple[float, str] | None:
    """The number a fact turns on, scaled ("$549k" -> 549000), and its unit.

    Read from ``value``; from the text only for a fact labelled a stat. A bare
    year is a date, not a quantity, and is never charted.
    """
    raw = (item.get("value") or "").strip()
    if not raw and item.get("kind") == "stat":
        raw = item.get("text", "")
    if not raw or _BARE_YEAR.fullmatch(raw.translate(_DIGITS)):
        return None
    found = number_values(raw)
    if not found:
        return None
    return found[0][2], unit_of(raw)


def year_of(item: dict) -> int | None:
    """The year a fact is dated by: from ``date``, or from the text of a dated fact."""
    for text in (item.get("date") or "", item.get("text", "") if item.get("kind") == "date" else ""):
        match = _YEAR.search(text.translate(_DIGITS))
        if match:
            return int(match.group(1))
    return None


# --- which blocks the facts can carry -------------------------------------------------------


@dataclass
class Block:
    type: str
    heading: str
    #: 1-based positions in the considered facts, in display order.
    members: list[int]
    left_label: str = ""
    right_label: str = ""
    left: set[int] = field(default_factory=set)


@dataclass
class Fit:
    blocks: list[Block]
    leftover: list[int]
    #: Why a proposed block was not drawn as proposed, for the log and the repair.
    refused: list[str]


def fit_blocks(outline: InfographicOutline, items: list[dict]) -> Fit:
    """Keep each proposed block only if its facts can carry it.

    A fact sits in one block: the first that claims it. A block that does not
    fit becomes points when it still has two facts; otherwise its facts go
    back to the pool, and the pool is what `arrange` closes the poster with.
    """
    claimed: set[int] = set()
    blocks: list[Block] = []
    refused: list[str] = []

    for at, proposed in enumerate(outline.blocks, start=1):
        if len(blocks) >= MAX_BLOCKS:
            refused.append(f"Block {at} ({proposed.heading!r}): the poster already has {MAX_BLOCKS} blocks.")
            break
        wanted = list(dict.fromkeys(list(proposed.left_members) + list(proposed.members)))
        members = [m for m in wanted if 1 <= m <= len(items) and m not in claimed]
        block, why = _fit(proposed, members, items, any(b.type == "stats" for b in blocks))
        if why:
            refused.append(f"Block {at} ({proposed.heading!r}) is a {proposed.type} block, but {why}.")
        if block is None:
            continue
        blocks.append(block)
        claimed.update(block.members)

    leftover = [m for m in range(1, len(items) + 1) if m not in claimed]
    return Fit(blocks, leftover, refused)


def _fit(proposed, members: list[int], items: list[dict], has_stats: bool) -> tuple[Block | None, str]:
    """The block *proposed* becomes, and why it was changed ("" when it was not)."""
    kind, heading = proposed.type, proposed.heading.strip()
    why = ""

    if kind == "stats":
        numbered = [m for m in members if number_of(items[m - 1])]
        if has_stats:
            why = "the poster already has its stats"
        elif len(numbered) < LEAST["stats"]:
            why = f"only {len(numbered)} of its facts hold a number"
        else:
            return Block("stats", heading, numbered[: MOST["stats"]]), ""

    elif kind == "chart":
        units = Counter(number_of(items[m - 1])[1] for m in members if number_of(items[m - 1]))
        unit, count = units.most_common(1)[0] if units else ("", 0)
        if count < LEAST["chart"]:
            why = (
                f"only {count} of its facts hold a number in the same unit; a chart needs {LEAST['chart']}"
                if units
                else "none of its facts holds a number"
            )
        else:
            same = [m for m in members if (number_of(items[m - 1]) or (0, ""))[1] == unit]
            return Block("chart", heading, same[: MOST["chart"]]), ""

    elif kind == "timeline":
        dated = [m for m in members if year_of(items[m - 1]) is not None]
        if len(dated) < LEAST["timeline"]:
            why = f"only {len(dated)} of its facts have a year"
        else:
            dated.sort(key=lambda m: (year_of(items[m - 1]), m))
            return Block("timeline", heading, dated[: MOST["timeline"]]), ""

    elif kind == "steps":
        if len(members) < LEAST["steps"]:
            why = f"it has {len(members)} steps; steps need {LEAST['steps']}"
        else:
            return Block("steps", heading, members[: MOST["steps"]]), ""

    elif kind == "compare":
        chosen = set(proposed.left_members)
        left = [m for m in members if m in chosen][:SIDE_MOST]
        right = [m for m in members if m not in chosen][:SIDE_MOST]
        labels = proposed.left_label.strip() and proposed.right_label.strip()
        if not labels:
            why = "a side has no label"
        elif min(len(left), len(right)) < SIDE_LEAST:
            why = f"its sides hold {len(left)} and {len(right)} facts; each needs {SIDE_LEAST}"
        else:
            return (
                Block(
                    "compare",
                    heading,
                    left + right,
                    proposed.left_label.strip(),
                    proposed.right_label.strip(),
                    set(left),
                ),
                "",
            )

    else:
        if members:
            return Block("points", heading, members[: MOST["points"]]), ""
        return None, "none of its facts is free"

    if len(members) >= 2:
        return Block("points", heading, members[: MOST["points"]]), why + "; drawn as points"
    return None, why


# --- what code checks in the words ---------------------------------------------------------


def _words(text: str) -> int:
    return len(text.split())


def check_poster(outline: InfographicOutline, fit: Fit, items: list[dict], language: str) -> list[str]:
    """Problems code can see in an outline, worded for the repair prompt."""
    problems = list(fit.refused)
    context = "\n".join(f"{i.get('text', '')} {i.get('value', '')} {i.get('date', '')}" for i in items)
    name = {"ar": "Arabic", "en": "English"}.get(language, "")

    texts = [("title", outline.title), ("subtitle", outline.subtitle), ("takeaway", outline.takeaway)]
    for kind, text in texts:
        if not text.strip():
            continue
        if name and wrong_language(text, language):
            problems.append(f"The {kind} is not in {name}: {text!r}.")
        invented = new_numbers(text, context)
        if invented:
            problems.append(f"The {kind} gives {', '.join(invented)}, which no fact gives: {text!r}.")
        if _words(text) > WORDS_MAX[kind]:
            problems.append(f"The {kind} runs to {_words(text)} words; keep it under {WORDS_MAX[kind] + 1}.")

    for at, block in enumerate(fit.blocks, start=1):
        for text in (block.heading, block.left_label, block.right_label):
            if text and name and wrong_language(text, language):
                problems.append(f"Block {at}'s heading or label is not in {name}: {text!r}.")
        if _words(block.heading) > WORDS_MAX["heading"]:
            problems.append(f"Block {at}'s heading runs to {_words(block.heading)} words; keep it short.")

    if len(fit.blocks) < 2:
        problems.append(f"Only {len(fit.blocks)} block(s) could be drawn; give at least two that fit their facts.")
    if len(fit.leftover) > len(items) // 2:
        problems.append(f"{len(fit.leftover)} of {len(items)} facts are in no block.")
    return problems


def settle(outline: InfographicOutline, fit: Fit, items: list[dict], language: str) -> dict[str, str]:
    """The header, with what the checks still object to replaced or left out.

    A title with an invented number or in the wrong language gives way to the
    first block's heading; a subtitle or takeaway with either is dropped.
    """
    context = "\n".join(f"{i.get('text', '')} {i.get('value', '')} {i.get('date', '')}" for i in items)

    def bad(text: str) -> bool:
        return bool(text) and (wrong_language(text, language) or bool(new_numbers(text, context)))

    header = {
        "title": outline.title.strip(),
        "subtitle": outline.subtitle.strip(),
        "takeaway": outline.takeaway.strip(),
    }
    if bad(header["title"]):
        fallback = next((b.heading for b in fit.blocks if not bad(b.heading)), "")
        logger.info("Infographic: title %r replaced by %r", header["title"], fallback)
        header["title"] = fallback
    for kind in ("subtitle", "takeaway"):
        if bad(header[kind]):
            logger.info("Infographic: %s dropped: %r", kind, header[kind])
            header[kind] = ""
    return header


# --- what is stored -------------------------------------------------------------------------


def arrange(items: list[dict], fit: Fit, header: dict, language: str, other: str) -> list[dict] | None:
    """The facts on the poster, block by block, stamped; the header on the first."""
    blocks = list(fit.blocks)
    if fit.leftover:
        closing = fit.leftover[: MOST["points"]]
        blocks.append(Block("points", other, closing))
        dropped = len(fit.leftover) - len(closing)
        if dropped:
            logger.info("Infographic: %d fact(s) left off the poster", dropped)

    arranged = []
    for at, block in enumerate(blocks):
        for member in block.members:
            item = {k: v for k, v in items[member - 1].items() if k not in HEADER_FIELDS}
            item |= {"block": at, "block_type": block.type}
            if block.type == "compare":
                item["side"] = "left" if member in block.left else "right"
            if block.type in ("stats", "chart"):
                number, unit = number_of(item)
                item |= {"number": number, "unit": unit}
            arranged.append(item)

    if not arranged:
        return None

    arranged[0] |= {
        "info_title": header["title"],
        "info_subtitle": header["subtitle"],
        "info_takeaway": header["takeaway"],
        "info_language": language,
        "info_blocks": [
            {"type": b.type, "heading": b.heading, "left_label": b.left_label, "right_label": b.right_label}
            for b in blocks
        ],
    }
    return arranged
