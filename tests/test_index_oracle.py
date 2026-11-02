"""The grid index must answer exactly what a linear scan answers.

A lookup narrows the catalogue twice before it measures a single ring: a
position outside the indexed envelope is refused outright, and the rest are
tested only against the polygons bucketed into their grid cell. Both short-cuts
fail quietly -- a dropped bucket looks exactly like a hole in coverage -- and
hand-picked probes are bad at catching that. So a seeded catalogue of concave
rings, lakes and islands is checked against an oracle instead: at every probed
position ``zones_containing`` must list the zones whose polygons pass
``point_in_polygon``, in declaration order, and ``covers`` must agree with
both. The probes include lattices that land exactly on cell edges, the borders
and vertices of every ring, and positions a hair outside the envelope.
"""

from __future__ import annotations

import random
from math import inf, nextafter

import pytest

from delivery_zones import (
    Point,
    Zone,
    ZoneIndex,
    point_in_polygon,
    zones_envelope,
)

SEED = 20260825
SEEDS = (SEED, 7, 104729)

# Fractions of the envelope that fall on the edges of any uniform grid up to
# eight columns, whichever split the index chose for this catalogue.
CELL_DIVISORS = range(1, 9)


def _rect(min_lon, min_lat, max_lon, max_lat):
    return [
        [min_lon, min_lat],
        [max_lon, min_lat],
        [max_lon, max_lat],
        [min_lon, max_lat],
        [min_lon, min_lat],
    ]


def _notch(lon, lat, width, height):
    """A U opening north: two arms over a solid base."""
    left = lon + width / 3.0
    right = lon + 2.0 * width / 3.0
    waist = lat + height / 2.0
    north = lat + height
    return "Polygon", [
        [
            [lon, lat],
            [lon + width, lat],
            [lon + width, north],
            [right, north],
            [right, waist],
            [left, waist],
            [left, north],
            [lon, north],
            [lon, lat],
        ]
    ]


def _plus(lon, lat, width, height):
    """A cross, concave at all four inner corners."""
    left = lon + width / 3.0
    right = lon + 2.0 * width / 3.0
    low = lat + height / 3.0
    high = lat + 2.0 * height / 3.0
    east = lon + width
    north = lat + height
    return "Polygon", [
        [
            [left, lat],
            [right, lat],
            [right, low],
            [east, low],
            [east, high],
            [right, high],
            [right, north],
            [left, north],
            [left, high],
            [lon, high],
            [lon, low],
            [left, low],
            [left, lat],
        ]
    ]


def _lake(lon, lat, width, height):
    """A rectangle with a lake cut out of the middle."""
    return "Polygon", [
        _rect(lon, lat, lon + width, lat + height),
        _rect(
            lon + width / 4.0,
            lat + height / 4.0,
            lon + 3.0 * width / 4.0,
            lat + 3.0 * height / 4.0,
        ),
    ]


def _notch_with_a_lake(lon, lat, width, height):
    """A U whose base has a lake in it."""
    _, rings = _notch(lon, lat, width, height)
    return "Polygon", [
        rings[0],
        _rect(
            lon + width / 3.0,
            lat + height / 8.0,
            lon + 2.0 * width / 3.0,
            lat + 3.0 * height / 8.0,
        ),
    ]


def _island_in_a_lake(lon, lat, width, height):
    """A lake inside a zone, with an island served again inside the lake."""
    return "MultiPolygon", [
        [
            _rect(lon, lat, lon + width, lat + height),
            _rect(
                lon + width / 4.0,
                lat + height / 4.0,
                lon + 3.0 * width / 4.0,
                lat + 3.0 * height / 4.0,
            ),
        ],
        [
            _rect(
                lon + 2.0 * width / 5.0,
                lat + 2.0 * height / 5.0,
                lon + 3.0 * width / 5.0,
                lat + 3.0 * height / 5.0,
            )
        ],
    ]


SHAPES = (_notch, _lake, _plus, _notch_with_a_lake, _island_in_a_lake)


def _zone(zone_id, kind, coordinates, *, priority=0):
    return Zone.from_geojson(
        {
            "type": "Feature",
            "id": zone_id,
            "geometry": {"type": kind, "coordinates": coordinates},
            "properties": {
                "store_id": f"store-{zone_id}",
                "fee_tier": "standard",
                "priority": priority,
            },
        }
    )


