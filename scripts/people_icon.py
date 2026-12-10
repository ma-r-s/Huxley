"""Draw the People page's home-screen icon (huxley-front, docs/multi-user.md):
two people, one in front of the other, on a solid square. Written once and
committed.

    uv run --with pillow python scripts/people_icon.py

Writes server/front/src/huxley_front/people-icon.png (180 px, the
apple-touch-icon and the manifest's). iOS rounds the corners itself and
fills transparency with black, so it's drawn full bleed. A deep indigo, so
it never reads as the caregiver page's green walkie next to it.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parents[1] / "server/front/src/huxley_front/people-icon.png"
BACK = (52, 58, 120)  # deep indigo
INK = (244, 243, 239)
SHADE = (178, 184, 228)  # the one behind
SIZE = 180
SCALE = 4  # drawn large, scaled down: smooth edges


def person(d: ImageDraw.ImageDraw, big: int, cx: float, top: float, s: float, fill: tuple) -> None:
    """A head and shoulders centred on cx, from `top`, `s` = scale (0-1)."""

    def px(v: float) -> int:
        return round(v * big)

    r = 0.11 * s
    d.ellipse((px(cx - r), px(top), px(cx + r), px(top + 2 * r)), fill=fill)
    w = 0.21 * s
    body_top = top + 2 * r + 0.035 * s
    d.rounded_rectangle(
        (px(cx - w), px(body_top), px(cx + w), px(body_top + 0.30 * s)),
        radius=px(0.16 * s),
        fill=fill,
    )


def draw() -> Image.Image:
    big = SIZE * SCALE
    img = Image.new("RGB", (big, big), BACK)
    d = ImageDraw.Draw(img)
    # Behind, up and to the right; then a ring of the background around
    # the one in front so the two read apart; then the one in front.
    person(d, big, 0.60, 0.24, 0.82, SHADE)
    person(d, big, 0.43, 0.30, 1.08, BACK)
    person(d, big, 0.43, 0.32, 1.0, INK)
    # Crop the bodies at the bottom edge of a centred safe area.
    d.rectangle((0, round(big * 0.80), big, big), fill=BACK)
    return img.resize((SIZE, SIZE), Image.Resampling.LANCZOS)


def main() -> None:
    draw().save(OUT, optimize=True)
    print(OUT)


if __name__ == "__main__":
    main()
