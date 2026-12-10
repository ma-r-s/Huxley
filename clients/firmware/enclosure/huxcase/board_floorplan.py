"""Rough floorplan of the walkie board (T1.64 gate 3) in the HX-1 case.

The custom board replaces the round Waveshare board where it stands today,
so it is fitted against the case model here before anything is drawn in
KiCad. Blocks are the courtyards of part groups, not parts: the floorplan
fixes which face each group sits on, the outline, the holes, the plugs,
the antennas and the dock, and leaves the placement inside each block to
the layout. See clients/firmware/docs/board.md, "Rough floorplan".

Device frame (as huxcase): x to the right seen from the front, z up, -y
toward the faceplate. Blocks are (x0, z0) lower-left corner, (w, h) size
in x and z, t height off their face.

    uv run python -m huxcase.board_floorplan out/floorplan   # fit check + GLB
    uv run pytest tests/test_board_floorplan.py
"""

from __future__ import annotations

import math
import sys
from pathlib import Path
from typing import NamedTuple

from build123d import Box, Color, Compound, Cylinder, Polyline, Pos, Rot, Solid, extrude, make_face

from huxcase import hardware as hw
from huxcase.concepts import hx1

BOARD_T = 1.6  # JLC's standard 4-layer stackup; the LTE feed is designed for it
FRONT_Y = hx1.BOARD_TOP_Y  # the board's front face stays where today's is (USB-C height)
BACK_Y = FRONT_Y + BOARD_T

# The case's free section at the board's depth (every slice from its front
# face to its back face), 0.4 mm in. Notches: the USB-C boss on the left,
# the lever's pivot on the right; the top corners clear the tub's blocks for
# the face screws' inserts.
OUTLINE = [
    (-32.2, 44.9), (29.9, 44.9), (29.9, 45.6), (29.6, 45.6), (29.6, 54.4), (29.9, 54.4),
    (29.9, 84.7), (22.9, 91.7), (22.9, 100.9), (-22.9, 100.9), (-22.9, 91.7), (-32.2, 82.4),
    (-32.2, 80.8), (-29.4, 80.8), (-29.4, 64.0), (-32.2, 64.0),
]  # fmt: skip
HOLE_D = 2.9  # M2.5 clearance, as today; the reprinted faceplate's standoffs move here
HOLE_KEEP = 2.8  # radius kept clear round each hole on both faces
HOLES = [(-29.8, 58.8), (27.0, 60.0), (1.0, 96.5)]
TOOLING_D = 1.5  # unplated, for the test jig's locating pins
TOOLING = [(-30.9, 62.5), (21.3, 99.3)]

# Room off each face, from the case model: 6.0 mm to the faceplate; behind,
# 2.1 mm under the cell bridge's bar, 4.1 over the holders, 3.85 under the
# rocker, 5.6 under the tub's ribs, deep in the channel between the cells
# (x -11.4..9, z < 63), where today's plugs sit.
FRONT_LIMIT = 5.5
BACK_LIMITS = [  # x0, x1, z0, z1, tallest part allowed
    (-28.9, 26.5, 63.0, 79.4, 1.2),
    (-32.4, -11.4, 44.0, 82.7, 3.5),
    (9.0, 30.0, 44.0, 82.7, 3.5),
    (-27.8, -9.2, 87.2, 99.0, 3.2),
    (-30.7, 15.7, 82.8, 97.4, 5.0),
    (11.4, 14.7, 96.7, 98.2, 2.1),
]

GROUPS = {
    "lte": ("LTE modem", (0.85, 0.19, 0.16)),
    "core": ("ESP32-S3", (0.18, 0.39, 0.84)),
    "power": ("Power", (0.95, 0.65, 0.09)),
    "audio": ("Audio", (0.0, 0.63, 0.59)),
    "conn": ("Plugs", (0.95, 0.94, 0.92)),
    "test": ("Jig pads", (0.79, 0.64, 0.31)),
    "led": ("Lights", (0.6, 0.3, 0.88)),
}

FRONT, BACK = "front", "back"


class Block(NamedTuple):
    name: str
    group: str
    face: str
    x0: float
    z0: float
    w: float
    h: float
    t: float


