"""The shape proposals hold the parts they claim to hold."""

import pytest
import trimesh
from build123d import export_stl
from huxcase import device_shapes as ds


@pytest.fixture(scope="module", params=ds.ALL, ids=lambda f: f.__name__)
def shape(request):
    return request.param()


def test_every_part_fits_inside_and_shares_no_room(shape):
    assert ds.check(shape) == []


def test_the_board_has_the_area_its_parts_need(shape):
    assert shape.board[0] * shape.board[1] >= ds.BOARD_NEED


def test_the_lte_antenna_keeps_its_distance_from_metal(shape):
    # v2's floorplan accepted 4.6 mm to the nearest small metal; hold near it.
    assert ds.numbers(shape)["lte_to_metal"][0] >= 4.4


def test_talk_key_is_on_the_right_side(shape):
    key = next(p for _, n, p in shape.skin if n == "talk_key")
    assert shape.size[0] + 2 < key.bounding_box().max.X  # proud, found by touch
    assert key.bounding_box().size.Z >= 45


def test_printable_dummy_is_one_closed_solid(shape, tmp_path):
    b = ds.blank(shape)
    assert len(b.solids()) == 1 and b.is_valid
    export_stl(b, str(tmp_path / "blank.stl"))
    assert trimesh.load(tmp_path / "blank.stl").is_watertight  # a slicer needs it closed


def test_roll_stands_up_by_itself():
    front, back = ds.stands(ds.roll(), 12.0)
    assert front > 3 and back > 3
