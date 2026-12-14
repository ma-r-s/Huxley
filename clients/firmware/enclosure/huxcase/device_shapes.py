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
LEAN = 12.0  # how far Roll leans back on a table, deg

# The parts every body holds. Sources in clients/firmware/docs/device-shape.md.
SPK_D, SPK_H = 40.0, 12.0  # Same Sky CMS-4012-34L200-X7, 4 ohm 3 W, on wires
SPK_THIN_H = 5.0  # the 40 x 5 mm 4 ohm 3 W kind
SPK_GAP = 1.2  # cone travel and gasket, front of the speaker
CELL_D, CELL_L = 22.5, 78.0  # a 21700 (21.5 x 71) with its wrap and a contact each end
CELL_MAH = 5000
BOARD_T = 1.6
BOARD_FRONT, BOARD_BACK = 3.4, 3.2  # part heights on each face
# Outline a board needs, less its antenna notch and screw holes, mm2: v2's
# blocks as laid out (3,530), a jack section (170) and two talk switches
# (60), on two faces filled to 85 %.
BOARD_NEED = (3530 + 170 + 60) / 1.7
JACK = (6.5, 12.5, 5.0)  # 3.5 mm four-contact jack: across, deep, tall; plus a nose
JACK_NOSE = 3.0  # radius: it fills the wall's hole, so a plug seats flush
USB = (9.0, 7.4, 3.2)  # USB-C receptacle: across, deep, tall
SWITCH = (4.5, 6.5, 5.0)  # side-press tact on the board's edge: deep, along, tall
KEY_LIP, KEY_TRAVEL = 1.2, 1.2  # the key's inner lip, and how far it moves
POT = (12.0, 12.0, 13.0)  # volume pot with a click-off switch; part to pin
DOCK = (19.0, 8.0, 5.5)  # magnetic 4-pin receptacle, as floorplan v2's
BOSS_R, SCREW_R = 3.0, 1.25  # M2.5 in a printed post, front to back
LTE = (40.0, 7.0, 0.3)  # 2J 2JF0224P flex, the slimmest that works at 700 MHz
MIC = (3.6, 4.3, 1.0)  # bottom-port mic on the board's back, as floorplan v2's
MIC_TUBE_R = 1.6  # the tube that brings it sound from the front, 3.2 across
SIM = (13.6, 14.2, 1.4)  # nano-SIM holder and its parts, v2's block
PAD = 1.3  # a soft pad on the key ahead of each switch: it meets the switch at rest
ESP = (18.0, 19.5, 3.2)  # the WROOM-1 without its antenna end
WIFI = (18.0, 6.0, 0.8)  # the antenna end, hanging over a notch in the board
CLEAR = 4.5  # antenna to the nearest metal, at least

DAY_AH = 3.5  # docs/board.md: 19 h idle, 1 h talking, 4 h listening, on LTE
USABLE = 0.9  # down to the modem's ~3.5 V floor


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
    board_mm2: float = 0.0  # outline less the antenna notch and the screw holes
    jack: tuple[float, float, float, int] = (0.0, 0.0, 0.0, 1)  # mouth, and which way in z
    pcb: object = None
    dock: bool = True
    bolts: list[tuple[float, float]] = field(default_factory=list)
    back: float = 0.0  # y of the flat back the screws go into
    face: float = 0.0  # y of the board's front face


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


def ebox(edge, w, h, a0, a1, b0, b1, y0, y1):
    """A box given along an edge (a) and inward from it (b)."""
    if edge == "bottom":
        return box(a0, a1, y0, y1, b0, b1)
    if edge == "top":
        return box(a0, a1, y0, y1, h - b1, h - b0)
    if edge == "left":
        return box(b0, b1, y0, y1, a0, a1)
    return box(w - b1, w - b0, y0, y1, a0, a1)


def ecyl(edge, w, h, a, y, r, b0, b1):
    if edge == "bottom":
        return cyl_z(a, y, r, b0, b1)
    if edge == "top":
        return cyl_z(a, y, r, h - b1, h - b0)
    if edge == "left":
        return cyl_x(y, a, r, b0, b1)
    return cyl_x(y, a, r, w - b1, w - b0)


