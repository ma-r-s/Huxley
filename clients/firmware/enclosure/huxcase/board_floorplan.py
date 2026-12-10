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

import json
import math
import sys
from itertools import pairwise
from pathlib import Path
from typing import NamedTuple

from build123d import (
    Box,
    Color,
    Compound,
    Cylinder,
    Plane,
    Polyline,
    Pos,
    Rot,
    Solid,
    extrude,
    make_face,
)

from huxcase import hardware as hw
from huxcase.concepts import hx1

BOARD_T = 1.6  # PCBWay's standard 4-layer stackup; the LTE feed is designed for it
FRONT_Y = hx1.BOARD_TOP_Y  # the board's front face stays where today's is (USB-C height)
BACK_Y = FRONT_Y + BOARD_T

# The case's free section at the board's depth (every slice from its front
# face to its back face), 0.4 mm in. Notches: the USB-C boss on the left,
# the lever's pivot on the right; the top corners clear the tub's blocks for
# the face screws' inserts. On top, the Wi-Fi antenna's cut-out (Espressif's
# Hardware Design Guidelines 1.4.7, Fig. 26): the module's antenna (its top
# 6 mm) hangs over free space, with no board 15 mm to its left, and on the
# feed side the board stops 2 mm past the module from WIFI_FEED_Z0 up. Below
# that the board goes on to the right: the faceplate's mic port is there, so
# the module can't take the corner Espressif prefers. The stub left of the
# cut-out carries the LTE lead up to the roof.
WIFI_X = (-2.0, 16.0)  # the module's body; feed on the right
WIFI_Z0 = 94.9  # where the module's antenna starts: the cut-out's floor
WIFI_CUT = (WIFI_X[0] - 15.0, WIFI_X[1] + 2.0)
WIFI_FEED_Z0 = 92.5  # from here up, no board more than 2 mm right of the module
OUTLINE = [
    (-32.2, 44.9), (29.9, 44.9), (29.9, 45.6), (29.6, 45.6), (29.6, 54.4), (29.9, 54.4),
    (29.9, 84.7), (29.9 - (WIFI_FEED_Z0 - 84.7), WIFI_FEED_Z0), (WIFI_CUT[1], WIFI_FEED_Z0),
    (WIFI_CUT[1], WIFI_Z0), (WIFI_CUT[0], WIFI_Z0), (WIFI_CUT[0], 100.9),
    (-22.9, 100.9), (-22.9, 91.7), (-32.2, 82.4),
    (-32.2, 80.8), (-29.4, 80.8), (-29.4, 64.0), (-32.2, 64.0),
]  # fmt: skip
HOLE_D = 2.9  # M2.5 clearance, as today; the reprinted faceplate's standoffs move here
HOLE_KEEP = 2.8  # radius kept clear round each hole on both faces
HOLES = [(-29.4, 48.4), (26.5, 63.3), (-5.9, 84.0)]  # the test jig locates on them too
SCREW_HEAD = (4.5, 1.6)  # M2.5 pan head, on the back face: diameter, height

EDGE_PARTS = {"USB-C", "USB-C shell legs"}  # parts that sit on the board's edge by design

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
    "keep": ("Kept clear", (0.55, 0.55, 0.55)),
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
    parts: tuple[str, ...] = ()  # selectors into the parts sketch, see block_parts()
    over: float = 0.0  # how far the block's top hangs past the board's top edge


# The parts each block holds: board_parts_sketch.json, from the vendors'
# reference designs with KiCad's IPC-7351 courtyards. A block must hold its
# largest part and leave the rest room to route: ROUTE_FILL of courtyard.
SKETCH = json.loads(Path(__file__).with_name("board_parts_sketch.json").read_text())
ROUTE_FILL = 0.6  # small parts: 60 % courtyard, the rest is fan-out and routing
BIG_FILL = 0.85  # parts of 20 mm2 or more pack densely; traces go round them
BIG = 20.0


