"""Labelled plan of both faces of the walkie board's rough floorplan (T1.64 gate 3).

uv run --with matplotlib python render/floorplan_plan.py out/floorplan/fp_plan.png
"""

import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Circle, Polygon, Rectangle

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from huxcase import board_floorplan as fp

COL = {
    "lte": "#d9302a",
    "core": "#2f63d6",
    "power": "#f2a516",
    "audio": "#00a196",
    "conn": "#f1f0ea",
    "test": "#c9a24f",
    "led": "#9a4de0",
}
SHORT = {
    "A7670SA + RF feed + VBAT caps": "LTE modem\nA7670SA\n+ feed, caps",
    "Modem bulk, 3 x 7343 (one empty)": "modem bulk\n600 µF",
    "ESP32-S3-WROOM-1U": "ESP32-S3\nmodule",
    "BQ25601 + inductor": "charger",
    "TPA2013D1 amp + inductor": "amp",
    "ES7210 mic ADC": "mic ADC",
    "ES8311 codec": "codec",
    "Second mic (empty)": "mic 2\n(empty)",
    "Front light (WS2812)": "",
    "USB + dock OR, TVS, ESD": "USB/dock\nOR, TVS",
    "Modem key, reset, SIM ESD": "modem\nkey, ESD",
    "Modem power switch": "",
    "BQ27220 gauge + shunt": "gauge",
    "DW01A + FETs": "cell\nprotect",
    "ESP boot, EN": "boot",
    "LED switch": "LED\nsw",
    "Level shifters": "level\nshift",
    "3.3 V LDO": "LDO",
    "Jig pads: power": "jig\npower",
    "Jig pads: ESP": "jig\nESP",
    "Jig pads: modem USB": "jig\nmodem",
    "Jig pads: audio": "jig\naudio",
    "Nano-SIM": "nano-SIM",
    "Watchdog": "watch-\ndog",
    "Fuses": "fuses",
    "Cell plug 1": "cell 1",
    "Cell plug 2": "cell 2",
    "NTC plug": "NTCs",
    "Dock plug": "dock",
    "Speaker plug": "speaker",
    "Key plug": "key",
    "Lever plug": "lever",
    "USB-C": "USB-C",
    "Mic": "mic",
}
fig, axes = plt.subplots(1, 2, figsize=(16, 8.4))
for ax, face, title in (
    (axes[0], fp.FRONT, "Front face: toward the faceplate (6 mm of room)"),
    (axes[1], fp.BACK, "Back face: toward the cells (seen through the board)"),
):
    # case context
    ax.add_patch(Rectangle((-32.6, 40), 65.2, 61.6, fc="none", ec="#888", lw=1.2))
    ax.add_patch(Circle((-1.2, 22.8), 20, fc="#e6e6e6", ec="#aaa"))
    ax.text(-1.2, 38, "speaker", ha="center", fontsize=10, color="#777")
    if face == fp.BACK:
        for x0, x1 in ((-31.4, -12.4), (10.0, 29.0)):
            ax.add_patch(
                Rectangle(
                    (x0, 44.0), x1 - x0, 35.2, fc="none", ec="#9fe0c8", lw=1.4, ls="--", zorder=2.6
                )
            )
        ax.add_patch(
            Rectangle(
                (-28.9, 63.0),
                55.4,
                16.4,
                fc="white",
                ec="white",
                lw=1,
                ls=":",
                zorder=1.5,
                alpha=0.12,
            )
        )
        ax.text(
            -11.0, 80.3, "cell bridge behind: parts ≤ 1.2 mm", fontsize=8, color="#cfe", zorder=4
        )
        ax.text(-24.5, 41.0, "cell 1 behind", fontsize=8, color="#488")
        ax.text(14.0, 41.0, "cell 2 behind", fontsize=8, color="#488")
        ax.add_patch(
            Rectangle((-27.8, 87.2), 18.6, 11.8, fc="none", ec="#f9a", lw=1.2, ls="--", zorder=2.6)
        )
        ax.text(-27.4, 99.6, "rocker", fontsize=8, color="#a55")
        ax.add_patch(
            Rectangle((11.7, 85.1), 7.3, 12.0, fc="none", ec="#f9a", lw=1.2, ls="--", zorder=2.6)
        )
        ax.text(12.0, 97.6, "lever\nswitch", fontsize=8, color="#a55")
    else:
        for mx, mz in ((19.3, 89.7), (19.3, 55.2)):
            ax.add_patch(Circle((mx, mz), 3.2, fc="none", ec="#00a196", lw=1.2, ls="--", zorder=5))
        ax.add_patch(
            Circle((-27.2, 63.1), 2.0, fc="none", ec="#9a4de0", lw=1.2, ls="--", zorder=5)
        )
        ax.annotate(
            "faceplate's mic ports\n(kept, as today)",
            (22.5, 89.7),
            (24.5, 96.0),
            fontsize=8,
            color="#077",
            arrowprops=dict(arrowstyle="-", color="#077", lw=0.8),
        )
        ax.annotate(
            "light hole\n(kept)",
            (-28.5, 64.5),
            (-38.5, 70),
            fontsize=8,
            color="#73c",
            arrowprops=dict(arrowstyle="-", color="#73c", lw=0.8),
        )
        ax.annotate(
            "USB-C hole\n(kept)",
            (-31, 72.4),
            (-40, 77),
            fontsize=8,
            color="#555",
            arrowprops=dict(arrowstyle="-", color="#555", lw=0.8),
        )
        ax.annotate("lever", (31, 70), (33.5, 70), fontsize=9, color="#e66a00")
        ax.add_patch(Rectangle((30.4, 43.0), 2.4, 56, fc="#ffb066", ec="#e66a00", lw=1))
    ax.add_patch(Polygon(fp.OUTLINE, closed=True, fc="#1d5a32", ec="#0c2e18", lw=1.5, zorder=1))
    for hx, hz in fp.HOLES:
        ax.add_patch(Circle((hx, hz), fp.HOLE_D / 2, fc="white", ec="#0c2e18", zorder=2))
        ax.add_patch(
            Circle((hx, hz), fp.HOLE_KEEP, fc="none", ec="#9c9", lw=0.8, ls=":", zorder=2)
        )
    for hx, hz in fp.TOOLING:
        ax.add_patch(Circle((hx, hz), 0.75, fc="white", ec="#0c2e18", zorder=2))
    for name, g, fc, x0, z0, w, h, _t in fp.BLOCKS:
        if fc != face:
            continue
        ax.add_patch(Rectangle((x0, z0), w, h, fc=COL[g], ec="#222", lw=0.6, zorder=3))
        lab = SHORT.get(name, "" if name.startswith("LED") else name)
        if lab:
            dark = g in ("conn", "power", "test")
            ax.text(
                x0 + w / 2,
                z0 + h / 2,
                lab,
                ha="center",
                va="center",
                zorder=4,
                fontsize=9.5 if w * h > 150 else 7.5,
                color="#111" if dark else "white",
                weight="bold",
            )
    if face == fp.BACK:
        ax.text(
            1.0,
            86.0,
            "7 LEDs: light into the frosted top",
            ha="center",
            fontsize=8,
            color="white",
            zorder=4,
        )
    used = sum(b[5] * b[6] for b in fp.BLOCKS if b[2] == face)
    ax.set_title(
        f"{title}\n{used:.0f} mm² of parts, {used / (fp.outline_area() - 3 * 3.1416 * fp.HOLE_KEEP**2):.0%} of the face",
        fontsize=12,
    )
    ax.set_xlim(-42, 38)
    ax.set_ylim(31, 104)
    ax.set_aspect("equal")
    ax.axis("off")
handles = [Rectangle((0, 0), 1, 1, fc=COL[k], ec="#222") for k in fp.GROUPS]
fig.legend(
    handles,
    [v[0] for v in fp.GROUPS.values()],
    loc="lower center",
    ncol=7,
    fontsize=11,
    frameon=False,
    bbox_to_anchor=(0.5, 0.0),
)
fig.suptitle("Walkie board rough floorplan, in the HX-1 case (front view, mm)", fontsize=15)
fig.savefig(sys.argv[1], dpi=90, bbox_inches="tight")