def jack_at(edge, w, h, a, face):
    """The headset jack on the board's front face (at y = face), its nose
    filling the wall's hole: (hole, body, nose)."""
    y = face - JACK[2] / 2
    body = ebox(
        edge,
        w,
        h,
        a - JACK[0] / 2,
        a + JACK[0] / 2,
        T + 0.15,
        T + 0.15 + JACK[1],
        face - JACK[2],
        face,
    )
    nose = ecyl(edge, w, h, a, y, JACK_NOSE, 0.3, T + 0.15)
    nose -= ecyl(edge, w, h, a, y, 1.8, -1, 3)
    return ecyl(edge, w, h, a, y, JACK_NOSE + 0.15, -1, T + 1), body, nose


def usb_at(edge, w, h, a, face):
    """USB-C on the board's front face: (hole with a seat for the plug's
    body, receptacle)."""
    y = face - USB[2] / 2

    def slot(wide, tall, b0, b1):
        c = wide / 2 - tall / 2
        s = ebox(edge, w, h, a - c, a + c, b0, b1, y - tall / 2, y + tall / 2)
        return s + sum((ecyl(edge, w, h, a + i * c, y, tall / 2, b0, b1) for i in (-1, 1)), s)

    hole = slot(9.6, 3.8, -1, T + 1) + slot(12.8, 7.0, -1, 0.5)
    return hole, slot(USB[0], USB[2], 0.7, 0.7 + USB[1])


def side_key(edge, w, y, z0, z1, wide, face, switches):
    """What a side key needs inside: its lip over its whole travel, and a
    switch on the board's edge behind each end."""
    lip = ebox(
        edge,
        w,
        0,
        z0 - 1.5,
        z1 + 1.5,
        T + 0.05,
        T + KEY_LIP + KEY_TRAVEL,
        y - wide / 2 - 0.8,
        y + wide / 2 + 0.8,
    )
    b = T + KEY_LIP + KEY_TRAVEL + 0.2
    return [
        ("key", f"{edge}_key_travel", lip),
        *[
            (
                "pad",
                f"{edge}_pad_{i}",
                ebox(edge, w, 0, z - 2, z + 2, b - 0.1 - PAD, b - 0.1, y - 2, y + 2),
            )
            for i, z in enumerate(switches)
        ],
        *[
            (
                "switch",
                f"{edge}_switch_{i}",
                ebox(
                    edge,
                    w,
                    0,
                    z - SWITCH[1] / 2,
                    z + SWITCH[1] / 2,
                    b,
                    b + SWITCH[0],
                    face - SWITCH[2],
                    face,
                ),
            )
            for i, z in enumerate(switches)
        ],
    ]


BOARD_EDGE = T + KEY_LIP + KEY_TRAVEL + 0.2  # the board stops here, behind a side key


ON_BOARD = ("jack", "usb", "switch", "chip", "mic", "tube")


def make_board(s, rects, inside, face, notch, holes):
    """The board from x-z rectangles, less the antenna's notch and the screw
    posts, and the parts' room on each face, less what is drawn by itself.
    Only the first rectangle counts as area: the others are thin strips."""
    cut = box(notch[0], notch[1], -1, 60, notch[2], notch[3])
    for x, z in holes:
        cut += cyl_y(x, z, BOSS_R + 0.25, -1, 60)
    pcb = room = None
    for i, (x0, x1, z0, z1) in enumerate(rects):
        a = (box(x0, x1, face, face + BOARD_T, z0, z1) & inside) - cut
        r = box(x0, x1, face - BOARD_FRONT, face + BOARD_T + BOARD_BACK, z0, z1)
        if i == 0:
            s.board_mm2 = a.volume / BOARD_T
        pcb = a if pcb is None else pcb + a
        room = r if room is None else room + r
    room = (room & inside) - cut - pcb
    for k, _, p in s.parts:
        if k in ON_BOARD:
            room -= p
    s.pcb, s.face = pcb, face
    s.parts.append(("board", "pcb", pcb))
    s.parts.append(("room", "board_room", room))


def posts(pts, d):
    """Screw posts, front to back, and the steel in them."""
    out = []
    for i, (x, z) in enumerate(pts):
        out.append(("post", f"post_{i}", cyl_y(x, z, BOSS_R, T, d - T)))
        out.append(("steel", f"screw_{i}", cyl_y(x, z, SCREW_R, T, d - T)))
    return out


def mic_at(x, z, face):
    """(hole in the front, parts): a tube from the hole to the board, and the
    mic over its own hole on the board's back."""
    back = face + BOARD_T
    return cyl_y(x, z, 0.6, -1, T + 1), [
        ("tube", "mic_tube", cyl_y(x, z, MIC_TUBE_R, T, face)),
        (
            "mic",
            "mic",
            box(
                x - MIC[0] / 2, x + MIC[0] / 2, back, back + MIC[2], z - MIC[1] / 2, z + MIC[1] / 2
            ),
        ),
    ]


