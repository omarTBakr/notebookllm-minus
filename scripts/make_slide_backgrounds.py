"""Draw the slide deck themes' background art.

Run once after changing a theme's colours, from src/ with the app's env:

    cd src && uv run python ../scripts/make_slide_backgrounds.py

Writes ``presentation/web/static/img/slides/<theme>/{cover,content,section}.jpg``
at 1920x1080. Those files are committed and are the only copy: the viewer shows
them as CSS backgrounds and the .pptx embeds the same files, so the two match.

Each picture is a diagonal gradient between the theme's background and its
surface colour, with large soft shapes in the accent colours. The content
background keeps its shapes in the corners: text sits on a flat middle.
"""

import importlib.util
import random
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

# Loaded by path: importing the package would load the whole app and its settings.
_THEME_FILE = Path(__file__).resolve().parents[1] / "src/application/services/studio/slide_theme.py"
_spec = importlib.util.spec_from_file_location("slide_theme", _THEME_FILE)
slide_theme = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(slide_theme)
ART_DIR, THEMES = slide_theme.ART_DIR, slide_theme.THEMES

W, H = 1920, 1080


def rgb(hex_colour: str) -> tuple[int, int, int]:
    value = hex_colour.lstrip("#")
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))


def gradient(top_left: str, bottom_right: str) -> Image.Image:
    """A diagonal gradient, drawn small and scaled up so it stays smooth."""
    a, b = rgb(top_left), rgb(bottom_right)
    small = Image.new("RGB", (64, 36))
    pixels = small.load()
    for x in range(64):
        for y in range(36):
            t = (x / 63 * 0.65) + (y / 35 * 0.35)
            pixels[x, y] = tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))
    return small.resize((W, H), Image.BICUBIC)


def glow(base: Image.Image, colour: str, centre: tuple[int, int], radius: int, strength: float) -> Image.Image:
    """A soft disc of *colour* blended over *base*."""
    mask = Image.new("L", (W, H), 0)
    cx, cy = centre
    ImageDraw.Draw(mask).ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=round(255 * strength))
    mask = mask.filter(ImageFilter.GaussianBlur(radius * 0.45))
    layer = Image.new("RGB", (W, H), rgb(colour))
    return Image.composite(layer, base, mask)


def band(base: Image.Image, colour: str, y: int, height: int, strength: float) -> Image.Image:
    """A thin, slightly tilted accent band."""
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).polygon(
        [(0, y), (W, y - 90), (W, y - 90 + height), (0, y + height)], fill=round(255 * strength)
    )
    mask = mask.filter(ImageFilter.GaussianBlur(2))
    return Image.composite(Image.new("RGB", (W, H), rgb(colour)), base, mask)


def grain(image: Image.Image, amount: int) -> Image.Image:
    """A little noise: keeps the gradients from banding once saved as JPEG."""
    rng = random.Random(7)
    noise = Image.frombytes("L", (W, H), bytes(rng.randrange(128 - amount, 128 + amount) for _ in range(W * H)))
    return ImageChops.add(image, Image.merge("RGB", (noise, noise, noise)), scale=1.0, offset=-128)


def draw(theme) -> dict[str, Image.Image]:
    soft = 0.22 if theme.dark else 0.16
    cover = gradient(theme.bg, theme.surface)
    cover = glow(cover, theme.accent, (int(W * 0.86), int(H * 0.18)), 520, soft * 1.6)
    cover = glow(cover, theme.accent2, (int(W * 0.98), int(H * 0.92)), 380, soft * 1.2)
    cover = glow(cover, theme.accent, (int(W * 0.05), int(H * 1.05)), 300, soft * 0.8)
    cover = band(cover, theme.accent, int(H * 0.93), 10, 0.55)

    content = gradient(theme.bg, theme.surface)
    content = glow(content, theme.accent, (int(W * 1.02), int(H * -0.05)), 360, soft * 0.9)
    content = glow(content, theme.accent2, (int(W * -0.02), int(H * 1.04)), 260, soft * 0.6)

    section = gradient(theme.surface, theme.bg)
    section = glow(section, theme.accent, (int(W * 0.12), int(H * 0.15)), 420, soft * 0.9)
    section = glow(section, theme.accent, (int(W * 0.92), int(H * 0.85)), 480, soft * 1.3)

    return {name: grain(image, 3) for name, image in (("cover", cover), ("content", content), ("section", section))}


def main() -> None:
    for theme in THEMES.values():
        folder = ART_DIR / theme.id
        folder.mkdir(parents=True, exist_ok=True)
        for name, image in draw(theme).items():
            path = folder / f"{name}.jpg"
            image.save(path, "JPEG", quality=86, optimize=True, progressive=True)
            print(f"{path.relative_to(ART_DIR.parents[2])}  {path.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