# Front: the heavy and tall parts, reflowed last, right side up. Back: light
# parts, the jig's pads (pasted), and the plugs in the channel between the
# cells, where every wire already comes up.
BLOCKS = [
    Block("A7670SA + RF feed + VBAT caps", "lte", FRONT, -12.0, 45.3, 28.0, 28.0, 2.4),
    Block("Modem bulk, 3 x 7343 (one empty)", "lte", FRONT, -25.4, 57.0, 12.9, 7.5, 3.1),
    Block("ESP32-S3-WROOM-1U", "core", FRONT, -21.0, 81.3, 18.0, 19.2, 3.2),
    Block("USB-C", "conn", FRONT, -29.4, 67.9, 7.15, 9.0, 3.3),
    Block("BQ25601 + inductor", "power", FRONT, -31.5, 45.3, 11.0, 10.0, 2.0),
    Block("Front light (WS2812)", "led", FRONT, -28.2, 62.1, 2.0, 2.0, 0.84),
    Block("ES7210 mic ADC", "audio", FRONT, 5.0, 91.5, 9.0, 9.0, 1.0),
    Block("ES8311 codec", "audio", FRONT, 17.5, 63.5, 8.0, 8.0, 1.0),
    Block("Mic", "audio", FRONT, 17.55, 88.4, 3.5, 2.65, 1.0),
    Block("Second mic (empty)", "audio", FRONT, 17.55, 53.9, 3.5, 2.65, 1.0),
    Block("TPA2013D1 amp + inductor", "audio", FRONT, 17.0, 45.3, 10.0, 7.5, 1.8),
    Block("Cell plug 1", "conn", BACK, -11.0, 45.5, 8.0, 5.0, 5.8),
    Block("Cell plug 2", "conn", BACK, -11.0, 51.5, 8.0, 5.0, 5.8),
    Block("NTC plug", "conn", BACK, -11.0, 57.5, 8.0, 5.0, 5.8),
    Block("Dock plug", "conn", BACK, 0.5, 45.5, 8.0, 5.0, 5.8),
    Block("Speaker plug", "conn", BACK, 0.5, 51.5, 8.0, 5.0, 5.8),
    Block("Key plug", "conn", BACK, 0.5, 57.5, 8.0, 5.0, 5.8),
    Block("Lever plug", "conn", BACK, 18.5, 83.0, 7.0, 5.0, 5.8),
    Block("Nano-SIM", "lte", BACK, 10.0, 45.3, 13.5, 14.5, 1.5),
    Block("Modem key, reset, SIM ESD", "lte", BACK, -10.0, 64.0, 8.0, 8.0, 1.1),
    Block("Modem power switch", "lte", BACK, -15.5, 56.5, 3.4, 5.0, 1.0),
    Block("Level shifters", "lte", BACK, -6.5, 74.0, 8.0, 6.8, 1.2),
    Block("USB + dock OR, TVS, ESD", "power", BACK, -21.5, 67.5, 7.0, 8.0, 1.1),
    Block("3.3 V LDO", "power", BACK, -12.0, 74.5, 5.0, 5.0, 0.6),
    Block("Fuses", "power", BACK, -14.8, 45.3, 3.2, 9.6, 1.6),
    Block("DW01A + FETs", "power", BACK, -23.8, 45.3, 8.3, 8.0, 1.2),
    Block("BQ27220 gauge + shunt", "power", BACK, -26.5, 55.0, 5.0, 7.5, 0.8),
    Block("Watchdog", "power", BACK, -21.0, 56.0, 5.0, 5.0, 1.1),
    Block("ESP boot, EN", "core", BACK, -20.0, 82.0, 6.0, 4.0, 1.0),
    Block("LED switch", "led", BACK, 4.0, 64.0, 5.0, 5.0, 1.0),
    Block("Jig pads: power", "test", BACK, -31.8, 45.3, 7.5, 7.5, 0.05),
    Block("Jig pads: ESP", "test", BACK, -22.4, 92.0, 7.5, 7.5, 0.05),
    Block("Jig pads: modem USB", "test", BACK, -10.0, 92.0, 7.5, 7.5, 0.05),
    Block("Jig pads: audio", "test", BACK, 4.5, 92.0, 7.5, 7.5, 0.05),
] + [
    # The lights: a bar above the cells, where the light reaches the frosted top.
    Block(f"LED {k + 1}", "led", BACK, -9.0 + 3.0 * k, 88.5, 2.0, 2.0, 0.84)
    for k in range(7)
]

# Off the board. Antennas: flat on the inside of the roof, 22 mm from the
# cell cans. Dock: a bought 4-pin magnetic pogo receptacle (hard-gold
# contacts, magnets built in) in the floor between the cell holders, wired to
# the dock plug; so no board copper is ever touched.
ANTENNAS = {"LTE flex dipole": (-27.0, 27.0, 1.0, 15.0), "Wi-Fi flex": (-22.0, -2.0, -14.0, -5.0)}
DOCK = {
    "contacts": (-7.2, 4.8, 3.0, 11.0),
    "magnet_l": (-10.7, -7.7, 5.5, 8.5),
    "magnet_r": (5.3, 8.3, 5.5, 8.5),
}


