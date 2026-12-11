"""Huxley's watch icon, as a Liquid Glass Icon Composer document.

The brand mark from web/public/icon-512.png: a cream Instrument Serif italic "h" on coral.
The glyph is traced from the bundled font, so it is the same letter as the site's. watchOS
crops icons to a circle, so the letter sits well inside it.

Writes Huxley/AppIcon.icon (icon.json + Assets/h.svg); Xcode compiles it into the glass icon
and a flat fallback. With a path argument, also renders a preview with Xcode's ictool, circle
cropped, at large size and at real watch sizes.

    uv run --with fonttools --with pillow python3 scripts/render_icon.py [preview.png]
"""

import json
import os
import shutil
import subprocess
import sys

from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONT = os.path.join(ROOT, "Huxley", "Fonts", "InstrumentSerif-Italic.ttf")
DOC = os.path.join(ROOT, "Huxley", "AppIcon.icon")
ICTOOL = (
    "/Applications/Xcode.app/Contents/Applications/Icon Composer.app/Contents/Executables/ictool"
)

# Coral, lit from above: the site's --hux-coral in the middle of the run.
FILL = ("#EE5E56", "#D8424A")
CREAM = "#FDF9F7"
GLYPH_HEIGHT = 640  # px of the 1024 canvas; the circle crop leaves room around it


def p3(hexc):
    r, g, b = (int(hexc[i : i + 2], 16) / 255 for i in (1, 3, 5))
    return "display-p3:%.5f,%.5f,%.5f,1.00000" % (r, g, b)


def glyph_path():
    font = TTFont(FONT)
    glyphs = font.getGlyphSet()
    name = font.getBestCmap()[ord("h")]
    bounds = BoundsPen(glyphs)
    glyphs[name].draw(bounds)
    x0, y0, x1, y1 = bounds.bounds
    scale = GLYPH_HEIGHT / (y1 - y0)
    # Centre the ink box (flip y: fonts grow up, SVG grows down). The italic's ink leans
    # right, so nudge it left a touch to sit optically centred.
    dx = 512 - (x0 + x1) / 2 * scale - 8
    dy = 512 + (y0 + y1) / 2 * scale
    svg = SVGPathPen(glyphs)
    glyphs[name].draw(TransformPen(svg, (scale, 0, 0, -scale, dx, dy)))
    return svg.getCommands()


def write_doc():
    if os.path.isdir(DOC):
        shutil.rmtree(DOC)
    os.makedirs(os.path.join(DOC, "Assets"))
    with open(os.path.join(DOC, "Assets", "h.svg"), "w") as fh:
        fh.write(
            '<svg xmlns="http://www.w3.org/2000/svg" width="1024" height="1024" viewBox="0 0 1024 1024">'
            f'<path d="{glyph_path()}" fill="{CREAM}"/></svg>\n'
        )
    doc = {
        "fill": {"linear-gradient": [p3(c) for c in FILL]},
        "groups": [
            {
                "layers": [{"glass": True, "image-name": "h.svg", "name": "h"}],
                "shadow": {"kind": "neutral", "opacity": 0.5},
                "translucency": {"enabled": False, "value": 0.0},
            }
        ],
        "supported-platforms": {"circles": ["watchOS"]},
    }
    with open(os.path.join(DOC, "icon.json"), "w") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")


def preview(out):
    from PIL import Image, ImageDraw

    raw = out.replace(".png", ".raw.png")
    subprocess.run(
        [
            ICTOOL,
            DOC,
            "--export-image",
            "--output-file",
            raw,
            "--platform",
            "watchOS",
            "--rendition",
            "Default",
            "--width",
            "1024",
            "--height",
            "1024",
            "--scale",
            "1",
        ],
        check=True,
        capture_output=True,
    )
    img = Image.open(raw).convert("RGBA")
    bg = Image.new("RGBA", img.size, (0, 0, 0, 255))
    bg.alpha_composite(img)
    img = bg.convert("RGB")
    sheet = Image.new("RGB", (560, 300), (0, 0, 0))
    for size, (x, y) in ((260, (20, 20)), (100, (320, 40)), (56, (440, 62))):
        small = img.resize((size, size), Image.LANCZOS)
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
        sheet.paste(small, (x, y), mask)
    sheet.save(out)


if __name__ == "__main__":
    write_doc()
    print("wrote", DOC)
    if len(sys.argv) > 1:
        preview(sys.argv[1])
        print("preview", sys.argv[1])
