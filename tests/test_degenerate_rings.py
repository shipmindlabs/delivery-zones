"""Rings that enclose nothing: corners repeated, or all on one line.

Three entries in a list are not three corners. A ring written as ``[a, b, a]``
walks out and back, and one whose positions all sit on a single line is a
segment with no inside -- both pass a length check and then answer every
lookup with ``False``, which is a zone that silently covers nobody. These
tests hold the refusal, and hold the door open for the thin triangles and
block-sized rings a real catalogue contains.
"""

from __future__ import annotations

import pytest

from delivery_zones import (
    GeometryError,
    Polygon,
    Zone,
    point_in_polygon,
)

UNIT = [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0], [0.0, 0.0]]


def _feature(rings):
    return {
        "type": "Feature",
        "id": "degenerate",
        "geometry": {"type": "Polygon", "coordinates": rings},
        "properties": {"store_id": "store-1", "fee_tier": "standard"},
    }


def test_a_ring_that_walks_out_and_back_is_refused():
    with pytest.raises(GeometryError) as refusal:
        Polygon.from_rings([[[0.0, 0.0], [1.0, 1.0], [0.0, 0.0]]])

    assert "exterior" in str(refusal.value)
    assert "distinct" in str(refusal.value)


def test_a_ring_of_two_corners_repeated_is_refused():
    with pytest.raises(GeometryError) as refusal:
        Polygon.from_rings(
            [[[0.0, 0.0], [1.0, 0.0], [0.0, 0.0], [1.0, 0.0], [0.0, 0.0]]]
        )

    assert "exterior" in str(refusal.value)


def test_a_ring_of_one_corner_is_refused():
    with pytest.raises(GeometryError):
        Polygon.from_rings([[[0.0, 0.0], [0.0, 0.0], [0.0, 0.0]]])


def test_three_corners_on_one_line_enclose_nothing():
    with pytest.raises(GeometryError) as refusal:
        Polygon.from_rings([[[0.0, 0.0], [1.0, 1.0], [2.0, 2.0], [0.0, 0.0]]])

    assert "exterior" in str(refusal.value)
    assert "no area" in str(refusal.value)


def test_a_vertical_line_of_corners_encloses_nothing_either():
    with pytest.raises(GeometryError):
        Polygon.from_rings([[[0.0, 0.0], [0.0, 1.0], [0.0, 2.0], [0.0, 0.5]]])


def test_a_refused_hole_names_its_role():
    with pytest.raises(GeometryError) as collapsed:
        Polygon.from_rings([UNIT, [[0.1, 0.1], [0.2, 0.2], [0.1, 0.1]]])

    assert "hole" in str(collapsed.value)

    with pytest.raises(GeometryError) as collinear:
        Polygon.from_rings([UNIT, [[0.1, 0.1], [0.2, 0.2], [0.3, 0.3]]])

    assert "hole" in str(collinear.value)
    assert "no area" in str(collinear.value)


def test_a_degenerate_ring_fails_the_load_of_a_feature():
    with pytest.raises(GeometryError):
        Zone.from_geojson(_feature([[[0.0, 0.0], [1.0, 1.0], [2.0, 2.0], [0.0, 0.0]]]))

    assert Zone.from_geojson(_feature([UNIT])).polygons[0].area == pytest.approx(1.0)


def test_a_thin_triangle_is_still_a_zone():
    sliver = Polygon.from_rings(
        [[[0.0, 0.0], [1.0, 0.0], [0.5, 0.0005], [0.0, 0.0]]]
    )

    assert sliver.area == pytest.approx(0.00025)
    assert point_in_polygon(sliver, (0.5, 0.0001))
    assert not point_in_polygon(sliver, (0.5, 0.001))


def test_a_triangle_a_few_metres_across_is_still_a_zone():
    block = Polygon.from_rings(
        [[[13.4, 52.5], [13.40001, 52.5], [13.4, 52.50001], [13.4, 52.5]]]
    )

    assert block.area == pytest.approx(5e-11)
    assert point_in_polygon(block, (13.400002, 52.500002))


def test_a_tiny_hole_is_still_cut_out():
    lakeside = Polygon.from_rings(
        [UNIT, [[0.5, 0.5], [0.50001, 0.5], [0.5, 0.50001], [0.5, 0.5]]]
    )

    assert lakeside.area == pytest.approx(1.0 - 5e-11)
    assert point_in_polygon(lakeside, (0.25, 0.25))
    assert not point_in_polygon(lakeside, (0.500002, 0.500002))