def _inside(x: float, z: float) -> bool:
    hit = False
    for (x0, z0), (x1, z1) in zip(OUTLINE, OUTLINE[1:] + OUTLINE[:1], strict=True):
        if (z0 > z) != (z1 > z) and x < x0 + (z - z0) * (x1 - x0) / (z1 - z0):
            hit = not hit
    return hit


def _edge_distance(x: float, z: float) -> float:
    best = math.inf
    for (x0, z0), (x1, z1) in zip(OUTLINE, OUTLINE[1:] + OUTLINE[:1], strict=True):
        dx, dz = x1 - x0, z1 - z0
        t = max(0.0, min(1.0, ((x - x0) * dx + (z - z0) * dz) / (dx * dx + dz * dz)))
        best = min(best, math.hypot(x - x0 - t * dx, z - z0 - t * dz))
    return best


def outline_area() -> float:
    pts = OUTLINE
    return (
        abs(
            sum(
                x0 * z1 - x1 * z0
                for (x0, z0), (x1, z1) in zip(pts, pts[1:] + pts[:1], strict=True)
            )
        )
        / 2
    )


def fill(face: str) -> float:
    """Courtyard area on a face over the face's usable area (holes' keep-outs off)."""
    used = sum(b.w * b.h for b in BLOCKS if b.face == face)
    return used / (outline_area() - len(HOLES) * math.pi * HOLE_KEEP**2)


def check_2d(edge: float = 0.3, gap: float = 0.4) -> list[str]:
    """Every block on the board, apart from its neighbours, clear of the holes, short enough."""
    errs = []
    for b in BLOCKS:
        pts = [(b.x0 + i * b.w / 8, b.z0 + j * b.h / 8) for i in range(9) for j in range(9)]
        rim = [p for p in pts if p[0] in (b.x0, b.x0 + b.w) or p[1] in (b.z0, b.z0 + b.h)]
        if not all(_inside(*p) for p in pts):
            errs.append(f"{b.name}: off the board")
        elif b.name != "USB-C" and min(_edge_distance(*p) for p in rim) < edge - 1e-6:
            errs.append(f"{b.name}: within {edge} mm of the edge")
        for (hx, hz), keep in [(h, HOLE_KEEP) for h in HOLES] + [(h, TOOLING_D) for h in TOOLING]:
            nx, nz = min(max(hx, b.x0), b.x0 + b.w), min(max(hz, b.z0), b.z0 + b.h)
            if math.hypot(hx - nx, hz - nz) < keep - 1e-6:
                errs.append(f"{b.name}: in the keep-out of the hole at ({hx}, {hz})")
        if b.face == FRONT and b.t > FRONT_LIMIT:
            errs.append(f"{b.name}: {b.t} mm tall, the front has {FRONT_LIMIT}")
        if b.face == BACK:
            for x0, x1, z0, z1, lim in BACK_LIMITS:
                over = b.x0 < x1 and x0 < b.x0 + b.w and b.z0 < z1 and z0 < b.z0 + b.h
                if over and b.t > lim:
                    errs.append(f"{b.name}: {b.t} mm tall where the back has {lim}")
    for i, a in enumerate(BLOCKS):
        for b in BLOCKS[i + 1 :]:
            if a.face == b.face and (
                a.x0 < b.x0 + b.w + gap - 1e-6
                and b.x0 < a.x0 + a.w + gap - 1e-6
                and a.z0 < b.z0 + b.h + gap - 1e-6
                and b.z0 < a.z0 + a.h + gap - 1e-6
            ):
                errs.append(f"{a.name} and {b.name} overlap ({a.face})")
    return errs


