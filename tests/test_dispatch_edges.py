"""Dispatch hints at their edges: what cannot be measured, and who ranks what.

The happy path of a hint is a store, a distance and maybe a ride. These tests
walk the sides of it: positions the globe does not have, a catalogue entry with
no store to measure from, a policy that decides before the measuring happens,
and the arithmetic at the two extremes -- the antipodal pair that pushes the
haversine term to one, and an address standing on the store's doorstep.
"""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import datetime
from math import pi

import pytest

from delivery_zones import (
    DistanceError,
    GeometryError,
    Point,
    ServiceHint,
    TieBreak,
    Zone,
    ZoneIndex,
    all_matches,
    by_nearest_store,
    by_priority,
    constant_speed,
    distance_to_store,
    haversine_metres,
    nearest_store,
    open_at,
    service_hints,
    serving_store,
)
from delivery_zones.distance import EARTH_RADIUS_M

ADDRESS = (0.5, 0.5)
MONDAY_MORNING = datetime(2026, 8, 24, 10, 0)
EVENINGS = [{"weekday": "mon", "opens": "18:00", "closes": "23:00"}]


def _ring(min_lon, min_lat, max_lon, max_lat):
    return [
        [min_lon, min_lat],
        [max_lon, min_lat],
        [max_lon, max_lat],
        [min_lon, max_lat],
        [min_lon, min_lat],
    ]


def _zone(zone_id, box, *, store=None, priority=0, hours=None):
    properties = {
        "store_id": f"store-{zone_id}",
        "fee_tier": "standard",
        "priority": priority,
    }
    if store is not None:
        properties["store_location"] = list(store)
    if hours is not None:
        properties["service_hours"] = hours
    return Zone.from_geojson(
        {
            "type": "Feature",
            "id": zone_id,
            "geometry": {"type": "Polygon", "coordinates": [_ring(*box)]},
            "properties": properties,
        }
    )


def _overlapping_stores():
    return ZoneIndex(
        [
            _zone("hub", (0.0, 0.0, 1.0, 1.0), store=(0.9, 0.5), priority=1),
            _zone("ring", (0.2, 0.2, 0.8, 0.8), store=(0.45, 0.5), priority=9),
        ]
    )


def test_an_antipodal_pair_is_half_the_way_round():
    assert haversine_metres((0.0, 0.0), (180.0, 0.0)) == pytest.approx(
        pi * EARTH_RADIUS_M
    )
    assert haversine_metres((0.0, 90.0), (0.0, -90.0)) == pytest.approx(
        pi * EARTH_RADIUS_M
    )


def test_a_degree_of_longitude_halves_at_sixty_degrees_north():
    equator = haversine_metres((0.0, 0.0), (1.0, 0.0))
    northern = haversine_metres((0.0, 60.0), (1.0, 60.0))

    assert northern / equator == pytest.approx(0.5, rel=1e-4)


def test_a_position_off_the_globe_is_refused_before_it_is_measured():
    with pytest.raises(GeometryError):
        haversine_metres((181.0, 0.0), (0.0, 0.0))

    with pytest.raises(GeometryError):
        haversine_metres(Point(0.0, 0.0), "13.4,52.5")


def test_a_store_and_an_address_may_arrive_in_any_accepted_form():
    zone = _zone("downtown", (0.0, 0.0, 1.0, 1.0), store=(0.4, 0.5))

    assert serving_store(zone) is zone.store_location
    assert distance_to_store(zone, Point(0.4, 0.5)) == 0.0
    assert distance_to_store(zone, [0.4, 0.5]) == 0.0
    assert distance_to_store(zone, (0.4, 0.5, 34.0)) == 0.0
    assert haversine_metres((13, 52), (13, 53)) == pytest.approx(111195.0, abs=100.0)


def test_a_zone_without_a_store_names_itself_in_the_refusal():
    zone = _zone("mystery", (0.0, 0.0, 1.0, 1.0))

    with pytest.raises(DistanceError) as refusal:
        serving_store(zone)

    assert "mystery" in str(refusal.value)
    assert "store_location" in str(refusal.value)

    with pytest.raises(DistanceError):
        distance_to_store(zone, ADDRESS)


def test_a_policy_that_drops_the_unmeasurable_zone_keeps_the_hints():
    index = ZoneIndex(
        [
            _zone("hub", (0.0, 0.0, 1.0, 1.0), store=(0.4, 0.5), priority=5),
            _zone("mystery", (0.2, 0.2, 0.8, 0.8), priority=1),
        ]
    )

    with pytest.raises(DistanceError):
        service_hints(index, ADDRESS)

    hints = service_hints(index, ADDRESS, policy=by_priority(TieBreak.FIRST))

    assert [hint.zone.zone_id for hint in hints] == ["hub"]
    assert nearest_store(index, ADDRESS, policy=by_priority(TieBreak.FIRST)) == hints[0]


