"""Labelled plan of the walkie board's rough floorplan (T1.64 gate 3): both
faces of the board, and the roof seen from above with the antennas.

uv run --with matplotlib python render/floorplan_plan.py out/floorplan/fp_plan.png
"""

import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Circle, Polygon, Rectangle

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from build123d import Box, Pos
from huxcase import board_floorplan as fp
from huxcase.concepts import hx1

COL = {
    "lte": "#d9302a",
    "core": "#2f63d6",
    "power": "#f2a516",
    "audio": "#00a196",
    "conn": "#f1f0ea",
    "test": "#c9a24f",
    "led": "#9a4de0",
    "keep": "#bdbdbd",
}
SHORT = {
    "ESP32-S3-WROOM-1": "ESP32-S3\nWROOM-1",
    "A7670SA": "LTE modem\nA7670SA",
    "USB ESD": "ESD",
    "Dock TVS": "TVS",
    "Key TVS": "TVS",
    "Lever TVS": "TVS",
    "Modem VBAT caps": "VBAT\ncaps",
    "SIM card's way out": "card out",
    "RF feed: pi + TVS": "RF",
    "USB + dock OR": "OR",
    "Input OVP": "OVP",
    "BQ25601 charger": "charger",
    "3.3 V LDO": "LDO",
    "Mic": "mic",
    "Second mic (empty)": "mic 2\n(empty)",
    "ES7210 mic ADC + echo network": "mic ADC\n+ echo ref",
    "ES8311 codec": "codec",
    "TPA2013D1 amp": "amp",
    "USB-C": "USB-C",
    "Cell plug 1": "cell 1",
    "Cell plug 2": "cell 2",
    "NTC plug": "NTCs",
    "Dock plug": "dock",
    "Speaker plug": "speaker",
    "Key plug": "key",
    "Lever plug": "lever",
    "LTE u.FL": "u.FL",
    "USB-C shell legs": "USB-C\nlegs",
    "Modem bulk, 3 x 7343": "modem bulk\n3 x 7343",
    "Modem power switch": "modem\nswitch",
    "Modem key, reset": "key,\nreset",
    "Nano-SIM": "nano-SIM",
    "SIM ESD": "SIM\nESD",
    "Fuses": "fuses",
    "Key one-shot": "key\n1-shot",
    "Level shifter": "level\nshift",
    "Watchdog": "watch-\ndog",
    "LED switch": "LED\nswitch",
    "DW01A + FETs": "cell\nprotect",
    "BQ27220 gauge + shunt": "gauge",
    "Jig pads: power": "jig\npower",
    "Jig pads: ESP": "jig\nESP",
    "Jig pads: modem USB": "jig\nmodem",
    "Jig pads: audio": "jig\naudio",
}

case = hx1.build()
P = {p.name: p.shape for p in case.parts}
clear = fp.antenna_clearances(case)

fig = plt.figure(figsize=(25, 8.8))
gs = fig.add_gridspec(1, 3, width_ratios=[1, 1, 1.05])
axes = [fig.add_subplot(gs[0, i]) for i in range(3)]


