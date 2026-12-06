"""A finished slide deck as a PowerPoint file, drawn from the shared design.

Every box is placed from slide_theme.GEOMETRY and coloured from the chosen
theme, the same numbers the in-app viewer uses, so the download looks like
what the reader saw. Nothing comes from python-pptx's default template: each
slide is a blank page with the theme's background picture at the back and
text boxes on top.

Pages: a cover; an agenda when there are at least `AGENDA_MIN` topics; one
page per topic slide in its layout (bullets, stat, image, compare, quote); a
closing page of takeaway cards. The speaker notes of a topic slide hold the
model's notes and the names of the documents its bullets came from.

`deck_shape` is the one reading of the stored items, shared by the file and
its tests, and kept in step with `deckShape` in static/js/studio_export.js.
"""

import io
import math
import re
from dataclasses import dataclass, field

from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt

from .slide_theme import CAPACITY, FONT_PT, LABELS, Theme, box, get_theme

#: Bullets on a plain slide; loose bullets are shown this many to a slide.
MAX_BULLETS = CAPACITY["bullets"]

#: Topic slides needed before the deck gets an agenda page.
AGENDA_MIN = 4

_ARABIC = re.compile(r"[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]")
_LETTER = re.compile(r"[^\W\d_]")

PAGE_W, PAGE_H = Inches(13.333), Inches(7.5)


@dataclass
class Slide:
    title: str
    bullets: list[dict] = field(default_factory=list)
    layout: str = "bullets"
    kicker: str = ""
    notes: str = ""
    stat_value: str = ""
    stat_label: str = ""
    left_label: str = ""
    right_label: str = ""
    figure: dict | None = None
    continued: bool = False


@dataclass
class Deck:
    title: str
    subtitle: str
    slides: list[Slide]
    takeaways: list[str]

    @property
    def agenda(self) -> list[str]:
        """Topic titles for the agenda page; empty when the deck is too short."""
        titles = [s.title for s in self.slides if not s.continued]
        return titles if len(titles) >= AGENDA_MIN else []


def deck_shape(items: list[dict], default_title: str, other: str) -> Deck:
    """Group the stored bullets into slides, in the order they are stored.

    Items arranged by the outline carry ``slide``, and the first of each slide
    carries ``slide_info``. A deck whose outline never ran (the final pass
    failed, or the run is still going) has neither, so its bullets are shown
    MAX_BULLETS to a slide under *other*, numbered like a spill. A deck made
    before layouts existed has ``slide`` but no ``slide_info``: plain bullets.
    """
    first = items[0] if items else {}
    slides: list[Slide] = []
    loose: list[dict] = []

    for item in items:
        title = (item.get("slide") or "").strip()
        if not title:
            loose.append(item)
            continue
        if not slides or slides[-1].title != title:
            info = item.get("slide_info") or {}
            slides.append(
                Slide(
                    title=title,
                    layout=info.get("layout") or "bullets",
                    kicker=info.get("kicker") or "",
                    notes=info.get("notes") or "",
                    stat_value=info.get("stat_value") or "",
                    stat_label=info.get("stat_label") or "",
                    left_label=info.get("left_label") or "",
                    right_label=info.get("right_label") or "",
                    figure=info.get("figure"),
                    continued=bool(info.get("continued")),
                )
            )
        slides[-1].bullets.append(item)

    for start in range(0, len(loose), MAX_BULLETS):
        page = start // MAX_BULLETS + 1
        slides.append(
            Slide(other if page == 1 else f"{other} ({page})", loose[start : start + MAX_BULLETS], continued=page > 1)
        )

    return Deck(
        title=(first.get("deck_title") or "").strip() or default_title,
        subtitle=(first.get("deck_subtitle") or "").strip(),
        slides=slides,
        takeaways=[t for t in first.get("deck_takeaways") or [] if t and t.strip()],
    )