def sim_at(x0, z0, face):
    y = face + BOARD_T
    return box(x0, x0 + SIM[0], y, y + SIM[2], z0, z0 + SIM[1])


def module(x0, face, z0, up):
    """The ESP32-S3 module on the front face, antenna end up or down:
    (body, antenna, notch in the board)."""
    x1 = x0 + ESP[0]
    if up:
        body = (z0, z0 + ESP[1])
        ant = (body[1], body[1] + WIFI[1])
    else:
        ant = (z0, z0 + WIFI[1])
        body = (ant[1], ant[1] + ESP[1])
    return (
        box(x0, x1, face - ESP[2], face, *body),
        box(x0, x1, face - WIFI[2], face, *ant),
        (x0 - 1, x1 + 1, ant[0] - (0 if up else 2), ant[1] + (2 if up else 0)),
    )


def seam(solid, y):
    """The line where the back comes off."""
    ring = box(-5, 200, y - 0.16, y + 0.16, -5, 200)
    return (solid(0) & ring) - (solid(0.4) & ring)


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


# ---------------------------------------------------------------- 1. ROLL
def roll() -> Shape:
    """A thin square face standing on its battery."""
    w, h, d, r = 96.0, 88.0, 17.0, 14.0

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
            fillet(top, max(2.2 - t, 0.8))
        side = extrude(Plane.YZ * s.sketch, w - 2 * t)
        side = Pos(t, 0, 0) * side
        with BuildSketch() as f:
            with Locations((w / 2, h / 2)):
                RectangleRounded(w - 2 * t, h - 2 * t, max(7.0 - t, 1))
            with Locations((w / 2, (2 * r + 2) / 2)):
                Rectangle(w - 2 * t, 2 * r + 2 - 2 * t)
        return side & front(f.sketch, -1, 2 * r + 1)

    body, cav = solid(0), solid(T)
    # A flat under the roll, turned so the face leans back 12 deg on a table.
    body -= Pos(w / 2, r, r) * Rot(LEAN, 0, 0) * Pos(0, 0, -r - 5 + 1.2) * Box(w + 2, 40, 10)

    face = 10.1  # the board's front face: its back parts clear the back wall
    sx, sz = 24.5, 58.0
    ky, kz = 7.5, (43.0, 80.0)
    key, key_slot = talk_key(w, ky, *kz, 9.0, 3.0)
    lh, lp = lights([(52.0 + i * 4.8, 36.4) for i in range(7)])
    grille = rings(sx, sz, 19.4, 2.75, 1.55)
    mic, mic_parts = mic_at(52.0, 52.0, face)
    jx = 52.25
    jack_hole, jack, nose = jack_at("top", w, h, jx, face)
    usb_hole, usb = usb_at("right", w, h, 35.4, face)
    bolts = [(6.5, 76.0), (84.5, 76.0), (6.5, 40.0), (84.5, 40.0)]
    sh, sc = screws_back(bolts, d)
    shell = body - cav - key_slot - lh - grille - mic - jack_hole - usb_hole - sh - seam(solid, r)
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
    s.jack = (jx, face - JACK[2] / 2, h, 1)
    s.skin = [
        ("body", "shell", slab),
        ("body2", "tube", tube),
        ("talk", "talk_key", key),
        ("dark", "knob", knob),
        ("mark", "knob_line", knob_line),
        ("glow", "lights", lp),
        ("cloth", "grille_cloth", cyl_y(sx, sz, 20, T + 0.15, T + 0.5)),
        ("metal", "jack_nose", nose),
        ("screw", "screws", sc),
        ("print", "label", label("HX", 50.8, 74.4, 3.4)),
    ]
    esp, wifi, notch = module(60.5, face, 60.5, up=True)
    keys = side_key("right", w, ky, *kz, 9.0, face, (50.5, 68.0))
    modem = box(63.4, 87.4, face + BOARD_T, face + BOARD_T + 2.4, 45.0, 69.0)
    sim = sim_at(49.0, 30.2, face)
    s.parts = [
        ("speaker", "speaker", speaker(sx, sz, T + SPK_GAP)),
        ("cell", "cell", cyl_x(r, r, CELL_D / 2, T + 0.3, T + 0.3 + CELL_L)),
        ("pot", "pot", box(w - T - 0.2 - POT[2], w - T - 0.2, r - 6, r + 6, r - 6, r + 6)),
        ("dock", "dock", box(12.5, 31.5, d - T - DOCK[2], d - T, 28.8, 36.8)),
        ("antenna", "lte", box(3.5, 43.5, 4.6, 11.6, h - T - 1.5, h - T - 1.2)),
        ("antenna", "wifi", wifi),
        ("jack", "jack", jack),
        ("usb", "usb", usb),
        ("chip", "esp32", esp),
        ("chip", "lte_modem", modem),
        ("chip", "sim", sim),
        *mic_parts,
        *keys,
        *posts(bolts, d),
    ]
    s.bolts, s.back = bolts, d
    make_board(
        s,
        [(48.1, w - BOARD_EDGE, 29.8, h - T - 0.2), (91.0, w - T - 0.2, 29.8, 40.6)],
        solid(T + 0.15),
        face,
        notch,
        bolts,
    )
    return s