def board_face(ax, face, title):
    ax.add_patch(Rectangle((-32.6, 40), 65.2, 61.6, fc="none", ec="#888", lw=1.2))
    ax.add_patch(Circle((-1.2, 22.8), 20, fc="#e6e6e6", ec="#aaa"))
    ax.text(-1.2, 38, "speaker", ha="center", fontsize=10, color="#777")
    if face == fp.BACK:
        for x0, x1 in ((-31.4, -12.4), (10.0, 29.0)):
            ax.add_patch(
                Rectangle(
                    (x0, 44.0), x1 - x0, 35.2, fc="none", ec="#9fe0c8", lw=1.4, ls="--", zorder=5
                )
            )
        ax.add_patch(
            Rectangle((-28.9, 63.0), 55.4, 16.4, fc="none", ec="#cfe", lw=1.2, ls=":", zorder=5)
        )
        ax.text(-24.5, 41.0, "cell 1 behind", fontsize=8, color="#488")
        ax.text(14.0, 41.0, "cell 2 behind", fontsize=8, color="#488")
        ax.add_patch(
            Rectangle((-27.8, 87.2), 18.6, 11.8, fc="none", ec="#f9a", lw=1.2, ls="--", zorder=5)
        )
        ax.text(-14.0, 99.6, "rocker", fontsize=8, color="#a55")
        ax.add_patch(
            Rectangle((11.7, 85.1), 7.3, 12.0, fc="none", ec="#f9a", lw=1.2, ls="--", zorder=5)
        )
        ax.text(12.0, 97.6, "talk\nswitch", fontsize=8, color="#a55")
        ax.annotate(
            "LTE lead up to the roof",
            (fp.LEAD_X, 96.0),
            (-41.5, 103.0),
            fontsize=8.5,
            color="#b22",
            arrowprops=dict(arrowstyle="-", color="#b22", lw=0.8),
        )
    else:
        for mx, mz in ((19.3, 89.7), (19.3, 55.2)):
            ax.add_patch(Circle((mx, mz), 3.2, fc="none", ec="#00a196", lw=1.2, ls="--", zorder=5))
        ax.add_patch(
            Circle((-27.2, 63.1), 2.0, fc="none", ec="#9a4de0", lw=1.2, ls="--", zorder=5)
        )
        ax.annotate(
            "faceplate's mic ports\n(kept, as today)",
            (22.5, 89.7),
            (24.5, 95.5),
            fontsize=8,
            color="#077",
            arrowprops=dict(arrowstyle="-", color="#077", lw=0.8),
        )
        ax.annotate(
            "light hole\n(kept)",
            (-28.5, 64.5),
            (-41.5, 66),
            fontsize=8,
            color="#73c",
            arrowprops=dict(arrowstyle="-", color="#73c", lw=0.8),
        )
        ax.annotate(
            "USB-C hole\n(kept)",
            (-31, 72.4),
            (-41.5, 76),
            fontsize=8,
            color="#555",
            arrowprops=dict(arrowstyle="-", color="#555", lw=0.8),
        )
        ax.annotate(
            "Wi-Fi antenna: the module's top 6 mm\nover the cut-out (no board 15 mm left)",
            (5.0, 98.0),
            (-41.5, 103.0),
            fontsize=8.5,
            color="#24c",
            arrowprops=dict(arrowstyle="-", color="#24c", lw=0.8),
        )
        ax.annotate("lever", (31, 70), (33.5, 70), fontsize=9, color="#e66a00")
        ax.add_patch(Rectangle((30.4, 43.0), 2.4, 56, fc="#ffb066", ec="#e66a00", lw=1))
    ax.add_patch(Polygon(fp.OUTLINE, closed=True, fc="#1d5a32", ec="#0c2e18", lw=1.5, zorder=1))
    for hx, hz in fp.HOLES:
        ax.add_patch(Circle((hx, hz), fp.HOLE_D / 2, fc="white", ec="#0c2e18", zorder=2))
        ax.add_patch(
            Circle((hx, hz), fp.HOLE_KEEP, fc="none", ec="#9c9", lw=0.8, ls=":", zorder=2)
        )
    for b in fp.BLOCKS:
        if b.face != face:
            continue
        on = b.h - b.over
        hatch = "////" if b.group == "keep" else None
        ax.add_patch(
            Rectangle(
                (b.x0, b.z0), b.w, on, fc=COL[b.group], ec="#222", lw=0.6, zorder=3, hatch=hatch
            )
        )
        if b.over:  # the antenna end, hanging over the cut-out
            ax.add_patch(
                Rectangle(
                    (b.x0, b.z0 + on),
                    b.w,
                    b.over,
                    fc="#9db8f0",
                    ec="#222",
                    lw=0.6,
                    zorder=3,
                    hatch="...",
                )
            )
        lab = SHORT.get(b.name, "")
        if lab:
            dark = b.group in ("conn", "power", "test", "keep")
            ax.text(
                b.x0 + b.w / 2,
                b.z0 + on / 2,
                lab,
                ha="center",
                va="center",
                zorder=4,
                fontsize=9.5 if b.w * on > 150 else 7,
                color="#111" if dark else "white",
                weight="bold",
            )
    for mx, mz in fp.MIC_PORTS:  # the holes under the bottom-port mics
        ax.add_patch(Circle((mx, mz), fp.MIC_HOLE_D / 2, fc="white", ec="#111", lw=0.5, zorder=5))
    if face == fp.BACK:
        ax.text(-1.0, 95.6, "7 lights", ha="center", fontsize=8, color="#7a3cc0", zorder=6)
    note = (
        "\ndotted: under the cell bridge, parts ≤ 1.2 mm; dashed: the cells"
        if face == fp.BACK
        else "\n"
    )
    ax.set_title(
        f"{title}\nblocks (parts + their routing room): {fp.fill(face):.0%} of the face{note}",
        fontsize=12,
    )
    ax.set_xlim(-42, 38)
    ax.set_ylim(31, 106)
    ax.set_aspect("equal")
    ax.axis("off")