def _selected(b: Block) -> list[dict]:
    """The sketch's part entries a block's selectors pick (optional ones out).

    A selector is a sketch block's name prefix, optionally ':+word' (only the
    roles containing word) or ':-word' (all but those)."""
    out = []
    for sel in b.parts:
        key, _, filt = sel.partition(":")
        names = [k for k in SKETCH["blocks"] if k.startswith(key)]
        assert len(names) == 1, (sel, names)
        for p in SKETCH["blocks"][names[0]]["parts"]:
            if p.get("optional") or not p.get("courtyard_mm"):
                continue
            role = p["role"]
            if filt.startswith("+") and filt[1:] not in role:
                continue
            if filt.startswith("-") and filt[1:] in role:
                continue
            out.append(p)
    return out


def block_parts(b: Block) -> list[tuple[str, float, float]]:
    """(role, courtyard w, courtyard h) for every footprint, counts expanded
    (footprints left empty included: they take room)."""
    out = []
    for p in _selected(b):
        w, h = p["courtyard_mm"]
        out.extend([(p["role"], w, h)] * int(p.get("count", 1)))
    return out


PLACEMENT_CAP = 200  # PCBWay's US$29 assembly offer, parts placed a board


def placements() -> int:
    """Parts the fab places on one board: every fitted footprint, and the
    plugs. Footprints left empty ('dnp' in the sketch, and the second mic's
    block) are not placed."""
    n = 0
    for b in BLOCKS:
        if "(empty)" in b.name:
            continue
        if b.group == "conn" and not b.parts:
            n += 1
        n += sum(int(p.get("count", 1)) - int(p.get("dnp", 0)) for p in _selected(b))
    return n


def block_need(b: Block) -> tuple[float, tuple[float, float]]:
    """(area the block needs, the largest part's courtyard)."""
    parts = block_parts(b)
    if not parts:
        return 0.0, (0.0, 0.0)
    i_big = max(range(len(parts)), key=lambda i: parts[i][1] * parts[i][2])
    big = parts[i_big]
    need = big[1] * big[2]
    for i, p in enumerate(parts):
        if i == i_big:
            continue
        a = p[1] * p[2]
        need += a / (BIG_FILL if a >= BIG else ROUTE_FILL)
    return need, (big[1], big[2])


