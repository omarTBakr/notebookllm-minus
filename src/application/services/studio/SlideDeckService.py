"""Slide decks: short bullets that cite a page, laid out as designed slides.

Built in two passes, like the report. The batches produce one-line bullets, so
the deck fills while it is read. The slides themselves -- which topic each
bullet belongs to, each slide's headline and layout, the deck's title and its
takeaways -- need the whole notebook, so `finalize` sees every bullet at once,
asks for an outline, and stamps each item with its slide.

Then the deck is critiqued, up to STUDIO_SLIDES_REVIEW_ROUNDS times. The
critique scores the deck on a rubric and returns *edits* -- retitle slide 3,
rewrite bullet 7, move bullet 4 to slide 2 -- which code applies after
checking each one (`apply_edits`). It does not ask for a new outline. That is
the difference from the first version, whose free-text feedback made the
outline call redo the whole deck each round: a small model then changed
something else every time and the reviewer never ran out of complaints. Edits
converge, because each round starts from the deck the last one left.

A round ends the loop when the deck scores well (average >= `GOOD_ENOUGH`),
when no edit survives the checks, or when the edits repeat last round's. Code
checks the structure first; a structural fault (too many slides, bullets left
off every slide) is the one thing that sends the outline back, once.

Layouts: the outline proposes one per slide (bullets, stat, image, compare,
quote) and `fit_layout` keeps it only if the content fits -- a stat needs a
number that is in one of the slide's bullets, an image slide needs a figure
from the documents. Figures come from the chunks the bullets cite: an image
chunk, or the figure a text chunk was linked to at ingest.

What is stored: the bullets, each with ``slide`` (its slide's title). The first
item of each slide carries ``slide_info`` (layout, kicker, notes, stat, column
labels, figure); the first item of the deck carries ``deck_title``,
``deck_subtitle`` and ``deck_takeaways``, for the reason ReportService gives
for ``report_title``: every item in a set cites a chunk. How it looks is
slide_theme.py's business, shared by the viewer and the .pptx.
"""

import copy
import re
from dataclasses import dataclass, field

from data.models import SlideCritique, SlideOutline, SlidePointSet
from data.models.artifact.slides import EDIT_OPS, LAYOUTS, Finding
from shared.enums import ArtifactKind
from shared.exceptions import StructuredOutputError
from shared.utils import get_logger, get_settings

from ..llm.structured_generation import generate_structured
from .ArtifactService import ArtifactService
from .slide_theme import CAPACITY

logger = get_logger(__name__)

#: Bullets the outline call is shown, and characters of each one.
MAX_OUTLINE_POINTS = 200
POINT_PREVIEW_CHARS = 160
SOURCE_PREVIEW_CHARS = 300

#: Bullets on a plain slide before it spills onto the next.
MAX_BULLETS = CAPACITY["bullets"]

#: What code asks of an outline before a reviewer sees it.
MAX_SLIDES = 10
MIN_TAKEAWAYS = 3

#: The reviewer may drop at most this share of the bullets: a review that
#: empties the deck is a broken review, not a strict one. Half was too much:
#: gemma4 asked to drop 22 of 39 well-sourced bullets on the demo notebook.
MAX_DROP_SHARE = 0.25

#: Edits taken from one critique; the prompt asks for at most this many.
MAX_EDITS = 8

#: Average rubric score (1-5) at which the deck is good enough to stop.
GOOD_ENOUGH = 4.0

#: Figures put on slides, at most, and the longest text each part may hold.
MAX_FIGURES = 4
LIMITS = {"title": 80, "kicker": 140, "bullet": 160, "takeaway": 160, "quote": 140}

DECK_FIELDS = ("deck_title", "deck_subtitle", "deck_takeaways", "deck_language")

#: The blueprint the critic judges a deck against: rule id -> (the score area
#: it belongs to, what it asks). The review prompts spell every rule out in
#: their own language with these ids; code measures the ones it can
#: (`blueprint_check`) and tells the critic, which then has to fix them.
BLUEPRINT = {
    "D1": ("flow", "overview first, details grouped by theme, implications last"),
    "D2": ("focus", "no two slides make the same point"),
    "D3": ("takeaways", "3 to 5 takeaways, each a conclusion, never a copy of one bullet"),
    "S1": ("headlines", "the title is a claim stating the point, at most eight words"),
    "S2": ("headlines", "the kicker adds context and never repeats the title"),
    "S3": ("focus", "one idea per slide"),
    "S4": ("focus", "2 to 5 bullets per slide"),
    "S5": ("focus", "the layout fits the content"),
    "B1": ("concise", "one fact, at most twelve words"),
    "B2": ("concise", "bullets on a slide are parallel"),
    "B3": ("concise", "no bullet repeats another"),
    "B4": ("fidelity", "every number and name is supported by the source"),
    "B5": ("concise", "no filler such as 'the document says'"),
    "L1": ("language", "every text is in the deck's language"),
}

