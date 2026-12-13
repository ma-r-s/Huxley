"""Shape proposals for the custom-board walkie: the body first, the board after.

Four bodies drawn around the parts the custom board needs (speaker, cell,
board, antennas, headset jack, talk switch), each packed for real: every part
sits inside the cavity and none share room (tests/test_device_shapes.py).

Frame, mm: x right, y back (the front face is y = 0), z up (the bottom is 0).
The talk key is on the right side of every one, as on a walkie-talkie.

    uv run python -m huxcase.device_shapes out/shapes [roll ...]  # GLB + STL blanks + numbers
"""

import json
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path

from build123d import (
    Align,
    Axis,
    Box,
    BuildSketch,
    Circle,
    Color,
    Compound,
    Cylinder,
    Locations,
    Plane,
    Polygon,
    Pos,
    Rectangle,
    RectangleRounded,
    Rot,
    SlotOverall,
    Text,
    chamfer,
    export_gltf,
    export_stl,
    extrude,
    fillet,
)

T = 1.8  # wall

# The parts every body holds. Sources in clients/firmware/docs/device-shape.md.
SPK_D, SPK_H = 40.0, 12.0  # Same Sky CMS-4012-34L200-X7, 4 ohm 3 W, on wires
SPK_THIN_H = 5.0  # the 40 x 5 mm 4 ohm 3 W kind
SPK_GAP = 1.2  # cone travel and gasket, front of the speaker
CELL_D, CELL_L = 22.5, 75.0  # 21700 pack: cell, protection board, wrap
CELL_MAH = 5000
BOARD_T = 1.6
BOARD_FRONT, BOARD_BACK = 3.4, 3.2  # part heights on each face
BOARD_H = BOARD_FRONT + BOARD_T + BOARD_BACK
BOARD_NEED = 1800.0  # mm2 outline: v2's 2,870 of parts and routing + the jack's, 2 faces at 80 %
JACK = (6.5, 12.5, 5.0)  # 3.5 mm four-contact jack: across, deep, tall
TACT = (13.0, 13.0, 7.6)  # 12 x 12 tactile switch: the talk switch, as HX-1's
LTE = (40.0, 7.0, 0.3)  # 2J 2JF0224P flex, the slimmest that works at 700 MHz
WIFI = (18.0, 6.0, 0.8)  # the ESP module's antenna end

DAY_AH = 3.5  # docs/board.md: 19 h idle, 1 h talking, 4 h listening, on LTE
USABLE = 0.9  # down to the modem's ~3.5 V floor
TODAY_CC = 70.0 * 37.0 * 104.0 / 1000  # HX-1's box


@dataclass
class Shape:
    id: str
    name: str
    line: str
    size: tuple[float, float, float]
    body: object  # outer solid, before any opening
    cavity: object
    skin: list[tuple[str, str, object]] = field(default_factory=list)  # kind, name, solid
    parts: list[tuple[str, str, object]] = field(default_factory=list)
    mah: int = CELL_MAH
    cells: str = "1 x 21700"
    cell_g: float = 72.0
    speaker: str = "40 x 12 mm"
    board: tuple[float, float] = (0.0, 0.0)