# Front: the heavy and tall parts, reflowed last, right side up, and the SIM,
# which a person swaps with the faceplate off. Back: light parts, the jig's
# pads (pasted), the mics (bottom-port, each over a hole under its faceplate
# port), and the plugs in the channel between the cells, where every wire
# already comes up. Under the cell bridge's bar (the back, z 63-79.4) only
# parts up to 1.2 mm tall: SOT-23s, QFNs, passives.
F, K = FRONT, BACK
# The modem, turned 90 degrees counter-clockwise seen from the front: SIMCom's
# top edge (RF_ANT, pad 60, in its middle; VBAT, pads 55-57, toward its
# corner) faces left, VBAT 3-5 mm above RF_ANT; PWRKEY comes to the
# bottom-left corner and the SIM pads to the right edge.
MODEM = (-18.6, 49.0, 26.0, 25.0)
MIC_PORTS = [(19.35, 89.7), (19.32, 55.22)]  # the faceplate's, kept as they are
SEAL = 3.6  # bare board round each mic hole, where the faceplate's tube seats
MIC_HOLE_D = 0.8  # through the board, under each bottom-port mic
# The reprinted faceplate's mic tubes: 3.2 mm across (today's are 4.2 and stop
# 1.5 mm short of today's board), 1.2 mm bore as the port, ending 0.5 mm off
# the board on a die-cut foam gasket, pressed by the face screws: no glue.
# 3.6 is all the room port 2 has between the charger and the amp.
MIC_TUBE_D = 3.2
BLOCKS = [
    # Front
    Block("ESP32-S3-WROOM-1", "core", F, WIFI_X[0] - 0.75, 74.9, 19.5, 26.5, 3.1,
          ("ESP32-S3-WROOM-1 module:+WROOM",), over=101.4 - WIFI_Z0),
    Block("A7670SA", "lte", F, *MODEM, 2.5, ("A7670SA:+A7670SA-LASC", "A7670SA:+VDD_EXT")),
    Block("RF feed: pi + TVS", "lte", F, -22.4, 59.4, 3.4, 5.0, 0.6,
          ("A7670SA:+RF pi", "A7670SA:+RF series", "A7670SA:+RF TVS")),
    Block("USB-C", "conn", F, -29.4, 67.08, 10.4, 10.64, 3.3, ("USB-C",)),
    Block("USB ESD", "power", F, -29.0, 78.2, 6.0, 3.2, 1.1,
          ("2 x LM66100:+at the USB-C",)),
    Block("USB + dock OR", "power", F, -24.6, 45.2, 5.6, 5.4, 1.1,
          ("2 x LM66100:-at the",)),
    Block("Input OVP", "power", F, -31.9, 51.6, 6.9, 7.0, 1.1, ("Input over-voltage",)),
    Block("Front light", "led", F, -29.0, 61.6, 3.6, 2.9, 0.84, ("One WS2812",)),
    Block("BQ25601 charger", "power", F, 7.8, 45.2, 9.3, 15.1, 1.3, ("BQ25601",)),
    Block("Nano-SIM", "lte", F, -22.6, 78.2, 13.6, 14.22, 1.4, ("Nano-SIM",)),
    # The card goes in and out at the top (push-push), out over the Wi-Fi
    # cut-out: kept clear to the board's edge for it and a fingernail.
    Block("SIM card's way out", "keep", F, -22.6, 92.82, 13.6, 1.75, 0.05),
    Block("ESP caps, boot, EN", "core", F, -8.6, 91.5, 5.45, 2.8, 1.3,
          ("ESP32-S3-WROOM-1 module:-WROOM", "ESP BOOT")),
    Block("Mic port seal", "keep", F, MIC_PORTS[0][0] - SEAL / 2, MIC_PORTS[0][1] - SEAL / 2,
          SEAL, SEAL, 0.05),
    Block("Second mic port seal", "keep", F, MIC_PORTS[1][0] - SEAL / 2,
          MIC_PORTS[1][1] - SEAL / 2, SEAL, SEAL, 0.05),
    Block("ES7210 mic ADC + echo network", "audio", F, 17.2, 73.2, 12.0, 10.3, 1.0,
          ("ES7210", "Echo")),
    Block("TPA2013D1 amp", "audio", F, 21.55, 45.2, 7.75, 15.05, 2.0, ("TPA2013D1",)),
    # Back
    Block("Dock plug", "conn", K, -11.0, 45.5, 8.0, 5.0, 5.8),
    Block("Speaker plug", "conn", K, -11.0, 51.5, 8.0, 5.0, 5.8),
    Block("Key plug", "conn", K, -11.0, 57.5, 8.0, 5.0, 5.8),
    Block("Dock TVS", "power", K, -2.6, 45.5, 2.7, 5.4, 1.1, ("2 x LM66100:+at the dock",)),
    Block("Key TVS", "power", K, -2.6, 57.5, 2.7, 2.2, 0.6, ("Line TVS:+key",)),
    Block("ES8311 codec", "audio", K, 21.3, 45.2, 8.0, 5.8, 1.0, ("ES8311",)),
    Block("3.3 V LDO", "power", K, 7.0, 80.0, 6.6, 3.4, 1.1, ("TLV75733P",)),
    Block("Cell plug 1", "conn", K, 0.5, 45.5, 8.0, 5.0, 5.8),
    Block("Cell plug 2", "conn", K, 0.5, 51.5, 8.0, 5.0, 5.8),
    Block("NTC plug", "conn", K, 0.5, 57.5, 8.0, 5.0, 5.8),
    # The lever's two wires, by its switch: a side-entry 1 mm plug (JST SH
    # class, 2.95 mm tall) fits the back's 3.5 mm there; the channel is full.
    Block("Lever plug", "conn", K, 22.3, 80.9, 6.4, 4.4, 3.0),
    Block("Lever TVS", "power", K, 25.7, 78.8, 3.1, 1.7, 0.6, ("Line TVS:+lever",)),
    Block("Fuses", "power", K, 8.9, 45.2, 5.9, 8.5, 1.6, ("2 x SMD1812",)),
    # The rocker's one-shot into QON and its read for a GPIO, behind the charger.
    Block("Key one-shot", "power", K, 15.2, 45.2, 5.7, 7.4, 1.1, ("Power key one-shot",)),
    Block("Mic", "audio", K, 15.6, 86.0, 6.3, 6.15, 1.0, ("Mic",)),
    Block("Second mic (empty)", "audio", K, MIC_PORTS[1][0] - 1.8, MIC_PORTS[1][1] - 2.15,
          3.6, 4.3, 1.0, ("Mic:+MEMS",)),
    Block("LTE u.FL", "lte", K, -22.9, 57.6, 4.3, 5.0, 2.5, ("A7670SA:+u.FL",)),
    Block("LTE lead lane", "keep", K, -21.3, 63.0, 2.2, 37.6, 1.13),
    Block("USB-C shell legs", "keep", K, -29.4, 67.08, 7.4, 10.64, 1.0),
    Block("Modem bulk, 3 x 7343", "lte", K, -25.8, 45.2, 14.0, 10.2, 3.1, ("Modem bulk",)),
    Block("Modem VBAT caps", "lte", K, -18.7, 64.5, 7.3, 5.7, 0.6, ("A7670SA:+VBAT",)),
    Block("Modem power switch", "lte", K, -31.9, 51.6, 5.7, 8.2, 1.1, ("Modem power load",)),
    Block("Modem key, reset", "lte", K, -18.2, 55.8, 6.4, 8.3, 1.1, ("Modem PWRKEY:-SIM",)),
    Block("SIM ESD", "lte", K, -18.2, 82.0, 5.9, 6.4, 1.0, ("Modem PWRKEY:+SIM",)),
    Block("Level shifter", "lte", K, 16.9, 66.5, 8.4, 7.5, 1.2, ("Level shifter",)),
    Block("Watchdog", "power", K, 16.9, 74.4, 8.4, 6.1, 1.1, ("STWD100",)),
    Block("LED switch", "led", K, 7.4, 88.1, 7.8, 6.2, 1.1, ("LED supply",)),
    Block("DW01A + FETs", "power", K, -11.0, 63.0, 10.0, 6.9, 1.1, ("DW01A",)),
    Block("BQ27220 gauge + shunt", "power", K, -0.6, 63.0, 9.1, 7.2, 0.6, ("BQ27220",)),
    Block("Modem USB ESD", "lte", K, -18.7, 78.5, 4.0, 2.8, 0.6, ("Modem USB ESD",)),
    Block("Jig pads: modem USB", "test", K, -18.7, 70.6, 7.5, 7.5, 0.05),
    Block("Jig pads: ESP", "test", K, -1.0, 79.8, 7.5, 7.5, 0.05),
    Block("Jig pads: power", "test", K, 9.0, 63.0, 7.5, 7.5, 0.05),
    Block("Jig pads: audio", "test", K, 9.0, 70.9, 7.5, 7.5, 0.05),
] + [
    # The lights: two rows above the cells, where the light reaches the frosted top.
    Block(f"LED {k + 1}", "led", K, x0, z0, 3.6, 2.9, 0.84, ("One WS2812",))
    for k, (x0, z0) in enumerate(
        [(-8.6, 88.1), (-4.6, 88.1), (-0.6, 88.1), (3.4, 88.1), (-6.6, 91.4), (-2.6, 91.4), (1.4, 91.4)]
    )
]  # fmt: skip