def test_hints_follow_the_policy_order_not_the_distance():
    index = _overlapping_stores()

    hints = service_hints(index, ADDRESS, policy=all_matches)

    assert [hint.zone.zone_id for hint in hints] == ["hub", "ring"]
    assert hints[0].distance_m > hints[1].distance_m

    reversed_hints = service_hints(
        index, ADDRESS, policy=lambda zones: tuple(reversed(zones))
    )

    assert [hint.zone.zone_id for hint in reversed_hints] == ["ring", "hub"]


def test_an_address_on_the_doorstep_is_zero_metres_and_zero_seconds():
    index = ZoneIndex([_zone("hub", (0.0, 0.0, 1.0, 1.0), store=(0.4, 0.5))])

    hint = service_hints(index, (0.4, 0.5), travel_time=constant_speed(20.0))[0]

    assert hint.distance_m == 0.0
    assert hint.travel_time_s == 0.0


def test_whatever_the_hook_returns_is_read_as_seconds():
    index = ZoneIndex([_zone("hub", (0.0, 0.0, 1.0, 1.0), store=(0.4, 0.5))])

    hint = service_hints(index, ADDRESS, travel_time=lambda store, address, metres: 42)[0]

    assert hint.travel_time_s == 42.0
    assert isinstance(hint.travel_time_s, float)


def test_nearest_store_ranks_on_distance_not_on_the_hook():
    index = _overlapping_stores()

    def backwards(store, address, metres):
        return 1_000_000.0 - metres

    hint = nearest_store(index, ADDRESS, travel_time=backwards)

    assert hint is not None
    assert hint.zone.zone_id == "ring"
    assert hint.travel_time_s > backwards(None, None, 0.0) - 1_000_000.0

    hints = service_hints(index, ADDRESS, travel_time=backwards)
    assert hints[0].travel_time_s < hints[1].travel_time_s


def test_a_policy_that_closes_every_zone_leaves_no_nearest_store():
    index = ZoneIndex(
        [_zone("evening", (0.0, 0.0, 1.0, 1.0), store=(0.4, 0.5), hours=EVENINGS)]
    )
    policy = open_at(MONDAY_MORNING)

    assert index.covers(ADDRESS)
    assert service_hints(index, ADDRESS, policy=policy) == ()
    assert nearest_store(index, ADDRESS, policy=policy) is None


def test_a_tie_on_distance_is_kept_or_narrowed_by_the_tie_break():
    index = ZoneIndex(
        [
            _zone("north", (0.0, 0.0, 1.0, 1.0), store=(0.4, 0.5)),
            _zone("south", (0.2, 0.2, 0.8, 0.8), store=(0.4, 0.5)),
        ]
    )

    kept = index.zones_containing(ADDRESS, policy=by_nearest_store(ADDRESS, TieBreak.ALL))
    assert [zone.zone_id for zone in kept] == ["north", "south"]

    first = index.zones_containing(
        ADDRESS, policy=by_nearest_store(ADDRESS, TieBreak.FIRST)
    )
    assert [zone.zone_id for zone in first] == ["north"]


def test_the_ranking_address_is_the_one_the_policy_was_built_with():
    index = _overlapping_stores()

    chosen = index.zones_containing(
        ADDRESS, policy=by_nearest_store((0.95, 0.5), TieBreak.FIRST)
    )

    assert [zone.zone_id for zone in chosen] == ["hub"]


def test_a_ranking_on_distance_refuses_an_unmeasurable_catalogue():
    index = ZoneIndex(
        [
            _zone("hub", (0.0, 0.0, 1.0, 1.0), store=(0.4, 0.5)),
            _zone("mystery", (0.2, 0.2, 0.8, 0.8)),
        ]
    )

    with pytest.raises(DistanceError):
        index.zones_containing(ADDRESS, policy=by_nearest_store(ADDRESS, TieBreak.FIRST))


def test_a_ranking_on_distance_leaves_an_uncovered_address_alone():
    index = ZoneIndex([_zone("mystery", (0.0, 0.0, 1.0, 1.0))])

    assert (
        index.zones_containing(
            (5.0, 5.0), policy=by_nearest_store((5.0, 5.0), TieBreak.RAISE)
        )
        == ()
    )


def test_an_impossible_speed_or_detour_is_refused():
    for speed in (0.0, -5.0, True, "30", None):
        with pytest.raises(DistanceError):
            constant_speed(speed)

    for detour in (0.0, 0.999, True, "1.5", None):
        with pytest.raises(DistanceError):
            constant_speed(30.0, detour=detour)

    estimate = constant_speed(30, detour=1)

    assert estimate(Point(0.0, 0.0), Point(0.0, 0.0), 1000.0) == pytest.approx(120.0)


def test_a_hint_cannot_be_edited_after_the_fact():
    index = ZoneIndex([_zone("hub", (0.0, 0.0, 1.0, 1.0), store=(0.4, 0.5))])

    hint = service_hints(index, ADDRESS)[0]

    assert isinstance(hint, ServiceHint)
    with pytest.raises(FrozenInstanceError):
        hint.distance_m = 0.0
