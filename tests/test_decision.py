"""Dispatch: one answer per address, and a reason when there is none.

A lookup that elects nobody reads the same whether the address lies outside
every ring, is served only by a store that is shut, or was discarded by the
caller's own rule. These tests pin the three refusals apart, and hold the order
of the stages: the moment filters before the ranking, so a closed hub does not
win on priority and then vanish.
"""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import datetime

import pytest

from delivery_zones import (
    AmbiguousCoverage,
    DispatchOutcome,
    Point,
    TieBreak,
    Zone,
    ZoneIndex,
    all_matches,
    by_priority,
    constant_speed,
    dispatch,
)

ADDRESS = (0.5, 0.5)
MONDAY_MORNING = datetime(2026, 8, 24, 10, 0)
MONDAY_EVENING = datetime(2026, 8, 24, 22, 0)
MORNINGS = [{"weekday": "mon", "opens": "09:00", "closes": "12:00"}]
EVENINGS = [{"weekday": "mon", "opens": "18:00", "closes": "23:00"}]
HIGHEST_PRIORITY = by_priority(TieBreak.FIRST)


def _ring(min_lon, min_lat, max_lon, max_lat):
    return [
        [min_lon, min_lat],
        [max_lon, min_lat],
        [max_lon, max_lat],
        [min_lon, max_lat],
        [min_lon, min_lat],
    ]


def _zone(zone_id, box, *, priority=0, hours=None, store=None):
    properties = {
        "store_id": f"store-{zone_id}",
        "fee_tier": "standard",
        "priority": priority,
    }
    if hours is not None:
        properties["service_hours"] = hours
    if store is not None:
        properties["store_location"] = list(store)
    return Zone.from_geojson(
        {
            "type": "Feature",
            "id": zone_id,
            "geometry": {"type": "Polygon", "coordinates": [_ring(*box)]},
            "properties": properties,
        }
    )


def test_a_covered_address_is_served_by_the_elected_zone():
    index = ZoneIndex(
        [
            _zone("hub", (0.0, 0.0, 1.0, 1.0), priority=1, store=(0.9, 0.5)),
            _zone("ring", (0.2, 0.2, 0.8, 0.8), priority=9, store=(0.45, 0.5)),
        ]
    )

    decision = dispatch(index, ADDRESS, policy=HIGHEST_PRIORITY)

    assert decision
    assert decision.outcome is DispatchOutcome.SERVED
    assert decision.address == Point(0.5, 0.5)
    assert decision.zone.zone_id == "ring"
    assert decision.store_id == "store-ring"
    assert decision.fee_tier == "standard"
    assert [zone.zone_id for zone in decision.considered] == ["hub", "ring"]
    assert decision.hint is not None
    assert decision.hint.store == Point(0.45, 0.5)
    assert decision.hint.distance_m > 0.0
    assert decision.hint.travel_time_s is None
    assert "store-ring" in decision.describe()


def test_an_address_outside_every_ring_is_uncovered():
    index = ZoneIndex([_zone("hub", (0.0, 0.0, 1.0, 1.0), store=(0.4, 0.5))])

    decision = dispatch(index, (5.0, 5.0), policy=HIGHEST_PRIORITY)

    assert not decision
    assert decision.outcome is DispatchOutcome.UNCOVERED
    assert decision.considered == ()
    assert decision.zone is None
    assert decision.hint is None
    assert decision.store_id is None
    assert decision.fee_tier is None
    assert "no zone covers" in decision.describe()


def test_a_shut_store_is_closed_rather_than_uncovered():
    index = ZoneIndex([_zone("evening", (0.0, 0.0, 1.0, 1.0), hours=EVENINGS)])

    decision = dispatch(
        index, ADDRESS, policy=HIGHEST_PRIORITY, moment=MONDAY_MORNING
    )

    assert index.covers(ADDRESS)
    assert not decision
    assert decision.outcome is DispatchOutcome.CLOSED
    assert [zone.zone_id for zone in decision.considered] == ["evening"]
    assert decision.zone is None
    assert decision.moment == MONDAY_MORNING
    assert "evening" in decision.describe()


def test_without_a_moment_the_hours_are_not_consulted():
    index = ZoneIndex([_zone("evening", (0.0, 0.0, 1.0, 1.0), hours=EVENINGS)])

    decision = dispatch(index, ADDRESS, policy=HIGHEST_PRIORITY)

    assert decision.outcome is DispatchOutcome.SERVED
    assert decision.moment is None


def test_the_moment_filters_before_the_ranking():
    index = ZoneIndex(
        [
            _zone("hub", (0.0, 0.0, 1.0, 1.0), priority=10, hours=EVENINGS),
            _zone("ring", (0.2, 0.2, 0.8, 0.8), priority=1, hours=MORNINGS),
        ]
    )

    morning = dispatch(
        index, ADDRESS, policy=HIGHEST_PRIORITY, moment=MONDAY_MORNING
    )
    evening = dispatch(
        index, ADDRESS, policy=HIGHEST_PRIORITY, moment=MONDAY_EVENING
    )

    assert morning.zone.zone_id == "ring"
    assert evening.zone.zone_id == "hub"
    assert [zone.zone_id for zone in morning.considered] == ["hub", "ring"]


def test_a_rule_that_elects_nobody_declines():
    index = ZoneIndex([_zone("hub", (0.0, 0.0, 1.0, 1.0))])

    decision = dispatch(index, ADDRESS, policy=lambda zones: ())

    assert not decision
    assert decision.outcome is DispatchOutcome.DECLINED
    assert [zone.zone_id for zone in decision.considered] == ["hub"]
    assert "policy" in decision.describe()


def test_a_zone_without_a_store_position_is_served_without_a_hint():
    index = ZoneIndex([_zone("hub", (0.0, 0.0, 1.0, 1.0))])

    decision = dispatch(
        index, ADDRESS, policy=all_matches, travel_time=constant_speed(20.0)
    )

    assert decision
    assert decision.hint is None
    assert "serves" in decision.describe()


def test_the_travel_time_hook_reaches_the_hint():
    index = ZoneIndex([_zone("hub", (0.0, 0.0, 1.0, 1.0), store=(0.4, 0.5))])

    decision = dispatch(index, [0.5, 0.5], policy=all_matches, travel_time=constant_speed(36.0))

    assert decision.hint is not None
    assert decision.hint.travel_time_s == pytest.approx(decision.hint.distance_m / 10.0)


def test_an_undecidable_catalogue_raises_instead_of_reporting_an_outcome():
    index = ZoneIndex(
        [
            _zone("west", (0.0, 0.0, 1.0, 1.0), priority=5),
            _zone("east", (0.2, 0.2, 0.8, 0.8), priority=5),
        ]
    )

    with pytest.raises(AmbiguousCoverage):
        dispatch(index, ADDRESS, policy=by_priority(TieBreak.RAISE))


def test_a_dispatch_needs_a_policy_and_keeps_its_answer():
    index = ZoneIndex([_zone("hub", (0.0, 0.0, 1.0, 1.0))])

    with pytest.raises(TypeError):
        dispatch(index, ADDRESS, policy="highest priority wins")

    decision = dispatch(index, ADDRESS, policy=all_matches)

    with pytest.raises(FrozenInstanceError):
        decision.outcome = DispatchOutcome.UNCOVERED