# Off the board. LTE: a ground-plane-independent flex on the inside of the
# roof, behind the board, its lead up LTE lead lane to the u.FL. The roof's
# free space behind the board is 34 x 20 (LTE_ZONE; the tub's features at
# x -25 and, past y 7.7, at x 9.9), or 52 long within 7.6 of the board's
# back. Spin 1 measures the candidates that fit it, LTE_CANDIDATES; the
# drawn one is ANTENNAS. The research's first and third picks (40 x 15,
# 61 x 20) don't fit; its second, the 2JF0224P, does. Dock: a bought 4-pin
# magnetic pogo receptacle (hard-gold contacts, magnets built in) in the
# floor between the cell holders, wired to the dock plug; so no board
# copper is ever touched.
LTE_ZONE = (-24.6, 9.6, -3.4, 16.6)
LTE_STRIP = (-24.6, 27.6, -3.4, 7.6)  # the long free strip along the board's back
LTE_CANDIDATES = {
    "LTE flex (AANI-FB-0174, 30 x 20)": (-24.6, 5.4, -3.4, 16.6),
    "LTE flex (2J 2JF0224P, 40 x 7)": (-24.6, 15.4, 0.3, 7.3),
}
ANTENNAS = dict(list(LTE_CANDIDATES.items())[:1])
# The LTE lead (Abracon's drawing: the cable leaves the middle of a long side,
# square to it; L = 75 mm from that edge to the plug). It leaves toward the
# board, bends to run along the board's back under the roof, bends down into
# its lane and runs down it to the u.FL. The first bend has the 3.9 mm
# between the antenna and the board (the cable makers ask 4.5, I-PEX's
# minimum is 1.1); the second has 4.5.
LEAD_X = -20.2  # the lane's centre line
LEAD_EXIT = (-9.6, -3.4)  # cable exit: the middle of the 0174's front long side
LEAD_D = 1.13  # the flex antennas' micro-coax
LEAD_L = 75.0  # AANI-FB-0174-1
LEAD_BEND = 4.5  # the second bend's radius; the first is set by the room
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
    """Block area on a face (on the board) over the face's usable area (holes' keep-outs off)."""
    used = sum(b.w * (b.h - b.over) for b in BLOCKS if b.face == face)
    return used / (outline_area() - len(HOLES) * math.pi * HOLE_KEEP**2)


