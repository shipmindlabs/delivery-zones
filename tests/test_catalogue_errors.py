"""What a catalogue is refused for, and how the refusal reads.

A feature that dropped out of a load quietly would be indistinguishable from a
hole in coverage, so an incomplete or contradictory entry raises instead and
names what is wrong. These tests walk the refusals from both ends: the
properties a zone cannot do without, the rings and positions geometry will not
read, the windows that describe no time at all -- and the looser forms that are
accepted on purpose.
"""

from __future__ import annotations

from datetime import datetime, time

import pytest

from delivery_zones import (
    BoundingBox,
    GeometryError,
    Point,
    Polygon,
    Zone,
    ZoneError,
    ZoneIndex,
    polygons_from_geojson,
    zones_from_geojson,
)

SQUARE = [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0], [0.0, 0.0]]
GEOMETRY = {"type": "Polygon", "coordinates": [SQUARE]}
REQUIRED = {"store_id": "store-1", "fee_tier": "standard"}
MONDAY_MORNING = datetime(2026, 8, 24, 9, 30)


def _feature(**overrides):
    feature = {
        "type": "Feature",
        "id": "downtown",
        "geometry": GEOMETRY,
        "properties": dict(REQUIRED),
    }
    feature.update(overrides)
    return feature


def _with(**properties):
    return _feature(properties={**REQUIRED, **properties})


def test_a_feature_missing_a_required_property_names_it():
    with pytest.raises(ZoneError) as refusal:
        Zone.from_geojson(_feature(properties={"fee_tier": "standard"}))

    assert "store_id" in str(refusal.value)

    with pytest.raises(ZoneError) as both:
        Zone.from_geojson(_feature(properties={}))

    assert "store_id" in str(both.value)
    assert "fee_tier" in str(both.value)

    for properties in (None, {"store_id": "store-1"}, {"fee_tier": "standard"}):
        with pytest.raises(ZoneError):
            Zone.from_geojson(_feature(properties=properties))


def test_identity_falls_back_to_the_feature_id_and_no_further():
    assert Zone.from_geojson(_feature()).zone_id == "downtown"
    assert Zone.from_geojson(_with(zone_id="explicit")).zone_id == "explicit"

    with pytest.raises(ZoneError):
        Zone.from_geojson(
            {"type": "Feature", "geometry": GEOMETRY, "properties": dict(REQUIRED)}
        )

    for blank in ("", "   ", 42):
        with pytest.raises(ZoneError):
            Zone.from_geojson(_with(zone_id=blank))


def test_a_store_and_a_fee_tier_have_to_be_names():
    for properties in (
        {"store_id": "", "fee_tier": "standard"},
        {"store_id": "store-1", "fee_tier": "   "},
        {"store_id": 7, "fee_tier": "standard"},
        {"store_id": "store-1", "fee_tier": None},
    ):
        with pytest.raises(ZoneError):
            Zone.from_geojson(_feature(properties=properties))


def test_a_document_that_is_not_a_feature_is_refused():
    with pytest.raises(ZoneError):
        Zone.from_geojson(_feature(type="FeatureCollection"))

    with pytest.raises(ZoneError):
        Zone.from_geojson([("type", "Feature")])

    with pytest.raises(ZoneError):
        Zone.from_geojson(_feature(geometry=None))

    with pytest.raises(ZoneError):
        Zone.from_geojson(_feature(properties=["store_id"]))


def test_a_priority_that_is_not_an_integer_is_refused():
    assert Zone.from_geojson(_feature()).priority == 0
    assert Zone.from_geojson(_with(priority=-5)).priority == -5

    for value in ("10", 1.5, True, None):
        with pytest.raises(ZoneError):
            Zone.from_geojson(_with(priority=value))


def test_a_store_location_off_the_globe_is_refused():
    assert Zone.from_geojson(_feature()).store_location is None
    assert Zone.from_geojson(_with(store_location=[13.4, 52.5, 34.0])).store_location == (
        Point(13.4, 52.5)
    )

    for value in ([181.0, 52.5], [13.4, 91.0], "13.4,52.5", [13.4], {"lon": 13.4}):
        with pytest.raises(GeometryError):
            Zone.from_geojson(_with(store_location=value))


def test_service_hours_that_describe_no_time_are_refused():
    for hours in (
        [],
        {},
        {"weekday": "mon", "opens": "09:00", "closes": "17:00"},
        "mon 09:00-17:00",
        [{"weekday": "mon", "opens": "09:00", "closes": "09:00"}],
        [["mon", "09:00", "17:00"]],
    ):
        with pytest.raises(ZoneError):
            Zone.from_geojson(_with(service_hours=hours))


def test_a_window_names_what_it_is_missing():
    with pytest.raises(ZoneError) as refusal:
        Zone.from_geojson(_with(service_hours=[{"weekday": "mon", "opens": "09:00"}]))

    assert "closes" in str(refusal.value)


