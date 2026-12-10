"""The walkie board's rough floorplan (T1.64 gate 3) fits the HX-1 case.

Blocks are part groups sized from the parts sketch (board_parts_sketch.json):
each holds its largest part plus room to route the rest. If a block moves or
grows, these say whether it still fits the board and the case before anything
is laid out.
"""

from __future__ import annotations

import math

import pytest
from huxcase import board_floorplan as fp
from huxcase.concepts import hx1


def test_blocks_fit_the_board_and_hold_their_parts():
    # On the board, apart, clear of the holes, short enough for their face,
    # and big enough for their parts (fp.block_need).
    assert fp.check_2d() == []


def test_every_part_in_the_sketch_has_a_block():
    placed = set()
    for b in fp.BLOCKS:
        for sel in b.parts:
            key, _, filt = sel.partition(":")
            name = next(k for k in fp.SKETCH["blocks"] if k.startswith(key))
            for p in fp.SKETCH["blocks"][name]["parts"]:
                role = p["role"]
                if filt.startswith("+") and filt[1:] not in role:
                    continue
                if filt.startswith("-") and filt[1:] in role:
                    continue
                placed.add((name, role))
    missing = [
        (name, p["role"])
        for name, blk in fp.SKETCH["blocks"].items()
        if not name.startswith("ESP32-S3-WROOM-1U")  # the fallback module, same pads
        for p in blk["parts"]
        if not p.get("optional") and (name, p["role"]) not in placed
    ]
    assert missing == []


def test_one_face_could_not_hold_the_parts():
    # Why the board is two-sided: the blocks of both faces (parts plus their
    # routing room) are more than one face, and each face keeps slack.
    assert fp.fill(fp.FRONT) + fp.fill(fp.BACK) > 1.0
    assert fp.fill(fp.FRONT) < 0.7 and fp.fill(fp.BACK) < 0.7


def test_heavy_parts_face_the_faceplate():
    front = {b.name for b in fp.BLOCKS if b.face == fp.FRONT}
    for heavy in ("A7670SA", "ESP32-S3-WROOM-1", "USB-C", "BQ25601 charger", "Nano-SIM"):
        assert heavy in front


def test_sim_comes_out_at_the_top_edge():
    # Swapped with the faceplate off: the card slides out over the Wi-Fi cut-out.
    by = {b.name: b for b in fp.BLOCKS}
    sim, out = by["Nano-SIM"], by["SIM card's way out"]
    assert out.face == sim.face == fp.FRONT
    assert out.x0 == sim.x0 and out.w == sim.w
    assert out.z0 - (sim.z0 + sim.h) < 0.5
    # Nothing on the front above it, and bare edge or open air at its middle.
    above = [
        b.name
        for b in fp.BLOCKS
        if b.face == fp.FRONT
        and b.z0 >= sim.z0 + sim.h
        and b.x0 < sim.x0 + sim.w
        and sim.x0 < b.x0 + b.w
        and b is not out
    ]
    assert above == []
    assert not fp._inside(sim.x0 + sim.w / 2, out.z0 + out.h + 0.4)


def test_protection_sits_at_its_connector():
    # ESD and surge parts within a millimetre of what they guard (or right behind it).
    by = {b.name: b for b in fp.BLOCKS}

    def gap(a, b):
        dx = max(b.x0 - (a.x0 + a.w), a.x0 - (b.x0 + b.w), 0.0)
        dz = max(b.z0 - (a.z0 + a.h), a.z0 - (b.z0 + b.h), 0.0)
        return math.hypot(dx, dz)

    for guard, plug in (
        ("USB ESD", "USB-C"),
        ("Dock TVS", "Dock plug"),
        ("Key TVS", "Key plug"),
        ("Lever TVS", "Lever plug"),
        ("SIM ESD", "Nano-SIM"),
        ("RF feed: pi + TVS", "A7670SA"),
    ):
        assert gap(by[guard], by[plug]) < 1.0, guard


def test_kept_case_openings_line_up():
    # The faceplate's mic ports, light hole and the USB-C hole stay as they are.
    by = {b.name: b for b in fp.BLOCKS}

    def centre(b):
        return (b.x0 + b.w / 2, b.z0 + b.h / 2)

    cx, cz = centre(by["Front light"])
    assert abs(cx - -27.2) < 0.1 and abs(cz - 63.1) < 0.1
    # Bottom-port mics on the back, each over a hole under its port; the
    # faceplate's tube seats on bare board round the hole on the front.
    for (px, pz), mic, seal in zip(
        fp.MIC_PORTS,
        ("Mic", "Second mic (empty)"),
        ("Mic port seal", "Second mic port seal"),
        strict=True,
    ):
        assert abs(px - 19.3) < 0.1 and pz in (89.7, 55.22)
        m, s = by[mic], by[seal]
        assert m.face == fp.BACK and s.face == fp.FRONT
        assert m.x0 + 1.0 < px < m.x0 + m.w - 1.0 and m.z0 + 1.0 < pz < m.z0 + m.h - 1.0
        sx, sz = centre(s)
        # The reprinted tube (today's is 4.2 mm across) seats inside the bare seal.
        assert s.w - 0.4 >= fp.MIC_TUBE_D
        assert abs(sx - px) < 1e-6 and abs(sz - pz) < 1e-6 and s.w / 2 > fp.MIC_HOLE_D
    usb = by["USB-C"]
    assert abs(usb.z0 + usb.h / 2 - hx1.BOARD_Z) < 0.1
    assert usb.face == fp.FRONT and fp.FRONT_Y == hx1.BOARD_TOP_Y