# ---------------------------------------------------------------- 2. SPINE
def spine() -> Shape:
    """A walkie-talkie cut to its idea: the battery is a round grip for the
    fingers, the talk key is on the flat edge opposite, under the thumb."""
    w, h, d, r = 76.0, 107.0, 17.0, 14.0
    cx = r

    def solid(t):
        with BuildSketch() as s:
            with Locations(((cx + w - t) / 2, d / 2)):
                Rectangle(w - t - cx, d - 2 * t)
            with Locations((cx, r)):
                Circle(r - t)
            corner = s.vertices().filter_by(
                lambda v: abs(v.Y - (d - t)) < 0.01 and w - t - 5 > v.X
            )
            if corner:
                fillet(corner, 5.0)
            fillet(s.vertices().group_by(Axis.X)[-1], max(2.2 - t, 0.8))
        up = Pos(0, 0, t) * extrude(s.sketch, h - 2 * t)
        with BuildSketch() as f:
            with Locations((w / 2, h / 2)):
                RectangleRounded(w - 2 * t, h - 2 * t, max(7.0 - t, 1))
            with Locations((20, h / 2)):
                Rectangle(40 - 2 * t, h - 2 * t)
        return up & front(f.sketch, -1, 2 * r + 1)

    body, cav = solid(0), solid(T)
    face = 10.1
    sx, sz = 46.0, 76.5
    ky, kz = 7.5, (36.0, 88.0)
    key, key_slot = talk_key(w, ky, *kz, 9.0, 3.2)
    lh, lp = lights([(46.0 + (i - 3) * 5.6, 47.5) for i in range(7)])
    grille = slots(sx, sz, 18.2, 3.1, 1.5)
    mic, mic_parts = mic_at(62.8, 14.0, face)
    jx = 31.0
    jack_hole, jack, nose = jack_at("bottom", w, h, jx, face)
    usb_hole, usb = usb_at("bottom", w, h, 66.0, face)
    bolts = [(35.3, 97.2), (69.5, 97.2), (35.3, 18.0), (69.5, 18.0)]
    sh, sc = screws_back(bolts, d)
    shell = body - cav - key_slot - lh - grille - mic - jack_hole - usb_hole - sh - seam(solid, r)
    shell -= box(24.6, 25.3, -1, 0.35, -1, h + 1)
    shell -= box(24.6, 25.3, -1, 40, h - 0.35, h + 1)
    knob = Pos(cx, r, h + 0.4) * knurled(10.5, 11.0)
    knob_line = Pos(cx, r, h + 11.4) * Rot(0, 0, 40) * Pos(0, -6.2, 0) * Box(1.1, 5.5, 0.12)

    s = Shape("spine", "Spine", "A walkie-talkie, reduced", (w, 2 * r, h), body, cav)
    s.jack = (jx, face - JACK[2] / 2, 0.0, -1)
    s.skin = [
        ("body", "shell", shell),
        ("talk", "talk_key", key),
        ("dark", "knob", knob),
        ("mark", "knob_line", knob_line),
        ("glow", "lights", lp),
        ("cloth", "grille_cloth", cyl_y(sx, sz, 20, T + 0.15, T + 0.5)),
        ("metal", "jack_nose", nose),
        ("screw", "screws", sc),
        ("print", "label", label("HX", 29.2, 6.4, 3.4)),
    ]
    esp, wifi, notch = module(38.9, face, T + 0.2, up=False)
    keys = side_key("right", w, ky, *kz, 9.0, face, (43.0, 81.0))
    modem = box(28.5, 52.5, face + BOARD_T, face + BOARD_T + 2.4, 26.0, 50.0)
    sim = sim_at(54.0, 26.0, face)
    cell0 = T + DOCK[2] + 0.5
    s.parts = [
        ("speaker", "speaker", speaker(sx, sz, T + SPK_GAP)),
        ("dock", "dock", box(cx - 9.5, cx + 9.5, r - 4, r + 4, T, T + DOCK[2])),
        ("cell", "cell", cyl_z(cx, r, CELL_D / 2, cell0, cell0 + CELL_L)),
        ("pot", "pot", box(cx - 6, cx + 6, r - 6, r + 6, h - T - 0.2 - POT[2], h - T - 0.2)),
        ("antenna", "lte", box(30.0, 70.0, 5.0, 12.0, h - T - 1.5, h - T - 1.2)),
        ("antenna", "wifi", wifi),
        ("jack", "jack", jack),
        ("usb", "usb", usb),
        ("chip", "esp32", esp),
        ("chip", "lte_modem", modem),
        ("chip", "sim", sim),
        *mic_parts,
        *keys,
        *posts(bolts, d),
    ]
    s.bolts, s.back = bolts, d
    edge = w - BOARD_EDGE
    # The square below the speaker, and a strip beside it up to the top switch.
    rects = [(26.0, edge, T + 0.2, 55.4), (66.8, edge, 55.0, 85.0)]
    make_board(s, rects, solid(T + 0.15), face, notch, bolts)
    return s


