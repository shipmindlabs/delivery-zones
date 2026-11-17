"""What a scan refuses, and what its lattice does at the edges.

A scan is a budgeted sweep, so the numbers it is handed decide whether it
answers at all: a spacing that is not a positive number of degrees, an inverted
area or a lattice past the sample limit are refused instead of being rounded
into something plausible. These tests pin the refusals down, together with the
degenerate lattices at the other end -- an area with no extent, a spacing wider
than the area -- and which errors an ambiguity scan keeps for itself.
"""

from __future__ import annotations

import pytest

from delivery_zones import (
    BoundingBox,
    CoverageError,
    CoverageGap,
    DistanceError,
    GeometryError,
    Point,
    TieBreak,
    Zone,
    ZoneIndex,
    all_matches,
    by_nearest_store,
    by_priority,
    scan_ambiguity,
    scan_coverage,
    uncovered_points,
    zones_envelope,
)

UNIT = (0.0, 0.0, 1.0, 1.0)
SQUARE_AREA = BoundingBox(0.0, 0.0, 1.0, 1.0)


def _ring(min_lon, min_lat, max_lon, max_lat):
    return [
        [min_lon, min_lat],
        [max_lon, min_lat],
        [max_lon, max_lat],
        [min_lon, max_lat],
        [min_lon, min_lat],
    ]


def _zone(zone_id, box):
    return Zone.from_geojson(
        {
            "type": "Feature",
            "id": zone_id,
            "geometry": {"type": "Polygon", "coordinates": [_ring(*box)]},
            "properties": {"store_id": f"store-{zone_id}", "fee_tier": "standard"},
        }
    )


def _index(*boxes):
    return ZoneIndex(
        [_zone(f"zone-{number}", box) for number, box in enumerate(boxes or (UNIT,))]
    )


def test_a_spacing_that_is_not_a_positive_number_of_degrees_is_refused():
    index = _index()

    for spacing in (-0.1, 0.0, float("nan"), float("inf"), True, "0.1", None):
        with pytest.raises(CoverageError):
            scan_coverage(index, spacing=spacing)

    with pytest.raises(CoverageError):
        scan_ambiguity(index, all_matches, spacing=0.0)


def test_an_inverted_area_is_refused_by_both_scans():
    index = _index()

    with pytest.raises(CoverageError):
        scan_coverage(index, spacing=0.1, area=BoundingBox(1.0, 0.0, 0.0, 1.0))

    with pytest.raises(CoverageError):
        scan_ambiguity(index, all_matches, spacing=0.1, area=BoundingBox(0.0, 1.0, 1.0, 0.0))


def test_degenerate_lattices_still_take_one_sample():
    index = _index()

    spot = scan_coverage(index, spacing=0.1, area=BoundingBox(0.5, 0.5, 0.5, 0.5))
    assert spot.samples == 1
    assert spot.is_complete
    assert spot.covered_fraction == 1.0

    coarse = scan_coverage(index, spacing=5.0, area=SQUARE_AREA)
    assert coarse.samples == 1
    assert coarse.is_complete, coarse.describe()


def test_the_sample_budget_is_a_limit_not_a_target():
    index = _index()

    report = scan_coverage(index, spacing=0.5, area=SQUARE_AREA, max_samples=9)
    assert report.samples == 9

    with pytest.raises(CoverageError) as refusal:
        scan_coverage(index, spacing=0.5, area=SQUARE_AREA, max_samples=8)

    assert "9" in str(refusal.value)
    assert "8" in str(refusal.value)


def test_the_report_keeps_the_area_and_spacing_it_was_given():
    area = BoundingBox(0.1, 0.1, 0.9, 0.9)

    report = scan_coverage(_index(), spacing=0.2, area=area)

    assert report.area == area
    assert report.spacing == 0.2
    assert isinstance(scan_coverage(_index(), spacing=1, area=area).spacing, float)


def test_an_empty_catalogue_cannot_bound_itself():
    with pytest.raises(CoverageError):
        zones_envelope([])

    empty = ZoneIndex([])

    with pytest.raises(CoverageError):
        scan_ambiguity(empty, by_priority(TieBreak.RAISE), spacing=0.5)

    report = scan_ambiguity(
        empty, by_priority(TieBreak.RAISE), spacing=0.5, area=SQUARE_AREA
    )
    assert report.samples == 9
    assert report.is_decided
    assert "9" in report.describe()


def test_a_gap_needs_at_least_one_position():
    with pytest.raises(CoverageError):
        CoverageGap(())

    single = CoverageGap((Point(1.0, 2.0),))

    assert single.size == 1
    assert single.representative == Point(1.0, 2.0)
    assert single.bbox == BoundingBox(1.0, 2.0, 1.0, 2.0)


def test_the_largest_gap_is_reported_first():
    index = _index((0.0, 0.0, 1.0, 1.0), (1.4, 0.0, 3.0, 1.0))

    report = scan_coverage(index, spacing=0.2, area=BoundingBox(0.1, 0.1, 3.9, 0.9))

    assert report.samples == 100
    assert [gap.size for gap in report.gaps] == [25, 10]
    assert report.uncovered == 35
    assert report.covered == 65
    assert report.gaps[0].bbox.min_lon > report.gaps[1].bbox.max_lon
    assert "35 of 100" in report.describe()
    assert not index.covers(report.gaps[1].representative)


def test_a_list_of_addresses_is_answered_as_it_arrives():
    index = _index()

    assert uncovered_points(index, []) == ()
    assert uncovered_points(index, [(0.5, 0.5)]) == ()
    assert uncovered_points(index, [(5.0, 5.0), (5.0, 5.0)]) == (
        Point(5.0, 5.0),
        Point(5.0, 5.0),
    )

    with pytest.raises(GeometryError):
        uncovered_points(index, [(0.5, 0.5), "somewhere"])


def test_a_policy_that_elects_nobody_is_not_a_tie():
    report = scan_ambiguity(
        _index(), lambda zones: (), spacing=0.5, area=BoundingBox(0.1, 0.1, 0.9, 0.9)
    )

    assert report.is_decided
    assert report.ambiguous == 0
    assert report.zone_ids == ()


def test_an_error_that_is_not_a_tie_travels_on_to_the_caller():
    index = _index()

    with pytest.raises(DistanceError):
        scan_ambiguity(
            index,
            by_nearest_store((0.5, 0.5), TieBreak.RAISE),
            spacing=0.5,
            area=BoundingBox(0.1, 0.1, 0.9, 0.9),
        )