def is_rtl(items: list[dict]) -> bool:
    """Mostly Arabic letters: the deck reads right to left."""
    first = items[0] if items else {}
    text = " ".join(
        [first.get("deck_title") or "", *(i.get("bullet", "") for i in items), *(first.get("deck_takeaways") or [])]
    )
    letters = _LETTER.findall(text)
    return bool(letters) and len(_ARABIC.findall(text)) * 2 > len(letters)


def takeaway_cards(count: int) -> list[tuple[float, float, float, float]]:
    """Boxes for *count* takeaway cards inside the takeaways body, in percent.

    Up to three to a row, four as two by two; the viewer computes the same grid.
    """
    if not count:
        return []
    x0, y0, w0, h0 = box("takeaways", "body")
    columns = 2 if count == 4 else min(count, 3)
    rows = math.ceil(count / columns)
    gap = 2.0
    width = (w0 - gap * (columns - 1)) / columns
    height = (h0 - gap * (rows - 1)) / rows
    cards = []
    for i in range(count):
        row, col = divmod(i, columns)
        in_row = min(columns, count - row * columns)
        # A short last row is centred.
        offset = (columns - in_row) * (width + gap) / 2
        cards.append((x0 + offset + col * (width + gap), y0 + row * (height + gap), width, height))
    return cards


# --- drawing ---------------------------------------------------------------------------


def _rgb(hex_colour: str) -> RGBColor:
    return RGBColor.from_string(hex_colour.lstrip("#").upper())


def _emu(b: tuple[float, float, float, float]) -> tuple[Emu, Emu, Emu, Emu]:
    x, y, w, h = b
    return (
        Emu(int(PAGE_W * x / 100)),
        Emu(int(PAGE_H * y / 100)),
        Emu(int(PAGE_W * w / 100)),
        Emu(int(PAGE_H * h / 100)),
    )