def test_wifi_antenna_hangs_over_free_space():
    # Espressif's Fig. 26: no board under the antenna, none for 15 mm on the
    # side away from the feed, at most 2 mm past the feed side.
    x0, x1 = fp.WIFI_X
    for i in range(41):
        x = x0 - 15 + i * (x1 - x0 + 17) / 40
        for z in (fp.WIFI_Z0 + 0.1, 97.9, 100.8):
            assert not fp._inside(x, z), (x, z)
    # Past the feed side the board stops within 2 mm, from a little below the antenna up.
    for i in range(30):
        x = x1 + 2.05 + i * 0.5
        for z in (fp.WIFI_FEED_Z0 + 0.05, fp.WIFI_Z0 + 0.1, 100.8):
            assert not fp._inside(x, z), (x, z)
    mod = next(b for b in fp.BLOCKS if b.name == "ESP32-S3-WROOM-1")
    assert mod.z0 + mod.h - mod.over == pytest.approx(fp.WIFI_Z0)
    assert hx1.H - hx1.T > 100.9  # the antenna's end stays under the roof


def test_lte_feed_is_short_and_its_lead_has_a_lane():
    by = {b.name: b for b in fp.BLOCKS}
    x0, z0, _, h = fp.MODEM
    pad = (x0, z0 + h / 2)  # RF_ANT, middle of the turned module's left edge
    ufl = by["LTE u.FL"]
    feed = math.hypot(ufl.x0 + ufl.w / 2 - pad[0], ufl.z0 + ufl.h / 2 - pad[1])
    assert feed < 20  # SIMCom: within 20 mm
    lane = by["LTE lead lane"]
    assert lane.face == fp.BACK and lane.x0 <= fp.LEAD_X - fp.LEAD_D / 2
    assert lane.x0 + lane.w >= fp.LEAD_X + fp.LEAD_D / 2
    assert lane.z0 - (ufl.z0 + ufl.h) < 1.0 and lane.z0 + lane.h > fp.WIFI_Z0
    assert lane.x0 + lane.w < fp.WIFI_CUT[0]  # it rises left of the Wi-Fi cut-out


def test_lte_lead_route_fits_its_cable():
    # Along its real route: square off the antenna's edge, along the board's
    # back under the roof, down the lane. Bends the cable takes, slack to clip.
    _, (first, second) = fp.lead_path()
    assert first >= 3.9 and second >= fp.LEAD_BEND
    assert fp.lead_length() + 5.0 <= fp.LEAD_L - 10.0  # 5 mm into the plug, 10 of slack
    lead = fp.lead_solid()
    assert fp.overlap(lead, fp.board_solid()) < 1e-3
    for _, sheet in fp.candidate_solids()[:1]:
        assert fp.overlap(lead, sheet) < 0.01  # it meets the sheet at its exit only


@pytest.mark.xfail(strict=True, reason="phase 1 trims to PCBWay's cap (board.md, the fab)")
def test_placements_fit_the_fab_offer():
    assert fp.placements() <= fp.PLACEMENT_CAP


def test_lte_candidates_sit_in_the_free_roof():
    assert fp.LTE_ZONE[2] - fp.BACK_Y >= 4.5  # Antenova: 3 mm off a board's edge at least
    assert set(fp.ANTENNAS) <= set(fp.LTE_CANDIDATES)
    for x0, x1, y0, y1 in fp.LTE_CANDIDATES.values():
        assert any(
            zx0 <= x0 and x1 <= zx1 and zy0 <= y0 and y1 <= zy1
            for zx0, zx1, zy0, zy1 in (fp.LTE_ZONE, fp.LTE_STRIP)
        )
    # The 0174's lead leaves the middle of its long side, toward the board.
    x0, x1, y0, _ = fp.ANTENNAS[next(iter(fp.ANTENNAS))]
    assert pytest.approx(((x0 + x1) / 2, y0)) == fp.LEAD_EXIT


@pytest.fixture(scope="module")
def case():
    return hx1.build()


def test_board_blocks_antennas_and_dock_clear_the_case(case):
    assert fp.case_hits(case) == []


def test_antenna_clearances(case):
    # The numbers board.md quotes. Today's working Wi-Fi antenna sits 7.9 mm
    # from the talk switch's plate and 14.5 from the face screws' inserts.
    c = fp.antenna_clearances(case)
    assert c["lte to cells"][0] >= 20
    assert c["wifi to metal"][0] >= 6
    assert c["lte to metal"][0] >= 4.5
    assert c["wifi to lte"][0] >= 6
    assert c["wifi to lte lead"][0] >= 8  # its shield is metal: no nearer than the rest
    for name in fp.LTE_CANDIDATES:
        c = fp.antenna_clearances(case, name)
        assert c["lte to cells"][0] >= 20 and c["wifi to lte"][0] >= 6, name
        assert c["lte to metal"][0] >= 3.5, name