def check_2d(edge: float = 0.3, gap: float = 0.4) -> list[str]:
    """Every block on the board, apart from its neighbours, clear of the holes,
    short enough for its face, and big enough for its parts."""
    errs = []
    for b in BLOCKS:
        on = b.h - b.over  # the part of the block over the board
        top = on - 1e-3 if b.over else on  # its hanging edge sits on the board's edge
        pts = [(b.x0 + i * b.w / 8, b.z0 + j * top / 8) for i in range(9) for j in range(9)]
        rim = [p for p in pts if p[0] in (b.x0, b.x0 + b.w) or p[1] in (b.z0, b.z0 + top)]
        if b.over:  # the edge it hangs over is the board's
            rim = [p for p in rim if p[1] != b.z0 + top]
        if not all(_inside(*p) for p in pts):
            errs.append(f"{b.name}: off the board")
        elif b.name not in EDGE_PARTS and min(_edge_distance(*p) for p in rim) < edge - 1e-6:
            errs.append(f"{b.name}: within {edge} mm of the edge")
        for hx, hz in HOLES:
            nx, nz = min(max(hx, b.x0), b.x0 + b.w), min(max(hz, b.z0), b.z0 + b.h)
            if math.hypot(hx - nx, hz - nz) < HOLE_KEEP - 1e-6:
                errs.append(f"{b.name}: in the keep-out of the hole at ({hx}, {hz})")
        if b.face == FRONT and b.t > FRONT_LIMIT:
            errs.append(f"{b.name}: {b.t} mm tall, the front has {FRONT_LIMIT}")
        if b.face == BACK:
            for x0, x1, z0, z1, lim in BACK_LIMITS:
                over = b.x0 < x1 and x0 < b.x0 + b.w and b.z0 < z1 and z0 < b.z0 + b.h
                if over and b.t > lim:
                    errs.append(f"{b.name}: {b.t} mm tall where the back has {lim}")
        need, (bw, bh) = block_need(b)
        fits_big = (b.w >= bw - 1e-6 and b.h >= bh - 1e-6) or (
            b.w >= bh - 1e-6 and b.h >= bw - 1e-6
        )
        if not fits_big:
            errs.append(f"{b.name}: its largest part ({bw} x {bh}) does not fit")
        if b.w * b.h < need - 0.05:
            errs.append(f"{b.name}: {b.w * b.h:.0f} mm2, its parts need {need:.0f}")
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