# ---------------------------------------------------------------- 3. BAR
def bar() -> Shape:
    """Narrow in the hand, two cells under the palm, a capped top."""
    w, d, h = 50.4, 26.4, 148.0

    def solid(t):
        b = Pos(w / 2, d / 2, t) * extrude(
            RectangleRounded(w - 2 * t, d - 2 * t, 6.0 - min(t, 4.5)), h - 2 * t
        )
        if t < 1:
            b = fillet(b.edges().group_by(Axis.Z)[-1] + b.edges().group_by(Axis.Z)[0], 2.0)
        return b

    body, cav = solid(0), solid(T)
    split = 123.0  # the antenna cap
    face = 19.3
    sx, sz = w / 2, 102.0
    ky, kz = 14.4, (84.0, 118.0)
    key, key_slot = talk_key(w, ky, *kz, 10.0, 3.2)
    lh, lp = lights([(w / 2 + (i - 3) * 5.0, 72.0) for i in range(7)])
    grille = grid(sx, sz, 13, 13, 2.9, 1.7, r_max=None)
    mic, mic_parts = mic_at(30.95, 131.3, face)
    kx, kzc = 15.8, 131.3  # the knob, on the cap's front
    shaft = cyl_y(kx, kzc, 3.4, -1, T + 1)
    knob = Pos(kx, -0.4, kzc) * Rot(90, 0, 0) * knurled(6.2, 6.0, n=32, deep=0.3)
    knob_line = Pos(kx, -6.4, kzc) * Rot(0, 40, 0) * Pos(0, 0, 3.6) * Box(1.0, 0.12, 3.6)
    jx = 36.75
    jack_hole, jack, nose = jack_at("top", w, h, jx, face)
    usb_hole, usb = usb_at("left", w, h, 88.5, face)
    bolts = [(6.4, 131.3), (w - 6.4, 131.3)]
    sh, sc = screws_back(bolts, d)
    shell = body - cav - key_slot - shaft - lh - grille - mic - jack_hole - usb_hole - sh
    shell -= seam(solid, d - 2.6)
    shell -= box(-1, w + 1, -1, 0.35, split - 0.35, split + 0.35)
    for xs in ((-1, 0.35), (w - 0.35, w + 1)):
        shell -= box(*xs, -1, d + 1, split - 0.35, split + 0.35)
    shell -= box(-1, w + 1, d - 0.35, d + 1, split - 0.35, split + 0.35)
    cap = shell & box(-5, w + 5, -5, d + 5, split, h + 5)
    tube = shell & box(-5, w + 5, -5, d + 5, -5, split)

    s = Shape("bar", "Bar", "Two batteries, narrow grip", (w, d, h), body, cav)
    s.mah, s.cells, s.cell_g, s.dock = 2 * CELL_MAH, "2 x 21700", 144.0, False
    s.jack = (jx, face - JACK[2] / 2, h, 1)
    s.skin = [
        ("body", "shell", tube),
        ("body2", "cap", cap),
        ("talk", "talk_key", key),
        ("dark", "knob", knob),
        ("mark", "knob_line", knob_line),
        ("glow", "lights", lp),
        ("cloth", "grille_cloth", box(sx - 19, sx + 19, T + 0.15, T + 0.5, sz - 19, sz + 19)),
        ("metal", "jack_nose", nose),
        ("screw", "screws", sc),
        ("print", "label", label("HX", w / 2, 63.0, 3.2, align=(Align.CENTER, Align.MIN))),
    ]
    esp, wifi, notch = module(10.4, face, h - T - 0.2 - ESP[1] - WIFI[1], up=True)
    keys = side_key("right", w, ky, *kz, 10.0, face, (90.5, 113.0))
    modem = box(17.0, 41.0, face + BOARD_T, face + BOARD_T + 2.4, 98.0, 122.0)
    sim = sim_at(14.0, 82.2, face)
    z0, z1 = T + 0.3, T + 0.3 + CELL_L
    s.parts = [
        ("speaker", "speaker", speaker(sx, sz, T + SPK_GAP)),
        ("cell", "cell_1", cyl_z(w / 2 - CELL_D / 2 - 0.1, d / 2, CELL_D / 2, z0, z1)),
        ("cell", "cell_2", cyl_z(w / 2 + CELL_D / 2 + 0.1, d / 2, CELL_D / 2, z0, z1)),
        ("pot", "pot", box(kx - 6, kx + 6, T + 0.1, T + 0.1 + POT[2], kzc - 6, kzc + 6)),
        ("antenna", "lte", box(5.2, 45.2, 2.4, 9.4, h - T - 1.5, h - T - 1.2)),
        ("antenna", "wifi", wifi),
        ("jack", "jack", jack),
        ("usb", "usb", usb),
        ("chip", "esp32", esp),
        ("chip", "lte_modem", modem),
        ("chip", "sim", sim),
        *mic_parts,
        *keys,
        *posts(bolts, d),
    ]
    s.bolts, s.back = bolts, d
    rects = [(T + 0.2, w - BOARD_EDGE, z1 + 0.7, h - T - 0.2)]
    make_board(s, rects, solid(T + 0.15), face, notch, bolts)
    return s


