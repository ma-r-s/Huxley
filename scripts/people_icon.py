"""Draw the People page's home-screen icon (huxley-front, docs/multi-user.md).

Huxley's own icon is a cream ring on coral (clients/pwa/public). This is
its sibling: two people drawn as cream outlines with the ring's stroke
weight, one in front of the other, on a deeper coral so the two never get
mixed up on a home screen. Written once and committed.

    uv run --with pillow python scripts/people_icon.py

Writes server/front/src/huxley_front/people-icon.png (180 px, the
apple-touch-icon and the manifest's). iOS rounds the corners itself and
fills transparency with black, so it's drawn full bleed.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parents[1] / "server/front/src/huxley_front/people-icon.png"
BACK = (178, 52, 34)  # a deeper coral than the app's (233, 75, 44)
INK = (255, 250, 244)
SIZE = 180
SCALE = 4  # drawn large, scaled down: smooth edges
STROKE = 6 / 180  # the app icon's ring


def _box(cx: float, cy: float, rx: float, ry: float, big: int) -> tuple[int, int, int, int]:
    return (
        round((cx - rx) * big),
        round((cy - ry) * big),
        round((cx + rx) * big),
        round((cy + ry) * big),
    )


def person(
    d: ImageDraw.ImageDraw,
    big: int,
    cx: float,
    top: float,
    s: float,
    *,
    solid: bool,
    grow: float = 0.0,
) -> None:
    """Head and shoulders centred on `cx` from `top`, scale `s`. `solid`
    fills with the background (to hide what's behind); otherwise an outline."""
    r = 0.105 * s + grow
    head = _box(cx, top + 0.105 * s, r, r, big)
    w = 0.215 * s + grow
    body_top = top + 0.25 * s - grow
    body = (
        round((cx - w) * big),
        round(body_top * big),
        round((cx + w) * big),
        round((body_top + 0.40 * s) * big),
    )
    radius = round((0.19 * s + grow) * big)
    width = round(STROKE * big)
    if solid:
        d.ellipse(head, fill=BACK)
        d.rounded_rectangle(body, radius=radius, fill=BACK)
    else:
        d.ellipse(head, outline=INK, width=width)
        d.rounded_rectangle(body, radius=radius, outline=INK, width=width)


def draw() -> Image.Image:
    big = SIZE * SCALE
    img = Image.new("RGB", (big, big), BACK)
    d = ImageDraw.Draw(img)
    gap = STROKE * 1.6
    # Behind, up and to the right; then the one in front's silhouette (a
    # little larger) hides it; then the one in front.
    person(d, big, 0.645, 0.205, 0.80, solid=False)
    person(d, big, 0.42, 0.30, 1.0, solid=True, grow=gap)
    person(d, big, 0.42, 0.30, 1.0, solid=False)
    # Shoulders end on one line, like a portrait's crop.
    d.rectangle((0, round(big * 0.775), big, big), fill=BACK)
    return img.resize((SIZE, SIZE), Image.Resampling.LANCZOS)


def main() -> None:
    draw().save(OUT, optimize=True)
    print(OUT)


if __name__ == "__main__":
    main()