def overlap(a, b) -> float:
    """Volume two shapes share (build123d gives None for some empty results)."""
    r = a & b
    return 0.0 if r is None else r.volume


def board_solid() -> Solid:
    face = make_face(Polyline(*[(x, 0.0, z) for x, z in OUTLINE], close=True))
    solid = extrude(face, amount=BOARD_T, dir=(0, 1, 0))
    solid = Pos(0, FRONT_Y, 0) * solid
    for hx, hz in HOLES:
        solid -= Pos(hx, (FRONT_Y + BACK_Y) / 2, hz) * Rot(90, 0, 0) * Cylinder(HOLE_D / 2, 5)
    for mx, mz in MIC_PORTS:
        solid -= Pos(mx, (FRONT_Y + BACK_Y) / 2, mz) * Rot(90, 0, 0) * Cylinder(MIC_HOLE_D / 2, 5)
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
            v = overlap(solid, shape)
            if v > 0.01:
                hits.append((name, pname, round(v, 2)))
    # Off-board parts: antennas against everything; the dock against everything
    # but the tub's grey base, whose floor gets its pocket in spin 2's case.
    for name, solid in antenna_solids() + candidate_solids()[1:]:
        for pname, shape in parts:
            v = overlap(solid, shape)
            if v > 0.001:
                hits.append((name, pname, round(v, 3)))
    for name, solid in dock_solids():
        for pname, shape in parts:
            if pname == "tub_grey":
                continue
            v = overlap(solid, shape)
            if v > 0.01:
                hits.append((name, pname, round(v, 2)))
    return hits


def antenna_solids() -> list[tuple[str, Solid]]:
    """Each antenna as a 0.28 mm sheet stuck to the inside of the roof, and the
    LTE lead's run from the top of its lane, behind the board, to the antenna."""
    roof = hx1.H - hx1.T
    out = [
        (name, _box(x0, x1, y0, y1, roof - 0.3, roof - 0.02))
        for name, (x0, x1, y0, y1) in ANTENNAS.items()
    ]
    out.append(("LTE lead", lead_solid()))
    return out


def lead_path() -> tuple[list[tuple[float, float, float]], tuple[float, float]]:
    """The lead's centre line from the antenna's edge to the u.FL, and its two
    bend radii."""
    roof = hx1.H - hx1.T
    zc = roof - LEAD_D / 2 - 0.02
    yr = BACK_Y + LEAD_D / 2 + 0.1  # behind the board, clear of its back face
    ex, ey = LEAD_EXIT
    ra, rb = ey - yr, LEAD_BEND
    pts = [(ex, ey, zc)]
    for i in range(1, 9):  # off the antenna, square to it, turning along the board
        t = math.radians(90 * i / 8)
        pts.append((ex - ra + ra * math.cos(t), ey - ra * math.sin(t), zc))
    xb = LEAD_X + rb
    for i in range(9):  # under the roof, turning down into the lane
        t = math.radians(90 * i / 8)
        pts.append((xb - rb * math.sin(t), yr, zc - rb + rb * math.cos(t)))
    ufl = next(b for b in BLOCKS if b.name == "LTE u.FL")
    pts.append((LEAD_X, yr, ufl.z0 + ufl.h / 2))
    return pts, (ra, rb)


def lead_length() -> float:
    pts, _ = lead_path()
    return sum(math.dist(a, b) for a, b in pairwise(pts))


def lead_solid() -> Solid:
    pts, _ = lead_path()
    out = None
    for a, b in pairwise(pts):
        d = tuple(q - p for p, q in zip(a, b, strict=True))
        seg = Solid.make_cylinder(LEAD_D / 2, math.dist(a, b), Plane(origin=a, z_dir=d))
        out = seg if out is None else out + seg
    assert out is not None
    return out


def candidate_solids() -> list[tuple[str, Solid]]:
    """Every LTE candidate, as antenna_solids() draws the chosen one."""
    roof = hx1.H - hx1.T
    return [
        (name, _box(x0, x1, y0, y1, roof - 0.3, roof - 0.02))
        for name, (x0, x1, y0, y1) in LTE_CANDIDATES.items()
    ]