#: What code measures, with some slack over what the prompt asks: a title of
#: nine words is not worth a round, one of fourteen is.
TITLE_WORDS_MAX = 10
BULLET_WORDS_MAX = 16
#: Word overlap (Jaccard) at which two texts say the same thing.
SIMILAR = 0.7

#: Kept on each item only while the deck is being made: the source's summary
#: (for the reviewer), the cited chunk's kind and the figure it links to.
SOURCE = "source_summary"
WORKING = (SOURCE, "chunk_kind", "linked_image")


class SlideDeckService(ArtifactService):
    schema = SlidePointSet
    prompt_key = "slides_prompt"
    field = "points"
    kind = ArtifactKind.SLIDE_DECK
    items_per_batch = 4

    def _make_citable(self, items: list[dict], by_number: dict, batch_size: int) -> list[dict]:
        """As for every kind, plus what the deck needs later: the source's
        summary for the reviewer, and whether the source is (or shows) a figure."""
        for item in items:
            chunk = by_number.get(item.get("chunk_order"))
            if chunk is None:
                continue
            if getattr(chunk, "summary", None):
                item[SOURCE] = chunk.summary[:SOURCE_PREVIEW_CHARS]
            metadata = getattr(chunk, "chunk_metadata", None) or {}
            if metadata.get("kind") == "image":
                item["chunk_kind"] = "image"
            linked = [n for n in metadata.get("linked_images") or [] if isinstance(n, int)]
            if linked:
                item["linked_image"] = linked[0]
        return super()._make_citable(items, by_number, batch_size)

    async def finalize(self, client, parser, items: list[dict]) -> list[dict] | None:
        if not items:
            return None

        settings = get_settings()
        rounds = settings.STUDIO_SLIDES_REVIEW_ROUNDS
        considered = items[:MAX_OUTLINE_POINTS]
        points = "\n".join(
            parser.get("studio", "slides_point_prompt", {"num": num, "text": item["bullet"][:POINT_PREVIEW_CHARS]})
            for num, item in enumerate(considered, start=1)
        )
        low, high = slide_range(len(considered))
        base_prompt = parser.get(
            "studio", "slides_outline_prompt", {"points": points, "min_slides": low, "max_slides": high}
        )

        outline = await self._outline(client, base_prompt)
        if outline is None:
            # No outline at all: the bullets stay, unarranged.
            logger.warning("Slide deck: no outline could be made; keeping the bullets as generated")
            return strip_working(items)

        # The one thing that sends the outline back: a structure code can see
        # is wrong. Edits cannot fix eleven slides or half the bullets missing.
        problems = check_outline(outline, len(considered)) if rounds else []
        if problems:
            logger.info("Slide deck: outline has structural problems, asking once more: %s", " | ".join(problems))
            feedback = parser.get(
                "studio", "slides_feedback_prompt", {"issues": "\n".join(f"- {line}" for line in problems)}
            )
            outline = await self._outline(client, base_prompt + "\n\n" + feedback) or outline

        other = parser.get("studio", "slides_other_slide")
        draft = Draft.from_outline(outline, items, other)
        consolidate(draft, items, other)
        pick_figures(draft, items)
        fit_layouts(draft, items)

        language = getattr(parser, "lang", "") or ""
        previous: set | None = None
        history: list[str] = []
        for round_no in range(1, rounds + 1):
            measured = blueprint_check(draft, items, language, other)
            critique = await self._critique(client, parser, draft, items, measured, history)
            if critique is None:
                break

            score = critique.scores.average()
            edits = critique.edits[:MAX_EDITS]
            draft, applied, rejected = apply_edits(draft, edits, items, language)
            fit_layouts(draft, items)
            left = blueprint_check(draft, items, language, other)

            logger.info(
                "Slide deck critique round %d/%d: score %.1f (%s); measured %d -> %d; critic found %s; "
                "%d edit(s) applied, %d rejected",
                round_no,
                rounds,
                score,
                ", ".join(f"{k} {v}" for k, v in critique.scores.model_dump().items()),
                len(measured),
                len(left),
                ", ".join(f.rule for f in critique.findings) or "nothing",
                len(applied),
                len(rejected),
            )
            for line in applied:
                logger.info("  applied: %s", line)
            for line in rejected:
                logger.info("  rejected: %s", line)
            history = [f"applied: {line}" for line in applied] + [f"rejected: {line}" for line in rejected]

            keys = {edit_key(edit) for edit in edits}
            if score >= GOOD_ENOUGH and not left:
                logger.info("Slide deck critique: meets the blueprint after round %d", round_no)
                break
            if not applied:
                logger.info("Slide deck critique: no usable edits in round %d; keeping this deck", round_no)
                break
            if keys == previous:
                logger.info("Slide deck critique: round %d repeated the last edits; keeping this deck", round_no)
                break
            previous = keys

        unmet = blueprint_check(draft, items, language, other)
        if unmet:
            logger.info("Slide deck: %d measured blueprint problem(s) left: %s", len(unmet), render_checks(unmet))

        arranged = arrange(draft, items)
        if arranged and language:
            arranged[0]["deck_language"] = language
        return arranged

    async def _outline(self, client, prompt: str) -> SlideOutline | None:
        try:
            return await generate_structured(client, prompt, SlideOutline, max_tokens=get_settings().STUDIO_MAX_TOKENS)
        except StructuredOutputError as exc:
            logger.warning("Slide deck outline failed: %s", exc)
            return None

    async def _critique(
        self,
        client,
        parser,
        draft: "Draft",
        items: list[dict],
        measured: list | None = None,
        history: list[str] | None = None,
    ) -> SlideCritique | None:
        """The critic's findings, scores and edits, or None when it could not give them."""
        prompt = parser.get(
            "studio",
            "slides_review_prompt",
            {
                "deck": render_for_review(draft, items),
                "checks": render_checks(measured or []),
                "history": "\n".join(f"- {line}" for line in history or []) or "- (first round)",
            },
        )
        try:
            return await generate_structured(client, prompt, SlideCritique, max_tokens=get_settings().STUDIO_MAX_TOKENS)
        except StructuredOutputError as exc:
            logger.warning("Slide deck critique failed; keeping the deck as it is: %s", exc)
            return None