# ---------------------------------------------------------------- 4. POCKET
def pocket() -> Shape:
    """One even slab: a dial over the speaker, two circles the same size."""
    w, d, h = 66.0, 18.0, 102.0

    def solid(t):
        b = front(
            Pos(w / 2, h / 2) * RectangleRounded(w - 2 * t, h - 2 * t, 6.0 - min(t, 4.5)), t, d - t
        )
        if t < 1:
            b = fillet(b.edges().group_by(Axis.Y)[0] + b.edges().group_by(Axis.Y)[-1], 1.4)
        return b

    body, cav = solid(0), solid(T)
    face = 11.3
    sx, sz = w / 2, 31.0
    ky, kz = 9.0, (60.0, 92.0)
    key, key_slot = talk_key(w, ky, *kz, 10.0, 3.0)
    lh, lp = lights([(w / 2 + (i - 3) * 5.6, 56.9) for i in range(7)])
    grille = sunflower(sx, sz, 18.5, 150, 1.7)
    mic, mic_parts = mic_at(58.3, 94.0, face)
    dx, dz, dr = w / 2, 79.5, 17.0
    jx = 46.75
    jack_hole, jack, nose = jack_at("top", w, h, jx, face)
    usb_hole, usb = usb_at("top", w, h, 9.6, face)
    bolts = [(12.5, 86.0), (53.5, 86.0)]
    sh, sc = screws_back(bolts, d)
    shell = body - cav - key_slot - lh - grille - mic - cyl_y(dx, dz, dr + 0.4, -1, T + 1)
    shell = shell - jack_hole - usb_hole - sh - seam(solid, d - 2.4)
    dial = cyl_y(dx, dz, dr, -1.6, T + 0.1)
    dial = chamfer(dial.edges().group_by(Axis.Y)[0], 0.5)
    # A fingertip dish, 1 mm deep with a soft floor edge. Not a sphere's cap:
    # that meshes open, and a slicer needs the dummy closed.
    dish = Cylinder(4.1, 4)
    dish = fillet(dish.edges().group_by(Axis.Z)[0], 1.0)
    dial -= Pos(dx - 7.4, -2.6, dz + 7.4) * Rot(90, 0, 0) * dish

    s = Shape("pocket", "Pocket", "Flat, with a dial", (w, d, h), body, cav)
    s.mah, s.cells, s.cell_g, s.speaker = 2600, "flat pouch", 50.0, "40 x 5 mm, thin"
    s.jack, s.dock = (jx, face - JACK[2] / 2, h, 1), False
    s.skin = [
        ("body", "shell", shell),
        ("talk", "talk_key", key),
        ("body2", "dial", dial),
        ("glow", "lights", lp),
        ("cloth", "grille_cloth", cyl_y(sx, sz, 19, T + 0.15, T + 0.5)),
        ("metal", "jack_nose", nose),
        ("screw", "screws", sc),
        ("print", "label", label("HX", 5.6, 5.6, 3.4)),
    ]
    esp, wifi, notch = module(19.2, face, h - T - 0.2 - ESP[1] - WIFI[1], up=True)
    keys = side_key("right", w, ky, *kz, 10.0, face, (66.0, 79.0))
    modem = box(17.0, 41.0, face + BOARD_T, face + BOARD_T + 2.4, 59.5, 83.5)
    sim = sim_at(42.0, 59.0, face)
    # The dial turns on its rim, behind the wall; a magnet in its hub is read
    # by a chip on the board, and its off click closes a leaf switch.
    hub = cyl_y(dx, dz, dr + 0.4 + 1.0, T + 0.15, T + 1.3) + cyl_y(dx, dz, 4, T + 1.3, 7.4)
    s.parts = [
        ("speaker", "speaker", speaker(sx, sz, T + SPK_GAP, SPK_THIN_H)),
        ("cell", "pouch", box(5.0, 61.0, 8.4, 16.0, 7.2, 57.2)),
        ("pot", "dial_hub", hub),
        ("switch", "dial_off_switch", box(39.5, 46.0, face - 4.0, face, 77.0, 81.5)),
        ("antenna", "lte", box(13.0, 53.0, 5.0, 12.0, T + 0.5, T + 0.8)),
        ("antenna", "wifi", wifi),
        ("jack", "jack", jack),
        ("usb", "usb", usb),
        ("chip", "esp32", esp),
        ("chip", "lte_modem", modem),
        ("chip", "sim", sim),
        *mic_parts,
        *keys,
        *posts(bolts, d),
    ]
    s.bolts, s.back = bolts, d
    rects = [(2.4, w - BOARD_EDGE, 58.2, h - T - 0.2)]
    make_board(s, rects, solid(T + 0.15), face, notch, bolts)
    return s


