"""The shape proposals hold the parts they claim to hold."""

import pytest
import trimesh
from build123d import Pos, export_stl
from huxcase import device_shapes as ds


@pytest.fixture(scope="module", params=ds.ALL, ids=lambda f: f.__name__)
def shape(request):
    return request.param()


def part(shape, name):
    return next(p for _, n, p in shape.parts if n == name)


def test_every_part_fits_and_shares_no_room(shape):
    assert ds.check(shape) == []


def test_nothing_a_shape_needs_was_left_out(shape):
    # A fit check says nothing about a part nobody drew.
    kinds = [k for k, _, _ in shape.parts]
    for needed in ("speaker", "cell", "antenna", "jack", "usb", "key", "board", "room", "steel"):
        assert needed in kinds, needed
    names = [n for _, n, _ in shape.parts]
    assert {"lte", "wifi", "esp32", "lte_modem", "sim"} <= set(names)
    assert kinds.count("switch") >= 2  # one behind each end of the talk key
    assert "pot" in kinds or "left_key_travel" in names  # a way to set the volume
    assert ("dock" in kinds) == shape.dock


@pytest.mark.parametrize(
    "name", ["jack", "usb", "right_switch_0", "right_key_travel", "lte_modem", "speaker"]
)
def test_the_check_notices_a_part_out_of_place(shape, name):
    parts = shape.parts
    try:
        shape.parts = [(k, n, Pos(0, 0, 9) * p if n == name else p) for k, n, p in parts]
        assert ds.check(shape)
    finally:
        shape.parts = parts


def test_talk_key_is_a_long_bar_on_the_right_side(shape):
    key = next(p for _, n, p in shape.skin if n == "talk_key")
    assert shape.size[0] + 2 < key.bounding_box().max.X  # proud, found by touch
    assert key.bounding_box().size.Z >= 32


def test_talk_key_moves_far_enough_to_click_before_anything_stops_it(shape):
    lip = part(shape, "right_key_travel").bounding_box()
    switch = part(shape, "right_switch_0").bounding_box()
    assert ds.KEY_TRAVEL >= 1.0
    assert 0 <= lip.min.X - switch.max.X <= 0.5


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