# --- the deck while it is being made ---------------------------------------------


@dataclass
class DraftSlide:
    title: str
    members: list[int]
    layout: str = "bullets"
    kicker: str = ""
    notes: str = ""
    stat_value: str = ""
    stat_label: str = ""
    left_label: str = ""
    right_label: str = ""
    left: list[int] = field(default_factory=list)
    quote_member: int = 0
    figure: dict | None = None
    #: The layout the outline (or an edit) asked for, kept so a slide that
    #: gains a figure later can still become what was asked.
    wanted: str = "bullets"


@dataclass
class Draft:
    """The deck between the outline and the stored items.

    Bullets are named by their 1-based position in the items, the numbers the
    outline and the critic see. ``texts`` holds rewritten bullets.
    """

    title: str
    subtitle: str
    slides: list[DraftSlide]
    takeaways: list[str]
    texts: dict[int, str] = field(default_factory=dict)
    dropped: set[int] = field(default_factory=set)

    @classmethod
    def from_outline(cls, outline: SlideOutline, items: list[dict], other: str) -> "Draft":
        """Members are 1-based positions in *items*; a number out of range is
        ignored and a bullet claimed twice stays on its first slide. Bullets no
        slide claims go on *other* rather than disappearing: each cites a page."""
        placed: set[int] = set()
        slides: list[DraftSlide] = []
        titles: set[str] = set()
        for topic in outline.slides:
            members = []
            for n in topic.members:
                if 1 <= n <= len(items) and n not in placed:
                    placed.add(n)
                    members.append(n)
            title = topic.title.strip()
            if not members or title.casefold() in titles:
                # An empty slide, or a title already used: its bullets fall to
                # the slide for loose bullets below.
                placed.difference_update(members)
                continue
            titles.add(title.casefold())
            slides.append(
                DraftSlide(
                    title=title,
                    members=members,
                    layout=topic.layout,
                    wanted=topic.layout,
                    kicker=topic.kicker,
                    notes=topic.notes,
                    stat_value=topic.stat_value,
                    stat_label=topic.stat_label,
                    left_label=topic.left_label,
                    right_label=topic.right_label,
                    left=[n for n in topic.left if n in members],
                    quote_member=topic.quote_member if topic.quote_member in members else 0,
                )
            )

        loose = [n for n in range(1, len(items) + 1) if n not in placed]
        if loose:
            logger.info("Slide deck: %d of %d bullet(s) placed on %r", len(loose), len(items), other)
            slides.append(DraftSlide(title=other, members=loose))

        return cls(
            title=outline.title.strip(),
            subtitle=outline.subtitle.strip(),
            slides=slides,
            takeaways=list(outline.takeaways),
        )

    def text(self, items: list[dict], n: int) -> str:
        return self.texts.get(n) or items[n - 1].get("bullet", "")

    def order(self) -> list[int]:
        """The bullets in the order the deck shows them. The critic numbers
        bullets 1..N in this order (gemma4 counts down the page, not by the
        bullets' places in the generated list), and code maps them back."""
        return [n for slide in self.slides for n in slide.members if n not in self.dropped]

    def slide_of(self, n: int) -> DraftSlide | None:
        return next((s for s in self.slides if n in s.members), None)

    def remove_member(self, slide: DraftSlide, n: int) -> None:
        slide.members.remove(n)
        if n in slide.left:
            slide.left.remove(n)
        if slide.quote_member == n:
            slide.quote_member = 0
        if not slide.members:
            self.slides.remove(slide)


