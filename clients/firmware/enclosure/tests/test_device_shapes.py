"""The shape proposals hold the parts they claim to hold."""

import pytest
import trimesh
from build123d import Pos, export_stl
from huxcase import device_shapes as ds

# What a walkie is made of. A fit check can't complain about a part nobody
# drew: the first version had no talk switch, the second no microphone.
NEEDED = (
    *("speaker", "mic", "tube", "cell", "pot", "board", "chip", "antenna"),
    *("jack", "usb", "key", "pad", "switch", "post", "steel", "room"),
)


@pytest.fixture(scope="module", params=ds.ALL, ids=lambda f: f.__name__)
def shape(request):
    return request.param()


def part(shape, name):
    return next(p for _, n, p in shape.parts if n == name)


def test_every_part_fits_and_shares_no_room(shape):
    assert ds.check(shape) == []


def test_nothing_a_shape_needs_was_left_out(shape):
    kinds = [k for k, _, _ in shape.parts]
    for needed in NEEDED:
        assert needed in kinds, needed
    names = [n for _, n, _ in shape.parts]
    assert {"lte", "wifi", "esp32", "lte_modem", "sim"} <= set(names)
    assert kinds.count("switch") >= 2  # one behind each end of the talk key
    assert ("dock" in kinds) == shape.dock


def test_the_check_notices_any_part_out_of_place(shape):
    """Move each part 14 mm up: whatever it is, something must complain."""
    parts = shape.parts
    loose = ("room", "antenna", "post", "steel", "pad", "tube")  # checked by what they touch
    missed = []
    try:
        for name in [n for k, n, _ in parts if k not in loose]:
            shape.parts = [(k, n, Pos(0, 0, 14) * p if n == name else p) for k, n, p in parts]
            if not ds.check(shape):
                missed.append(name)
    finally:
        shape.parts = parts
    assert not missed


def test_the_mic_hears_through_its_own_hole(shape):
    hole = part(shape, "mic_tube").center()
    mic = part(shape, "mic").center()
    assert abs(hole.X - mic.X) < 0.1 and abs(hole.Z - mic.Z) < 0.1
    shell = [p for _, n, p in shape.skin if n in ("shell", "cap", "tube")]
    probe = ds.cyl_y(hole.X, hole.Z, 0.5, -0.5, ds.T)
    assert all(ds.overlap(probe, p) < 0.01 for p in shell)  # open to the outside


def test_nothing_to_turn_or_press_is_opposite_the_talk_key(shape):
    # Squeezing to talk must not change the volume.
    key = next(p for _, n, p in shape.skin if n == "talk_key").bounding_box()
    for name in ("knob", "dial"):
        for p in (p for _, n, p in shape.skin if n == name):
            b = p.bounding_box()
            on_left = b.min.X < 0
            assert not (on_left and b.min.Z < key.max.Z and b.max.Z > key.min.Z)


def test_talk_key_is_a_long_bar_on_the_right_side(shape):
    key = next(p for _, n, p in shape.skin if n == "talk_key")
    assert shape.size[0] + 2 < key.bounding_box().max.X  # proud, found by touch
    assert key.bounding_box().size.Z >= 32


def test_talk_key_moves_far_enough_to_click_before_anything_stops_it(shape):
    lip = part(shape, "right_key_travel").bounding_box()
    for i in (0, 1):
        switch = part(shape, f"right_switch_{i}").bounding_box()
        pad = part(shape, f"right_pad_{i}").bounding_box()
        rest = pad.min.X - switch.max.X  # the pad all but touches the switch
        assert 0 <= rest <= 0.2
        assert ds.KEY_TRAVEL - rest >= 0.8  # left to press the switch and squash the pad
        assert lip.min.X >= switch.max.X  # the key's lip stops before the switch's body


def test_spine_is_gripped_by_its_battery_not_by_its_key():
    s = ds.spine()
    cell = part(s, "cell").bounding_box()
    key = next(p for _, n, p in s.skin if n == "talk_key").bounding_box()
    assert cell.max.X < s.size[0] / 2 < key.min.X


def test_printable_dummy_is_one_closed_solid(shape, tmp_path):
    b = ds.blank(shape)
    assert len(b.solids()) == 1 and b.is_valid
    export_stl(b, str(tmp_path / "blank.stl"))
    assert trimesh.load(tmp_path / "blank.stl").is_watertight  # a slicer needs it closed


def test_roll_stands_up_by_itself():
    front, back = ds.stands(ds.roll())
    assert front > 3 and back > 3