board_face(axes[0], fp.FRONT, "Front face: toward the faceplate (6 mm of room)")
board_face(axes[1], fp.BACK, "Back face: toward the cells (seen through the board)")

# Roof, from above: what is under the antennas, and how far.
ax = axes[2]
roof = hx1.H - hx1.T
sl = P["tub_frosted"] & (Pos(0, 0, roof - 0.15) * Box(80, 60, 0.02))
ax.add_patch(Rectangle((-35, -18), 70, 37.2, fc="#f4f4f4", ec="#888", lw=1.2, zorder=0))
for f in sl.faces():
    if f.normal_at().Z > -0.99:
        continue
    pts = [
        (p.X, p.Y)
        for e in f.outer_wire().edges()
        for p in [e.position_at(t / 8) for t in range(8)]
    ]
    ax.add_patch(Polygon(pts, closed=True, fc="#d9d9d9", ec="#aaa", lw=0.6, zorder=1))
inner = Rectangle((-32.6, -15.6), 65.2, 32.4, fc="white", ec="#888", lw=1.0, zorder=0.5)
ax.add_patch(inner)
for name, col, lab in (
    ("rocker_body", "#444", "rocker"),
    ("rocker_tabs", "#777", "rocker tabs"),
    ("tact_body", "#444", "talk switch"),
    ("tact_legs", "#777", ""),
    ("tact_plate", "#777", ""),
    ("spring", "#777", "spring"),
    ("inserts", "#777", ""),
):
    for so in P[name].solids():
        bb = so.bounding_box()
        ax.add_patch(
            Rectangle(
                (bb.min.X, bb.min.Y),
                bb.max.X - bb.min.X,
                bb.max.Y - bb.min.Y,
                fc=col,
                ec="#222",
                lw=0.5,
                alpha=0.35,
                zorder=2,
            )
        )
        if lab:
            ax.text(
                (bb.min.X + bb.max.X) / 2,
                bb.max.Y + 0.6,
                lab,
                ha="center",
                fontsize=7.5,
                color="#333",
                zorder=6,
            )
            lab = ""