METAL = {"metal", "screw", "cell", "wire_red", "wire_black", "wire_white"}
# On the new board: the parts with metal shells or cans (the ESP module's own
# can is part of its antenna design and left out).
METAL_BLOCKS = ("A7670SA", "Nano-SIM", "USB-C", "LTE u.FL")


def wifi_antenna_solid() -> Solid:
    """The module's antenna: its top 6 mm, hanging over the board's cut-out."""
    return _box(WIFI_X[0], WIFI_X[1], FRONT_Y - 3.1, FRONT_Y, WIFI_Z0, 100.9)


def new_screws() -> Solid:
    """The new board's M2.5 screws: into the faceplate's standoffs, heads on the back."""
    d, t = SCREW_HEAD
    out = None
    for hx, hz in HOLES:
        shank = (
            Pos(hx, (FRONT_Y - 6.0 + BACK_Y) / 2, hz)
            * Rot(90, 0, 0)
            * Cylinder(1.25, BACK_Y - FRONT_Y + 6.0)
        )
        head = Pos(hx, BACK_Y + t / 2, hz) * Rot(90, 0, 0) * Cylinder(d / 2, t)
        out = shank + head if out is None else out + shank + head
    assert out is not None
    return out


def antenna_clearances(concept, lte_name: str | None = None) -> dict[str, tuple[float, str]]:
    """Nearest metal to each antenna: the case's metal parts, cells and today's
    harness (today's board and its screws left out), and the new board's
    screws. Also the antennas to each other and the Wi-Fi antenna to the LTE
    lead. lte_name picks an LTE candidate; the drawn one by default."""
    metal = [
        (p.name, p.shape)
        for p in concept.parts
        if p.kind in METAL and not p.name.startswith(("board_", "ribbon_"))
    ] + [("new board screws", new_screws())]
    metal += [(b.name, block_solid(b)) for b in BLOCKS if b.name in METAL_BLOCKS]
    ants = dict(antenna_solids())
    cands = dict(candidate_solids())
    lte = (
        cands[lte_name]
        if lte_name
        else next(v for k, v in ants.items() if k.startswith("LTE flex"))
    )
    wifi = wifi_antenna_solid()
    lane = next(block_solid(b) for b in BLOCKS if b.name == "LTE lead lane")
    out = {}
    for label, solid in (("wifi", wifi), ("lte", lte)):
        d, name = min((solid.distance_to(shape), name) for name, shape in metal)
        out[f"{label} to metal"] = (round(d, 1), name)
    cells = min(lte.distance_to(p.shape) for p in concept.parts if p.kind == "cell")
    out["lte to cells"] = (round(cells, 1), "cell")
    out["wifi to lte"] = (round(wifi.distance_to(lte), 1), "LTE flex")
    lead = min(wifi.distance_to(ants["LTE lead"]), wifi.distance_to(lane))
    out["wifi to lte lead"] = (round(lead, 1), "LTE lead")
    return out


def dock_solids() -> list[tuple[str, Solid]]:
    """The receptacle's contact body and its two magnets, from the floor up."""
    out = []
    for name, (x0, x1, y0, y1) in DOCK.items():
        if name == "contacts":
            out.append((f"dock {name}", _box(x0, x1, y0, y1, -0.01, hx1.T + 3.0)))
        else:
            cyl = Pos((x0 + x1) / 2, (y0 + y1) / 2, 0.8) * Cylinder((x1 - x0) / 2, 1.6)
            out.append((f"dock {name}", cyl))
    return out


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
    for name, solid in antenna_solids():
        kind = "lead" if name == "LTE lead" else "ant_lte"
        add(solid, kind, name.replace(" ", "_").replace(",", ""), (0.8, 0.5, 0.1))
    for name, solid in dock_solids():
        add(solid, "dock", name.split()[-1], (0.85, 0.7, 0.2))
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
        print(f"{face}: {fill(face):.0%} of the face in blocks (parts + routing room)")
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