ALL = (roll, spine, bar, pocket)


def overlap(a, b) -> float:
    r = a & b
    return 0.0 if r is None else r.volume


def stands(s: Shape, lean: float = LEAN) -> tuple[float, float]:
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


THROUGH = ("usb",)  # reaches into the wall, through its own hole
METAL = (
    *("cell", "speaker", "jack", "usb", "switch", "steel", "pot", "dock", "chip", "board"),
    "mic",
)


def antennas(s: Shape) -> dict[str, tuple[float, str]]:
    """Each antenna's distance to the nearest metal: board, cans and screws
    too. The Wi-Fi antenna is the module's own, so its module and the edge of
    its notch don't count."""
    out = {}
    for _, name, a in [p for p in s.parts if p[0] == "antenna"]:
        own = ("esp32", "pcb") if name == "wifi" else ()
        metal = [(n, p) for k, n, p in s.parts if k in METAL and n not in own]
        metal += [(n, p) for k, n, p in s.skin if k == "metal"]
        metal += [(n, p) for k, n, p in s.skin if k == "screw"]
        out[name] = min((round(a.distance_to(p), 1), n) for n, p in metal)
    return out


def check(s: Shape) -> list[str]:
    """Everything that makes the drawing a lie: parts outside the cavity, in a
    wall or in each other, a short board, an antenna by metal."""
    bad = []
    shells = [(n, p) for k, n, p in s.skin if n in ("shell", "tube", "cap")]
    for k, n, p in s.parts:
        out = p.volume - overlap(p, s.cavity)
        if k == "post":
            continue  # case plastic: it may run into a rounded wall
        if k not in THROUGH and out > 0.5:
            bad.append(f"{n} leaves the cavity by {out:.1f} mm3")
        if k in THROUGH and out > p.volume / 4:
            bad.append(f"{n} sticks out of the case")
        for m, q in shells:
            v = overlap(p, q)
            if v > 0.5:
                bad.append(f"{n} is in the {m} by {v:.1f} mm3")
    for k, n, p in s.parts:  # what is soldered on sits on the board, not beside it
        if k in ON_BOARD and k != "tube":
            b = p.bounding_box()
            onto = 0.4 if s.face > b.center().Y else -0.4
            foot = 0.4 * b.size.X * b.size.Z
            if overlap(Pos(0, onto, 0) * p, s.pcb) < 0.6 * foot:
                bad.append(f"{n} is off the board")
    holes = next(p for _, n, p in s.skin if n == "grille_cloth").center()
    cone = next(p for _, n, p in s.parts if n == "speaker").center()
    if math.hypot(holes.X - cone.X, holes.Z - cone.Z) > 1:
        bad.append("speaker is not behind its holes")
    for k, n, p in s.skin:
        if k in ("talk", "dark", "body2", "metal") and n not in ("tube", "cap"):
            for m, q in shells:
                v = overlap(p, q)
                if v > 0.5:
                    bad.append(f"{n} is in the {m} by {v:.1f} mm3")
    nested = ({"post", "steel"}, {"key", "pad"})  # a screw in its post, pads on the key
    for i, (k, n, p) in enumerate(s.parts):
        for j, m, q in s.parts[i + 1 :]:
            if {k, j} in nested:
                continue
            v = overlap(p, q)
            if v > 0.5:
                bad.append(f"{n} and {m} share {v:.1f} mm3")
    for i, (x, z) in enumerate(s.bolts):
        if overlap(cyl_y(x, z, 2.7, s.back, 100), s.body) > 0.5:
            bad.append(f"screw {i}'s head is under the case")
    if s.board_mm2 < BOARD_NEED:
        bad.append(f"board {s.board_mm2:.0f} mm2, needs {BOARD_NEED:.0f}")
    for n, (gap, m) in antennas(s).items():
        if gap < CLEAR:
            bad.append(f"{n} antenna {gap} mm from {m}")
    return bad