def box(x0, x1, y0, y1, z0, z1):
    return Pos((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2) * Box(x1 - x0, y1 - y0, z1 - z0)


def cyl_y(x, z, r, y0, y1):
    return Pos(x, (y0 + y1) / 2, z) * Rot(90, 0, 0) * Cylinder(r, y1 - y0)


def cyl_x(y, z, r, x0, x1):
    return Pos((x0 + x1) / 2, y, z) * Rot(0, 90, 0) * Cylinder(r, x1 - x0)


def cyl_z(x, y, r, z0, z1):
    return Pos(x, y, (z0 + z1) / 2) * Cylinder(r, z1 - z0)


def front(sketch, y0, y1):
    """A sketch drawn in front view (x, z) as a solid from y0 to y1."""
    # Plane.XZ's normal is -y, so extrude by -(y1 - y0) from y0.
    return extrude(Plane.XZ.offset(-y0) * sketch, -(y1 - y0))


def speaker(x, z, y0, h=SPK_H):
    """The round speaker, its front frame at y0."""
    s = cyl_y(x, z, SPK_D / 2, y0, y0 + 2.4)
    s += cyl_y(x, z, SPK_D / 2 - 4, y0 + 2.4, y0 + h * 0.62)
    return s + cyl_y(x, z, 11, y0 + h * 0.62, y0 + h)


def rings(x, z, r_max, pitch, d, y0=-1.0, y1=T + 0.2):
    """Holes on rings round one centre: the round grille."""
    pts = [(x, z)]
    for n in range(1, int((r_max - d / 2) / pitch) + 1):
        pts += [
            (
                x + n * pitch * math.cos(2 * math.pi * k / (6 * n)),
                z + n * pitch * math.sin(2 * math.pi * k / (6 * n)),
            )
            for k in range(6 * n)
        ]
    with BuildSketch() as s, Locations(*pts):
        Circle(d / 2)
    return front(s.sketch, y0, y1)


def grid(x, z, nx, nz, pitch, d, y0=-1.0, y1=T + 0.2, r_max=None):
    """A square grid of holes, cut to a circle if r_max."""
    pts = [
        (x + (i - (nx - 1) / 2) * pitch, z + (j - (nz - 1) / 2) * pitch)
        for i in range(nx)
        for j in range(nz)
    ]
    if r_max:
        pts = [p for p in pts if math.hypot(p[0] - x, p[1] - z) <= r_max]
    with BuildSketch() as s, Locations(*pts):
        Circle(d / 2)
    return front(s.sketch, y0, y1)


def sunflower(x, z, r, n, d, y0=-1.0, y1=T + 0.2):
    """Holes in a sunflower spiral: even spacing and a clean round edge."""
    turn = math.pi * (3 - math.sqrt(5))
    pts = []
    for i in range(n):
        q = (r - d / 2) * math.sqrt((i + 0.5) / n)
        pts.append((x + q * math.cos(i * turn), z + q * math.sin(i * turn)))
    with BuildSketch() as s, Locations(*pts):
        Circle(d / 2)
    return front(s.sketch, y0, y1)


def slots(x, z, r, pitch, w, y0=-1.0, y1=T + 0.2):
    """Level slots filling a circle."""
    n = int((r - w / 2) / pitch)
    with BuildSketch() as s:
        for i in range(-n, n + 1):
            half = math.sqrt(max(r * r - (i * pitch) ** 2, 0.0))
            if half * 2 > w * 2:
                with Locations((x, z + i * pitch)):
                    SlotOverall(2 * half, w)
    return front(s.sketch, y0, y1)


def knurled(r, h, n=48, deep=0.35):
    """A knob, axis z, base at 0, fine ridges round it, a soft top edge."""
    k = Cylinder(r, h, align=(Align.CENTER, Align.CENTER, Align.MIN))
    k = chamfer(k.edges().group_by(Axis.Z)[-1], 0.7)
    with BuildSketch() as s:
        for i in range(n):
            a = 2 * math.pi * i / n
            with Locations((r * math.cos(a), r * math.sin(a))):
                Circle(deep)
    cut = extrude(s.sketch, h - 1.6)
    return k - Pos(0, 0, 0.4) * cut


def talk_key(x, y, z0, z1, w, proud, deep=1.6, ridges=True):
    """The talk key on a right-hand wall at x: a long rounded bar, dished where
    the thumb lands, ridged so a thumb finds it."""
    length = z1 - z0
    with BuildSketch(Plane.YZ) as s:
        SlotOverall(length, w, rotation=90)
    key = Pos(x - deep, y, (z0 + z1) / 2) * extrude(s.sketch, deep + proud)
    key = fillet(key.edges().group_by(Axis.X)[-1], min(1.2, proud * 0.45))
    zc = (z0 + z1) / 2
    if ridges:
        for i in (-2, -1, 0, 1, 2):
            key -= box(
                x + proud - 0.5, x + proud + 1, y - w, y + w, zc + i * 3 - 0.5, zc + i * 3 + 0.5
            )
    slot = Pos(x, y, zc) * extrude(Plane.YZ * offset_slot(length, w, 0.5), 3, both=True)
    return key, slot


def offset_slot(length, w, by):
    with BuildSketch() as s:
        SlotOverall(length + 2 * by, w + 2 * by, rotation=90)
    return s.sketch


def lights(pts, y=0.0, d=1.7):
    """Seven pin lights in the front face: (holes, glowing pins)."""
    holes = pins = None
    for x, z in pts:
        h = cyl_y(x, z, d / 2, y - 1, y + T + 0.2)
        p = cyl_y(x, z, d / 2 - 0.02, y + 0.15, y + T)
        holes = h if holes is None else holes + h
        pins = p if pins is None else pins + p
    return holes, pins


def label(text, x, z, size, y=0.0, align=(Align.MIN, Align.MIN)):
    """Printed text on the front face."""
    t = Text(text, font_size=size, font="Helvetica Neue", align=align)
    return extrude(Plane.XZ.offset(-y) * Pos(x, z) * t, 0.06)


def board_part(x0, x1, y0, z0, z1):
    """The board with its parts' room: bare board and two part layers."""
    yb = y0 + BOARD_FRONT
    pcb = box(x0, x1, yb, yb + BOARD_T, z0, z1)
    room = box(x0, x1, y0, y0 + BOARD_H, z0, z1)
    return pcb, room


def chips(x0, x1, y0, z0, z1, items):
    """The big parts drawn on the board: (dx, dz, w, h, t, face)."""
    out = []
    for name, dx, dz, w, h, t, face in items:
        if face == "front":
            a, b = y0 + BOARD_FRONT - t, y0 + BOARD_FRONT
        else:
            a, b = y0 + BOARD_FRONT + BOARD_T, y0 + BOARD_FRONT + BOARD_T + t
        out.append((name, box(x0 + dx, x0 + dx + w, a, b, z0 + dz, z0 + dz + h)))
    return out


def screws_back(pts, y, r=2.4):
    """Counterbored hex-socket screws in the back face at y."""
    holes = heads = None
    for x, z in pts:
        h = cyl_y(x, z, r + 0.25, y - 1.3, y + 1)
        s = cyl_y(x, z, r, y - 1.4, y - 0.35)
        with BuildSketch() as hx:
            Polygon(
                *[
                    (1.25 * math.cos(math.radians(60 * i)), 1.25 * math.sin(math.radians(60 * i)))
                    for i in range(6)
                ]
            )
        s -= Pos(x, 0, z) * front(hx.sketch, y - 1.2, y)
        holes = h if holes is None else holes + h
        heads = s if heads is None else heads + s
    return holes, heads


def usb_c(plane_pos, rot):
    return plane_pos * rot * extrude(SlotOverall(9.4, 3.6), 6, both=True)


# ---------------------------------------------------------------- 1. ROLL
def roll() -> Shape:
    """A thin square face standing on its battery."""
    w, h, d, r = 88.0, 88.0, 17.0, 14.0

    def solid(t):
        # side view (y, z): the slab, the roll under it, tangent to the front
        with BuildSketch() as s:
            with Locations(((t + d - t) / 2, (r + h - t) / 2)):
                Rectangle(d - 2 * t, h - t - r)
            with Locations((r, r)):
                Circle(r - t)
            corner = s.vertices().filter_by(
                lambda v: abs(v.X - (d - t)) < 0.01 and r < v.Y < 2 * r + 2
            )
            if corner:
                fillet(corner, 5.0)
            top = s.vertices().group_by(Axis.Y)[-1]
            fillet(top, 2.2 if t == 0 else 0.8)
        side = extrude(Plane.YZ * s.sketch, w - 2 * t)
        side = Pos(t, 0, 0) * side
        with BuildSketch() as f:
            with Locations((w / 2, h / 2)):
                RectangleRounded(w - 2 * t, h - 2 * t, max(7.0 - t, 1))
            with Locations((w / 2, (2 * r + 2) / 2)):
                Rectangle(w - 2 * t, 2 * r + 2 - 2 * t)
        return side & front(f.sketch, -1, 2 * r + 1)

    body = solid(0)
    cav = solid(T)
    # A flat under the roll, turned so the face leans back 12 deg on a table.
    lean = 12.0
    flat = Pos(w / 2, r, r) * Rot(lean, 0, 0) * Pos(0, 0, -r - 5 + 1.2) * Box(w + 2, 40, 10)
    body -= flat

    sx, sz = 27.6, 57.6
    key, key_slot = talk_key(w, 8.5, 35.0, 81.0, 10.0, 3.0)
    lh, lp = lights([(51.0 + i * 4.8, 39.2) for i in range(7)])
    grille = rings(sx, sz, 19.4, 2.75, 1.55)
    mic = cyl_y(79.8, 76.0, 0.6, -1, T + 1)
    jack_x = 52.0
    jack = cyl_z(jack_x, 8.0, 3.1, h - T - 1, h + 1)
    usb = Pos(64.0, d, 36.0) * Rot(90, 0, 0) * extrude(SlotOverall(9.4, 3.6), 4, both=True)
    sh, sc = screws_back([(6, 82), (82, 82), (6, 36), (82, 36)], d)
    shell = body - cav - key_slot - lh - grille - mic - jack - usb - sh
    split = 2 * r + 0.6
    for c in (
        box(-1, w + 1, -1, 0.35, split - 0.35, split + 0.35),
        box(-1, w + 1, d - 0.35, 30, split - 0.35, split + 0.35),
        box(-1, 0.35, -1, 30, split - 0.35, split + 0.35),
        box(w - 0.35, w + 1, -1, 30, split - 0.35, split + 0.35),
    ):
        shell -= c
    slab = shell & box(-5, w + 5, -5, 40, split, h + 5)
    tube = shell & box(-5, w + 5, -5, 40, -5, split)
    knob = Pos(w + 0.4, r, r) * Rot(0, 90, 0) * knurled(10.5, 6.5)
    knob_line = Pos(w + 6.9, r, r) * Rot(35, 0, 0) * Pos(0, 0, 6.2) * Box(0.12, 1.1, 5.5)

    s = Shape("roll", "Roll", "Stands on its own battery", (w, 2 * r, h), body, cav)
    s.skin = [
        ("body", "shell", slab),
        ("body2", "tube", tube),
        ("talk", "talk_key", key),
        ("dark", "knob", knob),
        ("mark", "knob_line", knob_line),
        ("glow", "lights", lp),
        ("cloth", "grille_cloth", cyl_y(sx, sz, 20, T + 0.15, T + 0.5)),
        (
            "metal",
            "jack_ring",
            cyl_z(jack_x, 8, 3.05, h - T, h - 0.3) - cyl_z(jack_x, 8, 1.8, h - 8, h + 1),
        ),
        ("screw", "screws", sc),
        ("print", "label", label("HX", 50.2, 73.9, 3.4)),
    ]
    bx0, bx1, bz0, bz1 = 48.4, 84.8, 30.5, 80.5
    pcb, room = board_part(bx0, bx1, T + 2.2, bz0, bz1)
    s.board = (bx1 - bx0, bz1 - bz0)
    s.parts = [
        ("speaker", "speaker", speaker(sx, sz, T + SPK_GAP)),
        ("cell", "cell", cyl_x(r, r, CELL_D / 2, T + 0.3, T + 0.3 + CELL_L)),
        ("room", "board_room", room),
        ("antenna", "lte", box(4.2, 44.2, 4.6, 11.6, h - T - 1.2, h - T - 0.9)),
        ("antenna", "wifi", box(65.0, 83.0, T + 4.2, T + 5.0, 80.6, 85.0)),
        ("jack", "jack", box(jack_x - 3.25, jack_x + 3.25, 5.0, 10.0, 80.55, h - T - 0.05)),
    ]
    s.skin_parts = chips(
        bx0,
        bx1,
        T + 2.2,
        bz0,
        bz1,
        [
            ("esp32", 17, 22, 18, 25.4, 3.2, "front"),
            ("lte_modem", 5.5, 3, 24, 24, 2.4, "back"),
            ("sim", 1.5, 30, 12.5, 14, 1.4, "back"),
        ],
    )
    s.pcb = pcb
    return s


# ---------------------------------------------------------------- 2. SPINE
def spine() -> Shape:
    """A walkie-talkie cut to its idea: a round grip with the knob on top."""
    h, d, r, cx = 104.0, 17.0, 14.0, 62.0
    w = cx + r

    def solid(t):
        with BuildSketch() as s:
            with Locations(((t + cx) / 2, d / 2)):
                Rectangle(cx - t, d - 2 * t)
            with Locations((cx, r)):
                Circle(r - t)
            corner = s.vertices().filter_by(lambda v: abs(v.Y - (d - t)) < 0.01 and t + 5 < v.X)
            if corner:
                fillet(corner, 5.0)
            fillet(s.vertices().group_by(Axis.X)[0], 2.2 if t == 0 else 0.8)
        up = Pos(0, 0, t) * extrude(s.sketch, h - 2 * t)
        with BuildSketch() as f:
            with Locations((w / 2, h / 2)):
                RectangleRounded(w - 2 * t, h - 2 * t, max(7.0 - t, 1))
            with Locations((w - 20, h / 2)):
                Rectangle(40 - 2 * t, h - 2 * t)
        return up & front(f.sketch, -1, 2 * r + 1)

    body, cav = solid(0), solid(T)
    sx, sz = 26.2, 73.6
    key, key_slot = talk_key(w, r, 33.0, 91.0, 12.0, 3.2)
    lh, lp = lights([(8.0 + i * 6.07, 45.0) for i in range(7)])
    grille = slots(sx, sz, 19.4, 3.1, 1.5)
    mic = cyl_y(44.4, 8.0, 0.6, -1, T + 3)
    jx, ux = 36.0, 18.0
    jack = cyl_z(jx, 8.0, 3.1, -1, T + 1)
    usb = Pos(ux, 8.0, 0) * extrude(SlotOverall(9.4, 3.6), 4, both=True)
    sh, sc = screws_back([(6, 98), (44, 98), (6, 6), (44, 6)], d)
    shell = body - cav - key_slot - lh - grille - mic - jack - usb - sh
    shell -= box(47.6, 48.3, -1, 0.35, -1, h + 1)
    shell -= box(47.6, 48.3, -1, 40, h - 0.35, h + 1)
    knob = Pos(cx, r, h + 0.4) * knurled(10.5, 11.0)
    knob_line = Pos(cx, r, h + 11.4) * Rot(0, 0, 40) * Pos(0, -6.2, 0) * Box(1.1, 5.5, 0.12)

    s = Shape("spine", "Spine", "A walkie-talkie, reduced", (w, 2 * r, h), body, cav)
    s.skin = [
        ("body", "shell", shell),
        ("talk", "talk_key", key),
        ("dark", "knob", knob),
        ("mark", "knob_line", knob_line),
        ("glow", "lights", lp),
        ("cloth", "grille_cloth", cyl_y(sx, sz, 20, T + 0.15, T + 0.5)),
        ("metal", "jack_ring", cyl_z(jx, 8, 3.05, 0.3, T) - cyl_z(jx, 8, 1.8, -1, 8)),
        ("screw", "screws", sc),
        ("print", "label", label("HX", 7.1, 6.8, 3.4)),
    ]
    bx0, bx1, bz0, bz1 = 3.4, 48.6, 3.4, 51.8
    pcb, room = board_part(bx0, bx1, T + 2.2, bz0, bz1)
    s.board = (bx1 - bx0, bz1 - bz0)
    jack_room = box(jx - 3.25, jx + 3.25, 5.0, 10.0, 2.2, 14.7)
    s.parts = [
        ("speaker", "speaker", speaker(sx, sz, T + SPK_GAP)),
        ("cell", "cell", cyl_z(cx, r, CELL_D / 2, T + 0.3, T + 0.3 + CELL_L)),
        ("room", "board_room", room),
        (
            "switch",
            "talk_switch",
            box(cx + 10.4 - TACT[2], cx + 10.4, r - 6.2, r + 6.2, 78.2, 90.6),
        ),
        ("antenna", "lte", box(3.8, 43.8, 5.0, 12.0, h - T - 1.5, h - T - 1.2)),
    ]
    s.skin_parts = [
        *chips(
            bx0,
            bx1,
            T + 2.2,
            bz0,
            bz1,
            [
                ("esp32", 0.2, 18, 25.4, 18, 3.2, "front"),
                ("lte_modem", 18, 18, 24, 24, 2.4, "back"),
                ("sim", 2, 26, 14, 12.5, 1.4, "back"),
            ],
        ),
        ("jack_body", jack_room),
    ]
    s.pcb = pcb
    return s


# ---------------------------------------------------------------- 3. BAR
def bar() -> Shape:
    """Narrow in the hand, two cells, a capped top."""
    w, d, h = 49.4, 26.4, 133.0

    def solid(t):
        b = Pos(w / 2, d / 2, 0) * extrude(
            RectangleRounded(w - 2 * t, d - 2 * t, 6.0 - min(t, 4.5)), h - 2 * t
        )
        b = Pos(0, 0, t) * b
        if t == 0:
            b = fillet(b.edges().group_by(Axis.Z)[-1] + b.edges().group_by(Axis.Z)[0], 2.0)
        return b

    body, cav = solid(0), solid(T)
    split = h - 13.5  # the antenna cap
    sx, sz = w / 2, 97.4
    key, key_slot = talk_key(w, 13.0, 34.0, 98.0, 12.0, 3.2)
    lh, lp = lights([(w / 2 + (i - 3) * 5.0, 68.0) for i in range(7)])
    grille = grid(sx, sz, 13, 13, 2.9, 1.7, r_max=None)
    mic = cyl_y(w / 2, 9.0, 0.6, -1, T + 1)
    jx = 40.0
    jack = cyl_z(jx, 18.0, 3.1, h - T - 1, h + 1)
    usb = Pos(0, 17.5, 86.0) * Rot(0, 90, 0) * extrude(SlotOverall(9.4, 3.6), 4, both=True)
    wheel_slot = box(-1, T + 1, 8.4, 12.6, 94.0, 110.0)
    sh, sc = screws_back([(6, 126), (w - 6, 126), (6, 7), (w - 6, 7)], d)
    shell = body - cav - key_slot - lh - grille - mic - jack - usb - sh - wheel_slot
    shell -= box(-1, w + 1, -1, 0.35, split - 0.35, split + 0.35)
    for xs in ((-1, 0.35), (w - 0.35, w + 1)):
        shell -= box(*xs, -1, d + 1, split - 0.35, split + 0.35)
    shell -= box(-1, w + 1, d - 0.35, d + 1, split - 0.35, split + 0.35)
    cap = shell & box(-5, w + 5, -5, d + 5, split, h + 5)
    tube = shell & box(-5, w + 5, -5, d + 5, -5, split)
    wheel = Pos(7.6, 8.7, 102.0) * Rot(-90, 0, 0) * knurled(9.6, 3.6, n=40)

    s = Shape("bar", "Bar", "Two batteries, narrow grip", (w, d, h), body, cav)
    s.mah, s.cells, s.cell_g = 2 * CELL_MAH, "2 x 21700", 144.0
    s.skin = [
        ("body", "shell", tube),
        ("body2", "cap", cap),
        ("talk", "talk_key", key),
        ("dark", "wheel", wheel & box(-20, T + 0.8, -50, 50, 0, 200)),
        ("glow", "lights", lp),
        ("cloth", "grille_cloth", box(sx - 20, sx + 20, T + 0.15, T + 0.5, sz - 20, sz + 20)),
        (
            "metal",
            "jack_ring",
            cyl_z(jx, 18, 3.05, h - T, h - 0.3) - cyl_z(jx, 18, 1.8, h - 8, h + 1),
        ),
        ("screw", "screws", sc),
        ("print", "label", label("HX", w / 2, 60.0, 3.2, align=(Align.CENTER, Align.MIN))),
    ]
    bx0, bx1, bz0, bz1 = 3.0, 46.4, 77.5, 119.0
    by0 = T + SPK_GAP + SPK_H + 0.1
    pcb, room = board_part(bx0, bx1, by0, bz0, bz1)
    s.board = (bx1 - bx0, bz1 - bz0)
    cz1 = T + 0.3 + CELL_L
    s.parts = [
        ("speaker", "speaker", speaker(sx, sz, T + SPK_GAP)),
        ("cell", "cell_1", cyl_z(w / 2 - CELL_D / 2 - 0.1, d / 2, CELL_D / 2, T + 0.3, cz1)),
        ("cell", "cell_2", cyl_z(w / 2 + CELL_D / 2 + 0.1, d / 2, CELL_D / 2, T + 0.3, cz1)),
        ("room", "board_room", room),
        ("antenna", "lte", box(4.6, 44.6, 3.4, 10.4, h - T - 0.5, h - T - 0.2)),
        ("antenna", "wifi", box(3.5, 21.5, by0 + 2.6, by0 + 3.4, 119.1, 125.0)),
        ("jack", "jack", box(jx - 3.25, jx + 3.25, 15.4, 20.6, 119.05, h - T - 0.05)),
    ]
    s.skin_parts = chips(
        bx0,
        bx1,
        by0,
        bz0,
        bz1,
        [
            ("esp32", 1.3, 15.3, 18, 25.4, 3.2, "front"),
            ("lte_modem", 20.0, 2, 24, 24, 2.4, "back"),
            ("sim", 2, 2, 12.5, 14, 1.4, "back"),
        ],
    )
    s.pcb = pcb
    return s


# ---------------------------------------------------------------- 4. POCKET
def pocket() -> Shape:
    """One even slab, a dial on the front."""
    w, d, h = 66.0, 18.0, 102.0

    def solid(t):
        b = Pos(0, 0, 0) * front(
            Pos(w / 2, h / 2) * RectangleRounded(w - 2 * t, h - 2 * t, 6.0 - min(t, 4.5)), t, d - t
        )
        if t == 0:
            b = fillet(b.edges().group_by(Axis.Y)[0] + b.edges().group_by(Axis.Y)[-1], 1.4)
        return b

    body, cav = solid(0), solid(T)
    sx, sz = 33.0, 69.0
    key, key_slot = talk_key(w, 9.0, 26.0, 78.0, 10.0, 3.0)
    lh, lp = lights([(12.0, 10.0 + i * 4.83) for i in range(7)])
    grille = sunflower(sx, sz, 21.0, 190, 1.7)
    mic = cyl_y(12.0, 92.0, 0.6, -1, T + 1)
    dx, dz, dr = 39.5, 24.5, 14.5
    dial_pocket = cyl_y(dx, dz, dr + 0.4, -1, T + 1)
    jx, ux = 14.0, 30.0
    jack = cyl_z(jx, 8.5, 3.1, -1, T + 1)
    usb = Pos(ux, 8.5, 0) * extrude(SlotOverall(9.4, 3.6), 4, both=True)
    sh, sc = screws_back([(7, 95), (w - 7, 95), (7, 7), (w - 7, 7)], d)
    shell = body - cav - key_slot - lh - grille - mic - dial_pocket - jack - usb - sh
    dial = cyl_y(dx, dz, dr, -1.4, T + 0.6)
    dial = chamfer(dial.edges().group_by(Axis.Y)[0], 0.5)
    # A fingertip dish, 1 mm deep with a soft floor edge. Not a sphere's cap:
    # that meshes open, and a slicer needs the dummy closed.
    dish = Cylinder(4.1, 4)
    dish = fillet(dish.edges().group_by(Axis.Z)[0], 1.0)
    dish = Pos(dx - 5.6, -2.4, dz + 5.6) * Rot(90, 0, 0) * dish
    dial -= dish

    s = Shape("pocket", "Pocket", "Flat, with a dial", (w, d, h), body, cav)
    s.mah, s.cells, s.cell_g, s.speaker = 2600, "flat pouch", 50.0, "40 x 5 mm, thin"
    s.skin = [
        ("body", "shell", shell),
        ("talk", "talk_key", key),
        ("body2", "dial", dial),
        ("glow", "lights", lp),
        ("cloth", "grille_cloth", cyl_y(sx, sz, 21, T + 0.15, T + 0.5)),
        ("metal", "jack_ring", cyl_z(jx, 8.5, 3.05, 0.3, T) - cyl_z(jx, 8.5, 1.8, -1, 8)),
        ("screw", "screws", sc),
        ("print", "label", label("HX", 48.6, 90.8, 3.4)),
    ]
    bx0, bx1, bz0, bz1 = 3.4, 62.6, 3.4, 38.0
    by0 = d - T - BOARD_H - 0.2
    pcb, room = board_part(bx0, bx1, by0, bz0, bz1)
    s.board = (bx1 - bx0, bz1 - bz0)
    s.parts = [
        ("speaker", "speaker", speaker(sx, sz, T + SPK_GAP, SPK_THIN_H)),
        ("cell", "pouch", box(5.0, 61.0, 8.4, 16.0, 39.0, 89.0)),
        ("room", "board_room", room),
        ("antenna", "lte", box(3.8, 43.8, 5.0, 12.0, h - T - 1.5, h - T - 1.2)),
        ("antenna", "wifi", box(50.0, 62.0, 5.0, 12.0, h - T - 1.5, h - T - 1.2)),
    ]
    s.skin_parts = [
        *chips(
            bx0,
            bx1,
            by0,
            bz0,
            bz1,
            [
                ("esp32", 2, 16, 25.4, 18, 3.2, "front"),
                ("lte_modem", 34, 8, 24, 24, 2.4, "back"),
                ("sim", 12, 17, 12.5, 14, 1.4, "back"),
            ],
        ),
        ("jack_body", box(jx - 3.25, jx + 3.25, 6.0, 11.0, 2.2, 14.7)),
    ]
    s.pcb = pcb
    return s


ALL = (roll, spine, bar, pocket)


def overlap(a, b) -> float:
    r = a & b
    return 0.0 if r is None else r.volume


def stands(s: Shape, lean: float) -> tuple[float, float]:
    """Roll on its flat, leaning back: how far the centre of mass sits inside
    the flat's front and back edges, mm (both positive: it stands)."""
    items = [(p.volume / 1000 * 1.24, p.center()) for _, n, p in s.skin if n in ("shell", "tube")]
    masses = {"cell": s.cell_g, "speaker": 20.0, "board_room": 22.0}
    items += [(masses[n], p.center()) for _, n, p in s.parts if n in masses]
    m = sum(g for g, _ in items)
    y = sum(g * c.Y for g, c in items) / m - 14.0  # from the roll's axis
    z = sum(g * c.Z for g, c in items) / m - 14.0
    a = math.radians(lean)
    off = y * math.cos(a) + z * math.sin(a)  # along the table, from the axis's foot
    half = math.sqrt(14.0**2 - (14.0 - 1.2) ** 2)
    return half + off, half - off


def check(s: Shape) -> list[str]:
    """Parts that leave the cavity or share room."""
    bad = []
    for _, n, p in s.parts:
        out = p.volume - overlap(p, s.cavity)
        if out > 0.5:
            bad.append(f"{n} leaves the cavity by {out:.1f} mm3")
    for i, (_, n, p) in enumerate(s.parts):
        for _, m, q in s.parts[i + 1 :]:
            v = overlap(p, q)
            if v > 0.5:
                bad.append(f"{n} and {m} share {v:.1f} mm3")
    return bad


def numbers(s: Shape) -> dict:
    shell = next(p for k, n, p in s.skin if n == "shell").volume
    shell += sum(
        p.volume for k, n, p in s.skin if n in ("cap", "tube", "talk_key", "knob", "dial")
    )
    used = sum(p.volume for k, _, p in s.parts if k != "room")
    used += s.board[0] * s.board[1] * BOARD_T + 4200  # the board and its parts
    grams = shell / 1000 * 1.24 + s.cell_g + 20 + 22  # PLA, cell, speaker, board
    lte = next(p for _, n, p in s.parts if n == "lte")
    near = min(
        (lte.distance_to(p), n)
        for k, n, p in s.parts
        if k in ("cell", "speaker", "jack", "switch", "room")
    )
    return {
        "id": s.id,
        "name": s.name,
        "size": [round(v, 1) for v in s.size],
        "cc": round(s.body.volume / 1000),
        "vs_today": round(s.body.volume / 1000 / TODAY_CC * 100),
        "grams": round(grams / 5) * 5,
        "mah": s.mah,
        "cells": s.cells,
        "days": round(s.mah / 1000 * USABLE / DAY_AH, 1),
        "speaker": s.speaker,
        "board": [round(v, 1) for v in s.board],
        "board_mm2": round(s.board[0] * s.board[1]),
        "air_cc": round((s.cavity.volume - used) / 1000),
        "lte_to_metal": [round(near[0], 1), near[1]],
    }


def blank(s: Shape):
    """A solid dummy to print and hold: the body with its key and knob on."""
    b = s.body
    for _, n, p in s.skin:
        if n in ("talk_key", "knob", "dial", "wheel"):
            b = b + p
            if n == "knob":  # close the 0.4 mm the real knob turns in
                c, e = p.center(), p.bounding_box().size
                b = b + Pos(c.X, c.Y, c.Z) * Box(
                    *(e.X * 0.5, e.Y * 0.5, e.Z + 2)
                    if s.id == "spine"
                    else (e.X + 2, e.Y * 0.5, e.Z * 0.5)
                )
    return b


COLORS = {
    "body": (0.8, 0.8, 0.78),
    "talk": (0.95, 0.3, 0.05),
}


def export(out: Path, only: list[str] | None = None) -> None:
    out.mkdir(parents=True, exist_ok=True)
    table = []
    for make in ALL:
        if only and make.__name__ not in only:
            continue
        s = make()
        bad = check(s)
        kids = []
        rows = [*s.skin, *[(f"x_{k}", n, p) for k, n, p in s.parts if k != "room"]]
        rows += [("x_chip", n, p) for n, p in s.skin_parts] + [("x_pcb", "pcb", s.pcb)]
        for kind, name, p in rows:
            c = Compound(children=[p]) if not hasattr(p, "label") else p
            c.label = f"{kind}__{name}"
            c.color = Color(*COLORS.get(kind, (0.4, 0.4, 0.4)))
            kids.append(c)
        export_gltf(
            Compound(label=s.id, children=kids),
            str(out / f"{s.id}.glb"),
            binary=True,
            linear_deflection=0.04,
            angular_deflection=0.15,
        )
        export_stl(blank(s), str(out / f"{s.id}_blank.stl"))
        n = numbers(s)
        n["bad"] = bad
        table.append(n)
        print(json.dumps(n))
    if not only:
        (out / "shapes.json").write_text(json.dumps(table, indent=1))


if __name__ == "__main__":
    export(Path(sys.argv[1]) if len(sys.argv) > 1 else Path("out/shapes"), sys.argv[2:])