def _box(x0: float, x1: float, y0: float, y1: float, z0: float, z1: float) -> Solid:
    return Pos((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2) * Box(x1 - x0, y1 - y0, z1 - z0)


def board_solid() -> Solid:
    face = make_face(Polyline(*[(x, 0.0, z) for x, z in OUTLINE], close=True))
    solid = extrude(face, amount=BOARD_T, dir=(0, 1, 0))
    solid = Pos(0, FRONT_Y, 0) * solid
    for (hx, hz), d in [(h, HOLE_D) for h in HOLES] + [(h, TOOLING_D) for h in TOOLING]:
        solid -= Pos(hx, (FRONT_Y + BACK_Y) / 2, hz) * Rot(90, 0, 0) * Cylinder(d / 2, 5)
    return solid


def block_solid(b: Block) -> Solid:
    if b.face == FRONT:
        return _box(b.x0, b.x0 + b.w, FRONT_Y - b.t, FRONT_Y, b.z0, b.z0 + b.h)
    return _box(b.x0, b.x0 + b.w, BACK_Y, BACK_Y + b.t, b.z0, b.z0 + b.h)


def todays_board_features() -> Solid:
    """The faceplate's standoffs and centring posts for today's round board. The
    faceplate reprinted for spin 1 moves its standoffs to HOLES and drops the posts;
    its outside, mic ports and light hole stay."""
    keep = None
    for bx, by in hw.HOLES:
        x, z = hx1.X0 + by, hx1.BOARD_Z - bx
        c = Pos(x, FRONT_Y, z) * Rot(90, 0, 0) * Cylinder(4.0, 12)
        keep = c if keep is None else keep + c
    for deg in hx1.BOARD_CENTRING:
        r = hw.PCB_R + 1.0
        bx, by = r * math.cos(math.radians(deg)), r * math.sin(math.radians(deg))
        c = Pos(hx1.X0 + by, FRONT_Y, hx1.BOARD_Z - bx) * Rot(90, 0, 0) * Cylinder(3.0, 12)
        keep = c + keep
    assert keep is not None
    return keep


def case_hits(concept) -> list[tuple[str, str, float]]:
    """(block, case part, mm^3) for every overlap with the case. Today's board and
    its wires are left out (the new board is wired anew), as are the faceplate's
    features that only today's board uses."""
    skip_kinds = {"wire_red", "wire_black", "wire_white"}
    old = todays_board_features()
    parts = []
    for p in concept.parts:
        if p.name.startswith("board_") or p.kind in skip_kinds:
            continue
        parts.append((p.name, p.shape - old if p.name == "faceplate" else p.shape))
    hits = []
    for name, solid in [("board", board_solid())] + [(b.name, block_solid(b)) for b in BLOCKS]:
        for pname, shape in parts:
            v = (solid & shape).volume
            if v > 0.01:
                hits.append((name, pname, round(v, 2)))
    return hits


def export_glb(concept, path: Path) -> None:
    """The case (today's board and wires out), the new board, the antennas and the dock."""
    from build123d import export_gltf

    children = []

    def add(shape, kind, name, rgb):
        shape.label = f"{kind}__{name}"
        shape.color = Color(*rgb)
        children.append(shape)

    for p in concept.parts:
        if not p.name.startswith("board_") and not p.kind.startswith("wire_"):
            add(p.shape, p.kind, p.name, (0.6, 0.6, 0.6))
    add(board_solid(), "newpcb", "board", (0.05, 0.25, 0.12))
    for b in BLOCKS:
        add(
            block_solid(b),
            f"grp_{b.group}",
            b.name.replace(" ", "_").replace(",", ""),
            GROUPS[b.group][1],
        )
    roof = hx1.H - hx1.T
    for name, (x0, x1, y0, y1) in ANTENNAS.items():
        kind = "ant_lte" if "LTE" in name else "ant_wifi"
        add(
            _box(x0, x1, y0, y1, roof - 0.3, roof - 0.02),
            kind,
            name.replace(" ", "_"),
            (0.8, 0.5, 0.1),
        )
    for name, (x0, x1, y0, y1) in DOCK.items():
        if name == "contacts":
            s = _box(x0, x1, y0, y1, -0.01, hx1.T + 3.0)
        else:
            s = Pos((x0 + x1) / 2, (y0 + y1) / 2, 0.8) * Cylinder((x1 - x0) / 2, 1.6)
        add(s, "dock", name, (0.85, 0.7, 0.2))
    path.parent.mkdir(parents=True, exist_ok=True)
    export_gltf(
        Compound(children=children),
        str(path),
        binary=True,
        linear_deflection=0.04,
        angular_deflection=0.25,
    )


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("out/floorplan")
    errs = check_2d()
    for face in (FRONT, BACK):
        print(f"{face}: {fill(face):.0%} of the face in courtyards")
    c = hx1.build()
    hits = case_hits(c)
    for e in errs:
        print("2D:", e)
    for h in hits:
        print("case:", h)
    if errs or hits:
        return 1
    export_glb(c, out / "floorplan.glb")
    print("wrote", out / "floorplan.glb")
    return 0


if __name__ == "__main__":
    sys.exit(main())