def numbers(s: Shape) -> dict:
    plastic = [
        p.volume for _, n, p in s.skin if n in ("shell", "cap", "tube", "talk_key", "knob", "dial")
    ]
    plastic += [p.volume for k, _, p in s.parts if k == "post"]
    used = sum(p.volume for k, _, p in s.parts if k in ("speaker", "cell", "pot", "dock", "post"))
    used += s.board_mm2 * BOARD_T + 4200  # the board and its parts
    grams = sum(plastic) / 1000 * 1.24 + s.cell_g + 20 + 22  # PLA, cell, speaker, board
    whole = blank(s).bounding_box().size
    return {
        "id": s.id,
        "name": s.name,
        "size": [round(v, 1) for v in s.size],
        "with_key_and_knob": [round(v, 1) for v in (whole.X, whole.Y, whole.Z)],
        "cc": round(s.body.volume / 1000),
        "grams": round(grams / 5) * 5,
        "mah": s.mah,
        "cells": s.cells,
        "days": round(s.mah / 1000 * USABLE / DAY_AH, 1),
        "speaker": s.speaker,
        "board_mm2": round(s.board_mm2),
        "board_spare_pct": round((s.board_mm2 / BOARD_NEED - 1) * 100),
        "air_cc": round((s.cavity.volume - used) / 1000),
        "antennas": antennas(s),
        "dock": s.dock,
        "jack": [round(v, 2) for v in s.jack],
    }


def blank(s: Shape):
    """A solid dummy to print and hold: the body with its key and knob on."""
    b = s.body
    for _, n, p in s.skin:
        if n in ("talk_key", "knob", "dial"):
            b = b + p
            if n == "knob":  # close the 0.4 mm the real knob turns in
                c, e = p.center(), p.bounding_box().size
                long = {"roll": (2, 0, 0), "spine": (0, 0, 2), "bar": (0, 2, 0)}[s.id]
                core = [v + a if a else v / 2 for v, a in zip((e.X, e.Y, e.Z), long, strict=True)]
                b = b + Pos(c.X, c.Y, c.Z) * Box(*core)
    return b


COLORS = {
    "body": (0.8, 0.8, 0.78),
    "talk": (0.95, 0.3, 0.05),
}


def export(out: Path, only: list[str] | None = None) -> None:
    out.mkdir(parents=True, exist_ok=True)
    path = out / "shapes.json"
    table = {r["id"]: r for r in json.loads(path.read_text())} if path.exists() else {}
    for make in ALL:
        if only and make.__name__ not in only:
            continue
        s = make()
        bad = check(s)
        kids = []
        hide = ("room", "key", "pad", "post")  # room kept free, not things to see
        rows = [*s.skin, *[(f"x_{k}", n, p) for k, n, p in s.parts if k not in hide]]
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
        table[s.id] = n
        print(json.dumps(n))
    rows = [table[m.__name__] for m in ALL if m.__name__ in table]
    path.write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    export(Path(sys.argv[1]) if len(sys.argv) > 1 else Path("out/shapes"), sys.argv[2:])