ax.add_patch(
    Rectangle((-32.2, fp.FRONT_Y), 62.1, fp.BOARD_T, fc="#1d5a32", ec="#0c2e18", zorder=3)
)
ax.text(-31.5, fp.FRONT_Y - 2.3, "board (edge on)", fontsize=8, color="#1d5a32")
ax.add_patch(
    Rectangle(
        (fp.WIFI_X[0], fp.FRONT_Y - 3.1),
        fp.WIFI_X[1] - fp.WIFI_X[0],
        3.1,
        fc="#2f63d6",
        ec="#123",
        zorder=4,
    )
)
ax.text(
    7.0,
    fp.FRONT_Y - 4.9,
    "ESP32 module, Wi-Fi antenna",
    ha="center",
    fontsize=8.5,
    color="#24c",
    zorder=6,
)
zx0, zx1, zy0, zy1 = fp.LTE_ZONE
ax.add_patch(
    Rectangle((zx0, zy0), zx1 - zx0, zy1 - zy0, fc="none", ec="#d9302a", lw=1.2, ls="--", zorder=4)
)
for _name, (x0, x1, y0, y1) in fp.ANTENNAS.items():
    ax.add_patch(
        Rectangle(
            (x0, y0), x1 - x0, y1 - y0, fc="#f2a516", ec="#a05a00", lw=1, alpha=0.75, zorder=4
        )
    )
    ax.text(
        (x0 + x1) / 2,
        (y0 + y1) / 2,
        "LTE flex\n30 x 20\n(AANI-FB-0174)",
        ha="center",
        va="center",
        fontsize=9,
        weight="bold",
        zorder=6,
    )
sx0, sx1, sy0, sy1 = fp.LTE_STRIP
ax.add_patch(
    Rectangle((sx0, sy0), sx1 - sx0, sy1 - sy0, fc="none", ec="#d9302a", lw=0.8, ls=":", zorder=4)
)
for name, (x0, x1, y0, y1) in fp.LTE_CANDIDATES.items():
    if name in fp.ANTENNAS:
        continue
    ax.add_patch(
        Rectangle((x0, y0), x1 - x0, y1 - y0, fc="none", ec="#a05a00", lw=1.0, ls="--", zorder=5)
    )
    ax.text(
        x1 - 0.5,
        y0 + 0.5,
        "or 40 x 7 (2JF0224P)",
        ha="right",
        fontsize=7.5,
        color="#a05a00",
        zorder=6,
    )
lead_pts, _ = fp.lead_path()
ax.plot([p[0] for p in lead_pts], [p[1] for p in lead_pts], color="#333", lw=1.6, zorder=6)
ax.text(fp.LEAD_X - 0.6, fp.BACK_Y + 0.6, "lead", ha="right", fontsize=7.5, zorder=6)
ax.text(zx1 + 0.4, zy1 - 1.5, "LTE zone\n34 x 20", fontsize=8, color="#d9302a", zorder=6)
ax.text(-1.0, -17.2, "faceplate", ha="center", fontsize=8.5, color="#777")
ax.text(-1.0, 17.6, "back", ha="center", fontsize=8.5, color="#777")
txt = (
    f"LTE flex: cells {clear['lte to cells'][0]:.0f} mm below; nearest metal {clear['lte to metal'][0]} mm"
    f" ({clear['lte to metal'][1].replace('_', ' ')})\n"
    f"Wi-Fi antenna: nearest metal {clear['wifi to metal'][0]} mm ({clear['wifi to metal'][1].replace('_', ' ')});"
    f" today's: 7.9 mm\n"
    f"Wi-Fi to LTE flex {clear['wifi to lte'][0]} mm; to the LTE lead {clear['wifi to lte lead'][0]} mm"
)
ax.text(-34.5, -27.5, txt, fontsize=9, va="bottom", family="monospace", color="#222")
ax.set_title("Roof from above: the antennas and what is under them", fontsize=12)
ax.set_xlim(-37, 37)
ax.set_ylim(-29, 21)
ax.set_aspect("equal")
ax.axis("off")

handles = [Rectangle((0, 0), 1, 1, fc=COL[k], ec="#222") for k in fp.GROUPS]
fig.legend(
    handles,
    [v[0] for v in fp.GROUPS.values()],
    loc="lower center",
    ncol=8,
    fontsize=11,
    frameon=False,
    bbox_to_anchor=(0.36, 0.0),
)
fig.suptitle("Walkie board rough floorplan v2, in the HX-1 case (mm)", fontsize=15)
fig.savefig(sys.argv[1], dpi=90, bbox_inches="tight")
