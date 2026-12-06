"""How a slide deck looks: the one definition the viewer and the .pptx share.

The app draws slides in HTML and the download is drawn by python-pptx. For the
two to look the same they must not each keep their own idea of the design, so
everything visual lives here and nowhere else:

- `THEMES`: colours, fonts and the background art of each theme.
- `GEOMETRY`: where every box sits on a slide, as percentages of a 16:9 page.
- `FONT_PT`: type sizes in points on a 13.333-inch-wide page.

The .pptx reads these directly. The viewer gets them from
``GET /studio/slide_deck/themes`` and positions each box from the same numbers
(a point is ``100cqw / 960`` there: the page is 960 points wide).

The background pictures are committed files under ``static/img/slides/``,
drawn once by ``scripts/make_slide_backgrounds.py``; both renderers use the same
files. An Arabic deck mirrors every box left to right (`box`).
"""

from dataclasses import asdict, dataclass
from pathlib import Path

#: Where the background art is, on disk and as the browser asks for it.
STATIC_DIR = Path(__file__).resolve().parents[3] / "presentation" / "web" / "static"
ART_DIR = STATIC_DIR / "img" / "slides"
ART_URL = "/static/img/slides"

#: The page is 13.333 x 7.5 inches: 960 x 540 points.
PAGE_PT = (960, 540)


@dataclass(frozen=True)
class Theme:
    id: str
    name: str
    dark: bool
    bg: str
    surface: str
    text: str
    muted: str
    accent: str
    accent2: str
    font: str = "IBM Plex Sans"
    arabic_font: str = "IBM Plex Sans Arabic"

    def art(self, which: str) -> Path:
        """The background picture for a 'cover', 'content' or 'section' slide."""
        return ART_DIR / self.id / f"{which}.jpg"

    def as_dict(self) -> dict:
        return asdict(self) | {
            "art": {which: f"{ART_URL}/{self.id}/{which}.jpg" for which in ("cover", "content", "section")}
        }


THEMES: dict[str, Theme] = {
    theme.id: theme
    for theme in (
        Theme(
            id="midnight",
            name="Midnight",
            dark=True,
            bg="#0F1226",
            surface="#1A1E3F",
            text="#F4F5FB",
            muted="#A9AECB",
            accent="#8B7CFF",
            accent2="#4FD1C5",
        ),
        Theme(
            id="paper",
            name="Paper",
            dark=False,
            bg="#F7F2E8",
            surface="#FFFFFF",
            text="#1F2430",
            muted="#5E6472",
            accent="#C8553D",
            accent2="#2E6F73",
        ),
        Theme(
            id="ocean",
            name="Ocean",
            dark=True,
            bg="#0B2E3A",
            surface="#123F4D",
            text="#F1FAFB",
            muted="#A7C7CE",
            accent="#5AD1E6",
            accent2="#F2C14E",
        ),
    )
}

DEFAULT_THEME = "midnight"


def get_theme(theme_id: str | None) -> Theme:
    """The named theme, or the default for a name that is not one."""
    return THEMES.get(theme_id or "", THEMES[DEFAULT_THEME])


#: Type sizes, in points.
FONT_PT = {
    "cover_title": 44,
    "cover_subtitle": 20,
    "cover_meta": 12,
    "title": 30,
    "kicker": 16,
    "body": 19,
    "label": 16,
    "stat": 76,
    "stat_label": 17,
    "quote": 26,
    "caption": 11,
    "footer": 10,
    "number": 22,
}

#: Boxes as (x, y, w, h) in percent of the page, for a left-to-right deck.
GEOMETRY: dict[str, dict[str, tuple[float, float, float, float]]] = {
    "cover": {
        "bar": (8, 31, 7, 0.9),
        "title": (8, 34, 76, 22),
        "subtitle": (8, 58, 70, 12),
        "meta": (8, 84, 70, 5),
    },
    "header": {
        "bar": (6, 6.5, 5, 0.8),
        "title": (6, 9, 88, 12),
        "kicker": (6, 21, 88, 7),
        "footer": (6, 92, 70, 4),
        "page": (84, 92, 10, 4),
    },
    "bullets": {"body": (6, 32, 88, 56)},
    "agenda": {"body": (6, 30, 88, 58)},
    "takeaways": {"body": (6, 30, 88, 58)},
    "image": {"body": (6, 32, 44, 56), "figure": (54, 30, 40, 50), "caption": (54, 81, 40, 7)},
    "stat": {"stat": (6, 34, 40, 26), "stat_label": (6, 60, 40, 12), "body": (52, 34, 42, 54)},
    "compare": {
        "left_label": (6, 32, 42, 6),
        "left": (6, 39, 42, 49),
        "right_label": (52, 32, 42, 6),
        "right": (52, 39, 42, 49),
    },
    "quote": {"quote": (10, 34, 80, 28), "attribution": (10, 63, 80, 6), "body": (10, 72, 80, 17)},
}

#: Fixed text on the slides, by direction: an Arabic deck gets Arabic labels
#: in the viewer and in the file alike, whatever language the app is in.
LABELS = {
    False: {
        "title": "Slide deck",
        "other": "More from your sources",
        "takeaways": "Key takeaways",
        "agenda": "Agenda",
        "sources": "Sources",
        "documents": "{n} source documents",
    },
    True: {
        "title": "عرض تقديمي",
        "other": "المزيد من مصادرك",
        "takeaways": "أهم الخلاصات",
        "agenda": "محاور العرض",
        "sources": "المصادر",
        "documents": "عدد المستندات المصدر: {n}",
    },
}

#: Layouts a topic slide may take, and how many bullets each holds.
CAPACITY = {"bullets": 5, "image": 4, "stat": 3, "compare": 6, "quote": 3}
LAYOUTS = tuple(CAPACITY)


def box(layout: str, part: str, rtl: bool = False) -> tuple[float, float, float, float]:
    """A box's (x, y, w, h) in percent; mirrored for a right-to-left deck."""
    x, y, w, h = GEOMETRY.get(layout, {}).get(part) or GEOMETRY["header"][part]
    return (100 - x - w, y, w, h) if rtl else (x, y, w, h)


def design() -> dict:
    """Everything the viewer needs to draw a slide, for the themes endpoint."""
    return {
        "default": DEFAULT_THEME,
        "themes": [theme.as_dict() for theme in THEMES.values()],
        "geometry": {layout: {part: list(b) for part, b in parts.items()} for layout, parts in GEOMETRY.items()},
        "font_pt": FONT_PT,
        "page_pt": list(PAGE_PT),
        "capacity": CAPACITY,
        "labels": {"ltr": LABELS[False], "rtl": LABELS[True]},
    }
