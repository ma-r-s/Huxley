"""The walkie board's rough floorplan (T1.64 gate 3) fits the HX-1 case.

Blocks are courtyards of part groups. If a block moves or grows, these say
whether it still fits the board and the case before anything is laid out.
"""

from __future__ import annotations

import pytest
from huxcase import board_floorplan as fp
from huxcase.concepts import hx1


def test_blocks_fit_the_board():
    assert fp.check_2d() == []


def test_one_face_could_not_hold_the_parts():
    # Why the board is two-sided: all the courtyards on one face would fill it
    # past any routable density (a first spin of this kind fills 40-55 %).
    both = (fp.fill(fp.FRONT) + fp.fill(fp.BACK)) * 100
    assert both > 80
    assert fp.fill(fp.FRONT) < 0.6 and fp.fill(fp.BACK) < 0.6


def test_heavy_parts_face_the_faceplate():
    front = {b.name for b in fp.BLOCKS if b.face == fp.FRONT}
    for heavy in (
        "A7670SA + RF feed + VBAT caps",
        "ESP32-S3-WROOM-1U",
        "USB-C",
        "BQ25601 + inductor",
    ):
        assert heavy in front


def test_kept_case_openings_line_up():
    # The faceplate's mic ports, light hole and the USB-C hole stay as they are.
    by = {b.name: b for b in fp.BLOCKS}

    def centre(b):
        return (b.x0 + b.w / 2, b.z0 + b.h / 2)

    for name, (x, z) in {
        "Mic": (19.3, 89.7),
        "Second mic (empty)": (19.3, 55.2),
        "Front light (WS2812)": (-27.2, 63.1),
    }.items():
        cx, cz = centre(by[name])
        assert abs(cx - x) < 0.1 and abs(cz - z) < 0.1, name
    usb = by["USB-C"]
    assert abs(usb.z0 + usb.h / 2 - hx1.BOARD_Z) < 0.1
    assert usb.face == fp.FRONT and fp.FRONT_Y == hx1.BOARD_TOP_Y


@pytest.fixture(scope="module")
def case():
    return hx1.build()


def test_board_and_blocks_clear_the_case(case):
    assert fp.case_hits(case) == []