def _catalogue(seed=SEED, count=9):
    """A city hub, a horseshoe, jittered shapes that overlap, and an outlier.

    The outlier stretches the envelope far past the cluster, so the grid is
    coarse where the zones are dense and the strip between them is empty.
    """
    rng = random.Random(seed)
    zones = [
        _zone("hub", "Polygon", [_rect(0.0, 0.0, 3.0, 3.0)], priority=1),
        _zone("horseshoe", *_notch(0.0, 0.0, 3.0, 3.0), priority=2),
    ]
    for position in range(count):
        lon = round((position % 3) * 0.8 + rng.uniform(0.0, 0.25), 4)
        lat = round((position // 3) * 0.8 + rng.uniform(0.0, 0.25), 4)
        width = round(rng.uniform(0.5, 1.3), 4)
        height = round(rng.uniform(0.5, 1.3), 4)
        kind, coordinates = SHAPES[position % len(SHAPES)](lon, lat, width, height)
        zones.append(
            _zone(f"zone-{position}", kind, coordinates, priority=position % 3)
        )
    zones.append(_zone("far", "Polygon", [_rect(9.0, 1.0, 9.6, 1.6)]))
    return tuple(zones)


def _scan(zones, point):
    return [
        zone.zone_id
        for zone in zones
        if any(point_in_polygon(polygon, point) for polygon in zone.polygons)
    ]


def _agrees(index, point):
    expected = _scan(index.zones, point)
    found = [zone.zone_id for zone in index.zones_containing(point)]
    assert found == expected, f"at {point} the index said {found}, the scan {expected}"
    assert index.covers(point) is bool(expected), f"covers disagrees at {point}"
    return found


def _span(low, high, steps):
    reach = high - low
    return tuple(low + reach * step / steps for step in range(steps + 1))


def _fractions(low, high):
    reach = high - low
    values = {low, high}
    for divisor in CELL_DIVISORS:
        values.update(low + reach * step / divisor for step in range(divisor + 1))
    return tuple(sorted(values))


def _neighbours(value):
    return (nextafter(value, -inf), value, nextafter(value, inf))


@pytest.mark.parametrize("seed", SEEDS)
def test_every_lattice_position_answers_like_a_linear_scan(seed):
    index = ZoneIndex(_catalogue(seed))
    envelope = zones_envelope(index.zones)

    findings = [
        _agrees(index, Point(lon, lat))
        for lon in _span(envelope.min_lon, envelope.max_lon, 24)
        for lat in _span(envelope.min_lat, envelope.max_lat, 24)
    ]

    assert any(findings), "the lattice never landed inside a zone"
    assert not all(findings), "the lattice never landed outside every zone"


def test_positions_on_a_cell_edge_keep_their_zones():
    index = ZoneIndex(_catalogue())
    envelope = zones_envelope(index.zones)

    for lon in _fractions(envelope.min_lon, envelope.max_lon):
        for lat in _fractions(envelope.min_lat, envelope.max_lat):
            _agrees(index, Point(lon, lat))


def test_the_border_of_every_ring_agrees_with_the_scan():
    index = ZoneIndex(_catalogue())

    for zone in index.zones:
        for polygon in zone.polygons:
            box = polygon.bbox
            lons = (box.min_lon, (box.min_lon + box.max_lon) / 2.0, box.max_lon)
            lats = (box.min_lat, (box.min_lat + box.max_lat) / 2.0, box.max_lat)
            for lon in lons:
                for lat in lats:
                    for shifted_lon in _neighbours(lon):
                        for shifted_lat in _neighbours(lat):
                            _agrees(index, Point(shifted_lon, shifted_lat))
            for ring in (polygon.exterior, *polygon.holes):
                for vertex in ring:
                    for lon, lat in (
                        (vertex.lon, vertex.lat),
                        (nextafter(vertex.lon, -inf), nextafter(vertex.lat, -inf)),
                        (nextafter(vertex.lon, inf), nextafter(vertex.lat, inf)),
                    ):
                        _agrees(index, Point(lon, lat))


def test_the_envelope_short_cut_answers_like_the_scan():
    index = ZoneIndex(_catalogue())
    envelope = zones_envelope(index.zones)

    for lon in _neighbours(envelope.min_lon) + _neighbours(envelope.max_lon):
        for lat in _neighbours(envelope.min_lat) + _neighbours(envelope.max_lat):
            _agrees(index, Point(lon, lat))

    for probe in (
        (envelope.min_lon - 1.0, envelope.min_lat - 1.0),
        (envelope.max_lon + 1.0, envelope.max_lat + 1.0),
        (envelope.min_lon - 1.0, (envelope.min_lat + envelope.max_lat) / 2.0),
        ((envelope.min_lon + envelope.max_lon) / 2.0, envelope.max_lat + 1.0),
        (-179.0, -89.0),
        (179.0, 89.0),
    ):
        assert _agrees(index, Point(*probe)) == []


def test_the_catalogue_overlaps_itself_and_carries_holes():
    index = ZoneIndex(_catalogue())

    assert len(_agrees(index, Point(1.5, 0.5))) >= 2
    assert any(polygon.holes for zone in index.zones for polygon in zone.polygons)
    assert sum(len(zone.polygons) for zone in index.zones) > len(index)


def test_an_empty_catalogue_and_a_single_zone_agree_too():
    empty = ZoneIndex([])
    for probe in ((0.0, 0.0), (1.0, 2.0), (-12.5, 31.0)):
        assert _agrees(empty, Point(*probe)) == []

    lone = ZoneIndex([_zone("lake", *_lake(0.0, 0.0, 1.0, 1.0))])
    for lon in _span(-0.2, 1.2, 15):
        for lat in _span(-0.2, 1.2, 15):
            _agrees(lone, Point(lon, lat))