def test_a_weekday_or_a_clock_that_reads_as_nothing_is_refused():
    for window in (
        {"weekday": "moonday", "opens": "09:00", "closes": "17:00"},
        {"weekday": 7, "opens": "09:00", "closes": "17:00"},
        {"weekday": -1, "opens": "09:00", "closes": "17:00"},
        {"weekday": True, "opens": "09:00", "closes": "17:00"},
        {"weekday": "mon", "opens": "9am", "closes": "17:00"},
        {"weekday": "mon", "opens": "09:00", "closes": 1700},
    ):
        with pytest.raises(ZoneError):
            Zone.from_geojson(_with(service_hours=[window]))


def test_the_looser_forms_a_window_accepts():
    zone = Zone.from_geojson(
        _with(
            service_hours=[
                {"weekday": " Monday ", "opens": time(9, 0), "closes": "17:00"},
                {"weekday": 6, "opens": "10:00", "closes": "14:00"},
            ]
        )
    )

    assert [window.weekday for window in zone.service_hours.windows] == [0, 6]
    assert zone.is_open_at(MONDAY_MORNING)


def test_a_timezone_with_no_hours_to_apply_to_is_never_read():
    zone = Zone.from_geojson(_with(timezone="Mars/Olympus"))

    assert zone.service_hours is None
    assert zone.is_open_at(datetime(2026, 8, 25, 3, 0))


def test_a_ring_that_is_not_a_ring_is_refused():
    with pytest.raises(GeometryError):
        Polygon.from_rings([])

    with pytest.raises(GeometryError):
        Polygon.from_rings("0,0 1,0 1,1")

    with pytest.raises(GeometryError):
        Polygon.from_rings([[[0.0, 0.0], [1.0, 0.0]]])

    with pytest.raises(GeometryError):
        Polygon.from_rings([[[0.0, 0.0], [0.0, 0.0], [0.0, 0.0]]])

    with pytest.raises(GeometryError) as hole:
        Polygon.from_rings([SQUARE, [[0.1, 0.1], [0.2, 0.1]]])

    assert "hole" in str(hole.value)


def test_a_geometry_the_library_does_not_read_is_refused():
    for geometry in (
        {"type": "LineString", "coordinates": SQUARE},
        {"type": "Polygon"},
        {"type": "MultiPolygon", "coordinates": []},
        {"type": "MultiPolygon", "coordinates": "two polygons"},
        [("type", "Polygon")],
    ):
        with pytest.raises(GeometryError):
            polygons_from_geojson(geometry)


def test_a_short_ring_fails_the_zone_it_belongs_to():
    with pytest.raises(GeometryError):
        Zone.from_geojson(
            _feature(
                geometry={"type": "Polygon", "coordinates": [[[0.0, 0.0], [1.0, 0.0]]]}
            )
        )


def test_a_position_must_be_two_numbers_on_the_globe():
    assert Point.from_coordinates([13.4, 52.5, 34.0]) == Point(13.4, 52.5)
    assert Point.from_coordinates((13, 52)) == Point(13.0, 52.0)

    for value in (
        "13.4,52.5",
        [13.4],
        {"lon": 13.4, "lat": 52.5},
        [13.4, None],
        [True, 52.5],
        ["13.4", "52.5"],
    ):
        with pytest.raises(GeometryError):
            Point.from_coordinates(value)

    with pytest.raises(GeometryError):
        Point(0.0, 91.0)


def test_an_envelope_needs_at_least_one_position():
    with pytest.raises(GeometryError):
        BoundingBox.around([])


def test_one_bad_feature_fails_the_whole_catalogue():
    document = {
        "type": "FeatureCollection",
        "features": [_feature(), _feature(id="broken", properties={"store_id": "s"})],
    }

    with pytest.raises(ZoneError):
        zones_from_geojson(document)

    with pytest.raises(ZoneError):
        ZoneIndex.from_geojson(document)


def test_a_document_that_is_not_a_catalogue_is_refused():
    for document in (
        {"type": "Point", "coordinates": [0.0, 0.0]},
        {"type": "FeatureCollection"},
        {"type": "FeatureCollection", "features": {"downtown": _feature()}},
        [_feature()],
    ):
        with pytest.raises(ZoneError):
            zones_from_geojson(document)


def test_a_catalogue_of_one_feature_and_a_catalogue_of_none():
    lone = ZoneIndex.from_geojson(_feature())

    assert [zone.zone_id for zone in lone.zones] == ["downtown"]
    assert lone.covers((0.5, 0.5))
    assert repr(lone) == "<ZoneIndex zones=1 polygons=1>"

    empty = ZoneIndex.from_geojson({"type": "FeatureCollection", "features": []})

    assert empty.zones == ()
    assert len(empty) == 0
    assert not empty.covers((0.5, 0.5))