def consolidate(draft: Draft, items: list[dict], other: str) -> None:
    """Repair what the outline left undone, by source document.

    gemma4 does not always follow the structural feedback: on the demo notebook
    the second outline still had eight one-bullet slides and left 13 of 38
    bullets on no slide. A one-bullet slide joins the slide with the most
    bullets from the same document that has room, and so does a loose bullet;
    what finds no such slide stays where it was.
    """

    def asset(n: int):
        return items[n - 1].get("asset_id")

    def home(n: int, leaving: DraftSlide) -> DraftSlide | None:
        rooms = [
            s
            for s in draft.slides
            if s is not leaving
            and s.title != other
            and len(s.members) < CAPACITY.get(s.layout, MAX_BULLETS)
            and any(asset(m) == asset(n) for m in s.members)
        ]
        return max(rooms, key=lambda s: (sum(asset(m) == asset(n) for m in s.members), -len(s.members)), default=None)

    def move(n: int, source: DraftSlide, target: DraftSlide) -> None:
        draft.remove_member(source, n)
        target.members.append(n)

    merged = placed = 0
    for slide in list(draft.slides):
        if slide in draft.slides and slide.title != other and len(slide.members) == 1:
            target = home(slide.members[0], slide)
            if target:
                move(slide.members[0], slide, target)
                merged += 1
    loose = next((s for s in draft.slides if s.title == other), None)
    for n in list(loose.members if loose else []):
        target = home(n, loose)
        if target:
            move(n, loose, target)
            placed += 1
    if merged or placed:
        logger.info(
            "Slide deck: merged %d one-bullet slide(s) and placed %d loose bullet(s) by source document",
            merged,
            placed,
        )


# --- checks ------------------------------------------------------------------------