class _Painter:
    def __init__(self, theme: Theme, rtl: bool):
        self.theme, self.rtl = theme, rtl

    def background(self, slide, which: str) -> None:
        slide.shapes.add_picture(str(self.theme.art(which)), 0, 0, PAGE_W, PAGE_H)

    def rect(self, slide, b, colour: str, rounded: bool = False):
        shape = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE, *_emu(b))
        shape.fill.solid()
        shape.fill.fore_color.rgb = _rgb(colour)
        shape.line.fill.background()
        shape.shadow.inherit = False
        if rounded:
            shape.adjustments[0] = 0.08
        return shape

    def text(
        self,
        slide,
        b,
        lines: list[str],
        size: int,
        colour: str,
        *,
        bold: bool = False,
        italic: bool = False,
        bullets: bool = False,
        numbers: bool = False,
        anchor=MSO_ANCHOR.TOP,
        align=None,
        spacing: int = 0,
    ):
        shape = slide.shapes.add_textbox(*_emu(b))
        frame = shape.text_frame
        frame.word_wrap = True
        frame.vertical_anchor = anchor
        frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
        for at, line in enumerate(lines or [""]):
            paragraph = frame.paragraphs[0] if at == 0 else frame.add_paragraph()
            if spacing:
                paragraph.space_after = Pt(spacing)
            paragraph.alignment = align or (PP_ALIGN.RIGHT if self.rtl else PP_ALIGN.LEFT)
            if numbers:
                self._run(paragraph, f"{at + 1:02d}   ", size, self.theme.accent, bold=True)
            self._run(paragraph, line, size, colour, bold=bold, italic=italic)
            ppr = paragraph._p.get_or_add_pPr()
            if self.rtl:
                ppr.set("rtl", "1")
            if bullets:
                self._bullet(ppr, size)
        return shape

    def _run(self, paragraph, text: str, size: int, colour: str, *, bold=False, italic=False) -> None:
        run = paragraph.add_run()
        run.text = text
        font = run.font
        font.size, font.bold, font.italic = Pt(size), bold, italic
        font.color.rgb = _rgb(colour)
        font.name = self.theme.font
        rpr = run._r.get_or_add_rPr()
        cs = rpr.find(qn("a:cs"))
        if cs is None:
            cs = rpr.makeelement(qn("a:cs"), {})
            rpr.append(cs)
        cs.set("typeface", self.theme.arabic_font)

    def _bullet(self, ppr, size: int) -> None:
        indent = int(Pt(size) * 1.1)
        ppr.set("marL" if not self.rtl else "marR", str(indent))
        ppr.set("indent", str(-indent))
        colour = ppr.makeelement(qn("a:buClr"), {})
        colour.append(colour.makeelement(qn("a:srgbClr"), {"val": self.theme.accent.lstrip("#").upper()}))
        ppr.append(colour)
        ppr.append(ppr.makeelement(qn("a:buFont"), {"typeface": "Arial"}))
        ppr.append(ppr.makeelement(qn("a:buChar"), {"char": "•"}))

    def picture(self, slide, b, data: bytes) -> None:
        """*data* fitted inside the box, keeping its proportions, centred."""
        x, y, w, h = _emu(b)
        with Image.open(io.BytesIO(data)) as image:
            iw, ih = image.size
        scale = min(w / iw, h / ih)
        pw, ph = int(iw * scale), int(ih * scale)
        slide.shapes.add_picture(io.BytesIO(data), x + (w - pw) // 2, y + (h - ph) // 2, pw, ph)


def build_pptx(
    items: list[dict],
    asset_names: dict[str, str],
    theme_id: str | None = None,
    figures: dict[tuple, bytes] | None = None,
) -> bytes:
    """The deck as .pptx bytes, in the named theme.

    *figures* maps ``(asset_id, chunk_order)`` to image bytes, gathered by the
    caller so this stays a pure function; a figure missing from it leaves its
    slide's text where it is and the figure box empty.
    """
    theme = get_theme(theme_id)
    rtl = is_rtl(items)
    labels = LABELS[rtl]
    deck = deck_shape(items, default_title=labels["title"], other=labels["other"])
    figures = figures or {}
    paint = _Painter(theme, rtl)
    t = theme

    prs = Presentation()
    prs.slide_width, prs.slide_height = PAGE_W, PAGE_H
    blank = prs.slide_layouts[6]
    sources = {b.get("asset_id") for s in deck.slides for b in s.bullets if b.get("asset_id")}

    def page(which: str):
        slide = prs.slides.add_slide(blank)
        paint.background(slide, which)
        return slide

    def header(slide, title: str, kicker: str, number: int) -> None:
        paint.rect(slide, box("header", "bar", rtl), t.accent)
        paint.text(
            slide, box("header", "title", rtl), [title], FONT_PT["title"], t.text, bold=True, anchor=MSO_ANCHOR.BOTTOM
        )
        if kicker:
            paint.text(slide, box("header", "kicker", rtl), [kicker], FONT_PT["kicker"], t.muted)
        paint.text(slide, box("header", "footer", rtl), [deck.title], FONT_PT["footer"], t.muted)
        paint.text(
            slide,
            box("header", "page", rtl),
            [str(number)],
            FONT_PT["footer"],
            t.muted,
            align=PP_ALIGN.LEFT if rtl else PP_ALIGN.RIGHT,
        )

    def bullet_list(slide, b, entries: list[dict]) -> None:
        paint.text(slide, b, [e.get("bullet", "") for e in entries], FONT_PT["body"], t.text, bullets=True, spacing=10)

    # Cover.
    cover = page("cover")
    paint.rect(cover, box("cover", "bar", rtl), t.accent)
    paint.text(
        cover,
        box("cover", "title", rtl),
        [deck.title],
        FONT_PT["cover_title"],
        t.text,
        bold=True,
        anchor=MSO_ANCHOR.BOTTOM,
    )
    if deck.subtitle:
        paint.text(cover, box("cover", "subtitle", rtl), [deck.subtitle], FONT_PT["cover_subtitle"], t.muted)
    if sources:
        meta = labels["documents"].format(n=len(sources))
        paint.text(cover, box("cover", "meta", rtl), [meta], FONT_PT["cover_meta"], t.accent2)
    number = 1

    # Agenda.
    if deck.agenda:
        number += 1
        agenda = page("content")
        header(agenda, labels["agenda"], "", number)
        paint.text(agenda, box("agenda", "body", rtl), deck.agenda, FONT_PT["body"], t.text, numbers=True, spacing=12)

    for slide in deck.slides:
        number += 1
        out = page("content")
        header(out, slide.title, slide.kicker, number)
        layout = slide.layout

        if layout == "stat":
            paint.text(
                out,
                box("stat", "stat", rtl),
                [slide.stat_value],
                FONT_PT["stat"],
                t.accent,
                bold=True,
                anchor=MSO_ANCHOR.BOTTOM,
            )
            paint.text(out, box("stat", "stat_label", rtl), [slide.stat_label], FONT_PT["stat_label"], t.muted)
            bullet_list(out, box("stat", "body", rtl), slide.bullets)
        elif layout == "image":
            bullet_list(out, box("image", "body", rtl), slide.bullets)
            figure = slide.figure or {}
            data = figures.get((figure.get("asset_id"), figure.get("chunk_order")))
            if data:
                paint.rect(out, box("image", "figure", rtl), t.surface, rounded=True)
                x, y, w, h = box("image", "figure", rtl)
                paint.picture(out, (x + 1, y + 1.8, w - 2, h - 3.6), data)
            if figure.get("caption"):
                paint.text(
                    out, box("image", "caption", rtl), [figure["caption"]], FONT_PT["caption"], t.muted, italic=True
                )
        elif layout == "compare":
            left = [b for b in slide.bullets if b.get("column") == "left"]
            right = [b for b in slide.bullets if b.get("column") != "left"]
            for side, label, entries in (("left", slide.left_label, left), ("right", slide.right_label, right)):
                paint.text(out, box("compare", f"{side}_label", rtl), [label], FONT_PT["label"], t.accent, bold=True)
                bullet_list(out, box("compare", side, rtl), entries)
        elif layout == "quote":
            quote = next((b for b in slide.bullets if b.get("quote")), slide.bullets[0])
            rest = [b for b in slide.bullets if b is not quote]
            mark = f"«{quote.get('bullet', '')}»" if rtl else f"“{quote.get('bullet', '')}”"
            paint.text(
                out, box("quote", "quote", rtl), [mark], FONT_PT["quote"], t.text, italic=True, anchor=MSO_ANCHOR.MIDDLE
            )
            name = asset_names.get(quote.get("asset_id"), "")
            if name:
                paint.text(out, box("quote", "attribution", rtl), [f"— {name}"], FONT_PT["kicker"], t.accent2)
            if rest:
                bullet_list(out, box("quote", "body", rtl), rest)
        else:
            bullet_list(out, box("bullets", "body", rtl), slide.bullets)

        names = list(dict.fromkeys(asset_names.get(b.get("asset_id"), "") for b in slide.bullets))
        names = [n for n in names if n]
        notes = [slide.notes] if slide.notes else []
        if names:
            notes.append(f"{labels['sources']}: " + ", ".join(names))
        if notes:
            out.notes_slide.notes_text_frame.text = "\n\n".join(notes)

    # Takeaways, as cards.
    if deck.takeaways:
        number += 1
        closing = page("section")
        header(closing, labels["takeaways"], "", number)
        for at, (line, card) in enumerate(zip(deck.takeaways, takeaway_cards(len(deck.takeaways))), start=1):
            x, y, w, h = card
            if rtl:
                x = 100 - x - w
            paint.rect(closing, (x, y, w, h), t.surface, rounded=True)
            paint.text(closing, (x + 2, y + 3, w - 4, 9), [f"{at:02d}"], FONT_PT["number"], t.accent, bold=True)
            paint.text(closing, (x + 2, y + 13, w - 4, h - 16), [line], FONT_PT["body"], t.text)

    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


def file_name(deck_title: str) -> str:
    """A safe ASCII file name for the download; the title itself may be Arabic."""
    stem = re.sub(r"[^A-Za-z0-9 _-]+", "", deck_title).strip().replace(" ", "_")[:60]
    return f"{stem or 'slide_deck'}.pptx"