def slide_range(bullet_count: int) -> tuple[int, int]:
    """How many topic slides a deck of *bullet_count* bullets should have.

    At most one per two bullets, so no slide is left holding one: eight
    bullets on seven slides is what gemma4 made of a small notebook when the
    prompt only said "3 to 10".
    """
    high = max(1, min(MAX_SLIDES, bullet_count // 2))
    return min(3, high), high


def check_outline(outline: SlideOutline, bullet_count: int) -> list[str]:
    """What code can see is wrong with an outline's structure, as instructions."""
    problems = []
    _, high = slide_range(bullet_count)
    if len(outline.slides) > high:
        problems.append(f"Use at most {high} topic slides for {bullet_count} bullets; merge related topics.")
    single = [s.title for s in outline.slides if len(s.members) == 1]
    if len(outline.slides) > 1 and single:
        problems.append("These slides have only one bullet; merge each into a related slide: " + "; ".join(single))
    if len(outline.takeaways) < MIN_TAKEAWAYS:
        problems.append(f"Give at least {MIN_TAKEAWAYS} takeaways.")
    claimed = {m for s in outline.slides for m in s.members if 1 <= m <= bullet_count}
    missing = bullet_count - len(claimed)
    if missing > bullet_count // 4:
        problems.append(f"{missing} bullets are on no slide; put every bullet on exactly one slide.")
    return problems


_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٬٫", "01234567890123456789,.")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_NAME = re.compile(r"\b[A-Z][A-Za-z]{2,}")


def numbers_in(text: str) -> set[str]:
    return set(_NUMBER.findall(text.translate(_DIGITS)))


_SCALED = re.compile(
    r"(\d+(?:[.,]\d+)*)\s*(thousand|million|billion|bn|k|m|b|ألف|آلاف|مليون|ملايين|مليار)?(?![a-z])",
    re.IGNORECASE,
)
_SCALE = {
    "k": 1e3,
    "thousand": 1e3,
    "ألف": 1e3,
    "آلاف": 1e3,
    "m": 1e6,
    "million": 1e6,
    "مليون": 1e6,
    "ملايين": 1e6,
    "b": 1e9,
    "bn": 1e9,
    "billion": 1e9,
    "مليار": 1e9,
}


def _number(digits: str) -> float | None:
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", digits):
        digits = digits.replace(",", "")
    try:
        return float(digits.replace(",", "."))
    except ValueError:
        return None


def number_values(text: str) -> list[tuple[str, float, float]]:
    """Each number in *text*: as written, its value, and its value with the
    scale word after it ("$549k" -> 549 and 549000)."""
    found = []
    for match in _SCALED.finditer(text.translate(_DIGITS)):
        value = _number(match.group(1))
        if value is not None:
            scale = _SCALE.get((match.group(2) or "").casefold(), 1)
            found.append((match.group(0).strip(), value, value * scale))
    return found


def new_numbers(new: str, context: str) -> list[str]:
    """Numbers in *new* whose value *context* never gives, in any spelling:
    "549,000", "$549k" and "٥٤٩ ألف" are one number."""
    known = [v for _, plain, scaled in number_values(context) for v in (plain, scaled)]

    def seen(value: float) -> bool:
        return any(abs(value - k) <= 0.005 * max(abs(k), 1) for k in known)

    return sorted({raw for raw, plain, scaled in number_values(new) if not (seen(scaled) or seen(plain))})


def new_facts(new: str, context: str) -> list[str]:
    """Numbers and capitalised names in *new* that *context* does not contain.

    The guard on a rewrite: shortening a bullet is welcome, adding a figure or
    a name its source never gave is a hallucination with a citation on it.
    The first word is skipped -- it is capitalised for being first.
    """
    found = new_numbers(new, context)
    lowered = context.casefold()
    words = _NAME.findall(new)
    first = new.strip().split(" ", 1)[0] if new.strip() else ""
    found += [w for w in words if w != first and w.casefold() not in lowered]
    return found


def fit_layout(slide: DraftSlide, draft: Draft, items: list[dict]) -> str:
    """The layout *slide* asked for if its content fits it, else "bullets"."""
    layout = slide.wanted if slide.wanted in LAYOUTS else "bullets"
    texts = [draft.text(items, n) for n in slide.members]

    if layout == "stat":
        digits = numbers_in(slide.stat_value)
        joined = " ".join(texts)
        if not digits or not slide.stat_label.strip() or not digits <= numbers_in(joined):
            return "bullets"
        if len(slide.members) > CAPACITY["stat"] + MAX_BULLETS:
            return "bullets"
    elif layout == "image":
        if slide.figure is None:
            return "bullets"
    elif layout == "compare":
        left = [n for n in slide.members if n in slide.left]
        right = [n for n in slide.members if n not in slide.left]
        half = CAPACITY["compare"] // 2
        if not left or not right or len(left) > half or len(right) > half:
            return "bullets"
        if not slide.left_label.strip() or not slide.right_label.strip():
            return "bullets"
    elif layout == "quote":
        if slide.quote_member not in slide.members:
            return "bullets"
        if len(draft.text(items, slide.quote_member)) > LIMITS["quote"]:
            return "bullets"
    return layout


def fit_layouts(draft: Draft, items: list[dict]) -> None:
    for slide in draft.slides:
        slide.layout = fit_layout(slide, draft, items)


def pick_figures(draft: Draft, items: list[dict], limit: int = MAX_FIGURES) -> None:
    """Give slides figures from the documents their bullets cite.

    A bullet citing an image chunk brings that figure (its summary is the
    caption); a bullet citing text brings the figure that text was linked to
    at ingest. Slides that asked for an image layout choose first; then any
    plain or stat slide short enough for the image layout becomes one when a
    figure is available -- the chart a number came from says more than the
    number alone. No figure is used twice, and at most *limit* in a deck.
    """
    used: set[tuple] = set()

    def candidates(slide: DraftSlide):
        for n in slide.members:
            item = items[n - 1]
            if item.get("chunk_kind") == "image":
                yield {
                    "asset_id": item.get("asset_id"),
                    "chunk_order": item.get("chunk_order"),
                    "caption": (item.get(SOURCE) or "")[: LIMITS["quote"]],
                }
            elif item.get("linked_image") is not None:
                yield {"asset_id": item.get("asset_id"), "chunk_order": item["linked_image"], "caption": ""}

    asked = [s for s in draft.slides if s.wanted == "image"]
    short = [s for s in draft.slides if s.wanted in ("bullets", "stat") and len(s.members) <= CAPACITY["image"]]
    for slide in asked + short:
        if len(used) >= limit:
            break
        for figure in candidates(slide):
            key = (figure["asset_id"], figure["chunk_order"])
            if figure["asset_id"] and key not in used:
                used.add(key)
                slide.figure = figure
                slide.wanted = "image"
                break


# --- the critic's edits ---------------------------------------------------------------


# --- the blueprint, measured -----------------------------------------------------------

_WORD = re.compile(r"[^\W_]+")
_ARABIC = re.compile(r"[\u0600-\u06FF]")
_LATIN = re.compile(r"[A-Za-z]")
_FILLER = re.compile(
    r"\b(?:the|this) (?:document|text|report|source|passage|section|paper|article)s? "
    r"(?:says|states|mentions|notes|describes|discusses|explains|covers)\b"
    r"|يذكر المستند|تذكر الوثيقة|يقول النص|يتناول هذا القسم|يشير المصدر|تذكر المقالة",
    re.IGNORECASE,
)


def words(text: str) -> list[str]:
    return _WORD.findall(text.casefold())


def similar(a: str, b: str) -> bool:
    """Whether two texts say the same thing, by their shared words.

    Texts of under four words are too short to tell, and two texts with
    different numbers are different facts ("rose 18% in 2023", "rose 12% in
    2024"), however many words they share.
    """
    if min(len(set(words(a))), len(set(words(b)))) < 4 or numbers_in(a) != numbers_in(b):
        return False
    return overlap(a, b) >= SIMILAR


def overlap(a: str, b: str) -> float:
    """The share of words two texts have in common (Jaccard)."""
    left, right = set(words(a)), set(words(b))
    return len(left & right) / len(left | right) if left and right else 0.0


def wrong_language(text: str, language: str) -> bool:
    """Whether *text* is written in another language than the deck's.

    Counted in words, not letters: names stay as the source writes them, so
    an Arabic bullet may be half Latin letters ("تأسست Northwind Outfitters عام
    1998 في Kelby") and still be Arabic. A capitalised Latin word is taken for
    a name; an English sentence is told by its ordinary lower-case words.
    """
    if language not in ("ar", "en"):
        return False
    tokens = text.split()
    arabic = sum(1 for w in tokens if _ARABIC.search(w))
    latin = [w for w in tokens if _LATIN.search(w) and not _ARABIC.search(w)]
    plain = sum(1 for w in latin if w.strip("\"'(«“").islower())
    if language == "ar":
        return plain >= 1 and plain > arabic
    return arabic >= 2 and arabic > len(latin)


def blueprint_check(draft: "Draft", items: list[dict], language: str, other: str = "") -> list[Finding]:
    """The blueprint rules code can measure, broken in this deck.

    Slides are numbered as the critic sees them (`render_for_review`). The
    critic is told these as certain and asked to fix each with an edit, and a
    deck with any left is not good enough, whatever the critic scores it.
    """
    found: list[Finding] = []
    shown = {n: at for at, n in enumerate(draft.order(), start=1)}

    def add(rule: str, slide: int, problem: str) -> None:
        found.append(Finding(rule=rule, slide=slide, problem=problem))

    for text, what in ((draft.title, "deck title"), (draft.subtitle, "deck subtitle")):
        if wrong_language(text, language):
            add("L1", 0, f"the {what} is not in the deck's language")

    titles: list[tuple[int, str]] = []
    bullets: list[tuple[int, int, str]] = []
    for at, slide in enumerate(draft.slides, start=1):
        topic = slide.title != other
        if wrong_language(slide.title, language):
            add("L1", at, "the title is not in the deck's language")
        if topic and len(words(slide.title)) > TITLE_WORDS_MAX:
            add("S1", at, f"the title has {len(words(slide.title))} words (at most 8)")
        if topic and slide.kicker and overlap(slide.kicker, slide.title) >= SIMILAR:
            add("S2", at, "the kicker repeats the title")
        if slide.kicker and wrong_language(slide.kicker, language):
            add("L1", at, "the kicker is not in the deck's language")
        members = [n for n in slide.members if n not in draft.dropped]
        if topic and len(draft.slides) > 1 and len(members) == 1:
            add("S4", at, "the slide has one bullet; merge it or move the bullet")
        for title_at, title in titles:
            if topic and similar(title, slide.title):
                add("D2", at, f"the title makes the same point as slide {title_at}")
                break
        if topic:
            titles.append((at, slide.title))
        for n in members:
            text = draft.text(items, n)
            if wrong_language(text, language):
                add("L1", at, f"bullet {shown[n]} is not in the deck's language")
            if len(words(text)) > BULLET_WORDS_MAX:
                add("B1", at, f"bullet {shown[n]} has {len(words(text))} words (at most 12)")
            if _FILLER.search(text):
                add("B5", at, f"bullet {shown[n]} is filler about the document")
            for other_n, _, other_text in bullets:
                if similar(text, other_text):
                    add("B3", at, f"bullet {shown[n]} repeats bullet {shown[other_n]}")
                    break
            bullets.append((n, at, text))

    if not MIN_TAKEAWAYS <= len(draft.takeaways) <= 5:
        add("D3", 0, f"there are {len(draft.takeaways)} takeaways (3 to 5)")
    for i, line in enumerate(draft.takeaways, start=1):
        if wrong_language(line, language):
            add("L1", 0, f"takeaway {i} is not in the deck's language")
        copy_of = next((n for n, _, text in bullets if similar(line, text)), None)
        if copy_of:
            add("D3", 0, f"takeaway {i} copies bullet {shown[copy_of]}")
    return found


def render_checks(findings: list[Finding]) -> str:
    """What code measured, for the critic's prompt."""
    if not findings:
        return "- (nothing)"
    return "\n".join(f"- {f.rule} " + (f"slide {f.slide}: " if f.slide else "deck: ") + f.problem for f in findings)


def edit_key(edit) -> tuple:
    return (edit.op, edit.slide, edit.bullet, edit.takeaway, edit.to_slide, edit.text.strip().casefold(), edit.layout)


def apply_edits(draft: Draft, edits: list, items: list[dict], language: str = "") -> tuple[Draft, list[str], list[str]]:
    """Apply the critic's edits that pass their checks; return the new draft,
    and a line for each edit applied and each rejected, with the reason.

    Slide numbers are the ones the critic was shown, so they are resolved
    against the deck as it was before the first edit: merging slide 2 does
    not turn the critic's "slide 3" into a different slide.
    """
    draft = copy.deepcopy(draft)
    shown = list(draft.slides)
    cap = int(len(items) * MAX_DROP_SHARE)
    applied: list[str] = []
    rejected: list[str] = []

    def slide(number: int) -> DraftSlide | None:
        if 1 <= number <= len(shown) and shown[number - 1] in draft.slides:
            return shown[number - 1]
        return None

    order = draft.order()

    def bullet_ok(n: int) -> bool:
        return 1 <= n <= len(items) and n not in draft.dropped and draft.slide_of(n) is not None

    for edit in edits:
        op, text = edit.op.strip().lower(), " ".join(edit.text.split())
        label = f"{op}[{getattr(edit, 'rule', '') or '-'}] slide={edit.slide} bullet={edit.bullet} takeaway={edit.takeaway} to={edit.to_slide} {text[:60]!r}"
        reason = None
        # The number the critic was shown, as the bullet's place in the items.
        n = order[edit.bullet - 1] if 1 <= edit.bullet <= len(order) else 0

        if op not in EDIT_OPS:
            reason = "unknown op"
        elif text and wrong_language(text, language):
            reason = "not in the deck's language"
        elif op in ("retitle", "set_kicker", "set_layout", "merge_into") and slide(edit.slide) is None:
            reason = "no such slide"
        elif op in ("rewrite_bullet", "move_bullet", "drop_bullet") and not bullet_ok(n):
            reason = "no such bullet"
        elif op == "retitle":
            # A headline is not a sentence: "Prices rose 8%", not "Prices rose 8%."
            text = text.rstrip(".。؛;")
            others = {s.title.casefold() for s in draft.slides if s is not slide(edit.slide)}
            if not text or len(text) > LIMITS["title"]:
                reason = "title empty or too long"
            elif text == slide(edit.slide).title:
                reason = "no change"
            elif text.casefold() in others:
                reason = "title already used"
            else:
                slide(edit.slide).title = text
        elif op == "set_kicker":
            if len(text) > LIMITS["kicker"]:
                reason = "kicker too long"
            elif text == slide(edit.slide).kicker:
                reason = "no change"
            else:
                slide(edit.slide).kicker = text
        elif op == "rewrite_bullet":
            old = draft.text(items, n)
            added = new_facts(text, old + " " + (items[n - 1].get(SOURCE) or ""))
            if not text or len(text) > LIMITS["bullet"]:
                reason = "bullet empty or too long"
            elif text == old:
                reason = "no change"
            elif added:
                reason = f"adds what the source does not say: {', '.join(added)}"
            else:
                draft.texts[n] = text
        elif op == "move_bullet":
            target, current = slide(edit.to_slide), draft.slide_of(n)
            if target is None:
                reason = "no such target slide"
            elif target is current:
                reason = "already on that slide"
            elif len(target.members) >= MAX_BULLETS:
                reason = f"slide {edit.to_slide} is full ({MAX_BULLETS} bullets)"
            else:
                draft.remove_member(current, n)
                target.members.append(n)
        elif op == "drop_bullet":
            if len(draft.dropped) >= cap:
                reason = f"drop limit ({cap}) reached"
            else:
                draft.dropped.add(n)
                draft.remove_member(draft.slide_of(n), n)
        elif op == "merge_into":
            source, target = slide(edit.slide), slide(edit.to_slide)
            if target is None or target is source:
                reason = "no such target slide"
            elif len(target.members) + len(source.members) > MAX_BULLETS:
                reason = f"together they hold more than {MAX_BULLETS} bullets (blueprint S4)"
            else:
                target.members.extend(source.members)
                draft.slides.remove(source)
        elif op == "set_layout":
            layout = edit.layout.strip().lower()
            if layout not in LAYOUTS:
                reason = "unknown layout"
            else:
                target = slide(edit.slide)
                before = target.wanted
                if layout == target.layout:
                    reason = "no change"
                target.wanted = layout
                if reason:
                    target.wanted = before
                elif fit_layout(target, draft, items) != layout:
                    target.wanted = before
                    reason = f"content does not fit a {layout} slide"
        elif op == "rewrite_takeaway":
            if not 1 <= edit.takeaway <= len(draft.takeaways):
                reason = "no such takeaway"
            elif not text or len(text) > LIMITS["takeaway"]:
                reason = "takeaway empty or too long"
            elif text == draft.takeaways[edit.takeaway - 1]:
                reason = "no change"
            else:
                draft.takeaways[edit.takeaway - 1] = text

        (rejected if reason else applied).append(f"{label}: {reason}" if reason else label)

    return draft, applied, rejected


def render_for_review(draft: Draft, items: list[dict]) -> str:
    """The deck as the critic reads it: numbered slides and bullets, each
    bullet beside the summary of the passage it came from."""
    shown = {n: at for at, n in enumerate(draft.order(), start=1)}
    lines = [f"Title: {draft.title}", f"Subtitle: {draft.subtitle}", ""]
    for at, slide in enumerate(draft.slides, start=1):
        lines.append(f"Slide {at} [{slide.layout}]: {slide.title}")
        if slide.kicker:
            lines.append(f"  kicker: {slide.kicker}")
        if slide.layout == "stat":
            lines.append(f"  stat: {slide.stat_value} {slide.stat_label}")
        for n in slide.members:
            if n in draft.dropped:
                continue
            source = items[n - 1].get(SOURCE) or "(no summary)"
            lines.append(f"  {shown[n]}. {draft.text(items, n)}\n     source: {source}")
        lines.append("")
    lines.append("Takeaways:")
    lines.extend(f"  {i}. {line}" for i, line in enumerate(draft.takeaways, start=1))
    return "\n".join(lines)


# --- what is stored -------------------------------------------------------------------


def strip_working(items: list[dict]) -> list[dict]:
    return [{k: v for k, v in item.items() if k not in WORKING} for item in items]


def arrange(draft: Draft, items: list[dict]) -> list[dict]:
    """The stored items: bullets slide by slide, each stamped with its slide.

    A slide holding more bullets than its layout does continues on plain
    "Title (2)", "Title (3)" slides. A compare slide lists its left column
    first and marks each bullet's ``column``; a quote slide marks its quote.
    """
    arranged: list[dict] = []

    for slide in draft.slides:
        members = [n for n in slide.members if n not in draft.dropped]
        if not members:
            continue
        layout = slide.layout
        if layout == "compare":
            members = [n for n in members if n in slide.left] + [n for n in members if n not in slide.left]
        if layout == "quote":
            members = [slide.quote_member] + [n for n in members if n != slide.quote_member]

        first = CAPACITY.get(layout, MAX_BULLETS)
        pages = [members[:first]] + [members[i : i + MAX_BULLETS] for i in range(first, len(members), MAX_BULLETS)]

        for page_no, page in enumerate(pages, start=1):
            title = slide.title if page_no == 1 else f"{slide.title} ({page_no})"
            page_layout = layout if page_no == 1 else "bullets"
            info = {"layout": page_layout, "continued": page_no > 1}
            if page_no == 1:
                info |= {"kicker": slide.kicker, "notes": slide.notes}
                if layout == "stat":
                    info |= {"stat_value": slide.stat_value, "stat_label": slide.stat_label}
                if layout == "compare":
                    info |= {"left_label": slide.left_label, "right_label": slide.right_label}
                if layout == "image" and slide.figure:
                    info |= {"figure": slide.figure}

            for at, n in enumerate(page):
                item = {k: v for k, v in items[n - 1].items() if k not in DECK_FIELDS and k not in WORKING}
                item |= {"bullet": draft.text(items, n), "slide": title}
                if at == 0:
                    item["slide_info"] = info
                if page_layout == "compare":
                    item["column"] = "left" if n in slide.left else "right"
                if page_layout == "quote" and n == slide.quote_member:
                    item["quote"] = True
                arranged.append(item)

    if not arranged:
        # Everything was dropped: keep the deck rather than an empty set.
        return strip_working(items)

    arranged[0] |= {
        "deck_title": draft.title,
        "deck_subtitle": draft.subtitle,
        "deck_takeaways": list(draft.takeaways),
    }
    return arranged
