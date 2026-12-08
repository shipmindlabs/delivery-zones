"""Dispatch at its edges: what it refuses to decide, and the line it writes.

A dispatch answers in one of four ways, and three of them are refusals a bare
lookup collapses into the same empty tuple. These tests walk the sides of that
record: the address forms it accepts, the moment it keeps for the log, the
steps that run before the caller's rule is consulted at all, and the tie it
hands back rather than turning into an outcome.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from delivery_zones import (
    AmbiguousCoverage,
    Dispatch,
    DispatchOutcome,
    GeometryError,
    Point,
    TieBreak,
    Zone,
    ZoneIndex,
    all_matches,
    by_priority,
    dispatch,
)

ADDRESS = (0.5, 0.5)
UNIT = (0.0, 0.0, 1.0, 1.0)
INNER = (0.2, 0.2, 0.8, 0.8)
MONDAY_MORNING = datetime(2026, 8, 24, 10, 0)
MONDAY_EVENING = datetime(2026, 8, 24, 20, 0)
MORNINGS = [{"weekday": "mon", "opens": "09:00", "closes": "12:00"}]
EVENINGS = [{"weekday": "mon", "opens": "18:00", "closes": "23:00"}]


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


def test_an_address_arrives_in_any_accepted_form():
    index = ZoneIndex([_zone("hub", UNIT)])

    for address in ((0.5, 0.5), [0.5, 0.5], Point(0.5, 0.5), (0.5, 0.5, 34.0)):
        decision = dispatch(index, address, policy=all_matches)
        assert decision.address == Point(0.5, 0.5)
        assert decision.outcome is DispatchOutcome.SERVED

    with pytest.raises(GeometryError):
        dispatch(index, "0.5,0.5", policy=all_matches)


def test_the_policy_is_checked_before_the_address_is_read():
    index = ZoneIndex([_zone("hub", UNIT)])

    with pytest.raises(TypeError):
        dispatch(index, "0.5,0.5", policy=None)


def test_only_a_served_address_is_truthy():
    index = ZoneIndex([_zone("evening", UNIT, hours=EVENINGS)])

    served = dispatch(index, ADDRESS, policy=all_matches)
    uncovered = dispatch(index, (5.0, 5.0), policy=all_matches)
    closed = dispatch(index, ADDRESS, policy=all_matches, moment=MONDAY_MORNING)
    declined = dispatch(index, ADDRESS, policy=lambda zones: ())

    assert served
    assert not uncovered
    assert not closed
    assert not declined
    assert [record.outcome for record in (served, uncovered, closed, declined)] == [
        DispatchOutcome.SERVED,
        DispatchOutcome.UNCOVERED,
        DispatchOutcome.CLOSED,
        DispatchOutcome.DECLINED,
    ]


def test_the_moment_is_kept_whatever_the_outcome():
    index = ZoneIndex([_zone("evening", UNIT, hours=EVENINGS)])

    uncovered = dispatch(index, (5.0, 5.0), policy=all_matches, moment=MONDAY_MORNING)
    closed = dispatch(index, ADDRESS, policy=all_matches, moment=MONDAY_MORNING)
    declined = dispatch(
        index, ADDRESS, policy=lambda zones: (), moment=MONDAY_EVENING
    )

    assert uncovered.moment == MONDAY_MORNING
    assert closed.moment == MONDAY_MORNING
    assert declined.moment == MONDAY_EVENING
    assert declined.outcome is DispatchOutcome.DECLINED


def test_neither_an_uncovered_nor_a_closed_address_reaches_the_policy():
    index = ZoneIndex([_zone("evening", UNIT, hours=EVENINGS)])

    def boom(zones):
        raise AssertionError(f"the policy must not be consulted, saw {zones!r}")

    assert dispatch(index, (5.0, 5.0), policy=boom).outcome is DispatchOutcome.UNCOVERED
    assert (
        dispatch(index, ADDRESS, policy=boom, moment=MONDAY_MORNING).outcome
        is DispatchOutcome.CLOSED
    )


def test_the_policy_sees_only_the_zones_the_moment_left():
    index = ZoneIndex(
        [_zone("hub", UNIT, hours=EVENINGS), _zone("ring", INNER, hours=MORNINGS)]
    )
    seen = []

    def spy(zones):
        seen.append(tuple(zone.zone_id for zone in zones))
        return tuple(zones)[:1]

    filtered = dispatch(index, ADDRESS, policy=spy, moment=MONDAY_MORNING)
    unfiltered = dispatch(index, ADDRESS, policy=spy)

    assert seen == [("ring",), ("hub", "ring")]
    assert filtered.zone.zone_id == "ring"
    assert unfiltered.zone.zone_id == "hub"
    assert [zone.zone_id for zone in filtered.considered] == ["hub", "ring"]


def test_a_tie_the_moment_settles_is_no_longer_a_tie():
    index = ZoneIndex(
        [
            _zone("hub", UNIT, priority=5, hours=EVENINGS),
            _zone("ring", INNER, priority=5, hours=MORNINGS),
        ]
    )
    refuses_ties = by_priority(TieBreak.RAISE)

    with pytest.raises(AmbiguousCoverage):
        dispatch(index, ADDRESS, policy=refuses_ties)

    decision = dispatch(index, ADDRESS, policy=refuses_ties, moment=MONDAY_MORNING)

    assert decision.zone.zone_id == "ring"


def test_the_first_zone_a_policy_returns_takes_the_order():
    index = ZoneIndex(
        [_zone("hub", UNIT, priority=5), _zone("ring", INNER, priority=5)]
    )

    kept = dispatch(index, ADDRESS, policy=by_priority(TieBreak.ALL))
    backwards = dispatch(index, ADDRESS, policy=lambda zones: tuple(reversed(zones)))

    assert kept.zone.zone_id == "hub"
    assert backwards.zone.zone_id == "ring"
    assert [zone.zone_id for zone in kept.considered] == ["hub", "ring"]


def test_the_served_line_carries_the_store_the_tier_and_the_distance():
    index = ZoneIndex([_zone("hub", UNIT, store=(0.4, 0.5))])

    decision = dispatch(index, ADDRESS, policy=all_matches)
    line = decision.describe()

    assert "store-hub serves" in line
    assert "'hub'" in line
    assert "'standard'" in line
    assert f"{decision.hint.distance_m:.0f} m away" in line


def test_a_served_zone_without_a_store_reports_no_distance():
    index = ZoneIndex([_zone("hub", UNIT)])

    def boom(store, address, metres):
        raise AssertionError("there is no store to estimate a ride from")

    decision = dispatch(index, ADDRESS, policy=all_matches, travel_time=boom)

    assert decision
    assert decision.hint is None
    assert "m away" not in decision.describe()


def test_the_hook_is_called_once_for_the_elected_store():
    index = ZoneIndex(
        [
            _zone("hub", UNIT, store=(0.9, 0.5), priority=1),
            _zone("ring", INNER, store=(0.45, 0.5), priority=9),
        ]
    )
    seen = []

    def hook(store, address, metres):
        seen.append((store, address, metres))
        return metres / 4.0

    decision = dispatch(
        index, ADDRESS, policy=by_priority(TieBreak.FIRST), travel_time=hook
    )

    assert [store for store, _, _ in seen] == [Point(0.45, 0.5)]
    assert seen[0][1] == Point(0.5, 0.5)
    assert decision.hint.travel_time_s == pytest.approx(
        decision.hint.distance_m / 4.0
    )


def test_a_refusal_names_the_zones_it_considered():
    index = ZoneIndex(
        [_zone("hub", UNIT, hours=EVENINGS), _zone("ring", INNER, hours=EVENINGS)]
    )

    closed = dispatch(index, ADDRESS, policy=all_matches, moment=MONDAY_MORNING)
    declined = dispatch(index, ADDRESS, policy=lambda zones: ())

    assert "2 zone(s) cover" in closed.describe()
    assert "none accepts orders" in closed.describe()
    assert MONDAY_MORNING.isoformat() in closed.describe()
    assert "hub, ring" in closed.describe()

    assert "2 zone(s) cover" in declined.describe()
    assert "policy elected none" in declined.describe()
    assert "hub, ring" in declined.describe()


def test_an_uncovered_address_is_written_out_in_full():
    index = ZoneIndex([_zone("hub", UNIT)])

    decision = dispatch(index, (5.25, -1.5), policy=all_matches)

    assert decision.describe() == "no zone covers (5.250000, -1.500000)"
    assert decision.considered == ()


def test_an_empty_catalogue_covers_nobody():
    decision = dispatch(ZoneIndex([]), ADDRESS, policy=all_matches)

    assert decision.outcome is DispatchOutcome.UNCOVERED
    assert decision.considered == ()


def test_a_record_without_a_zone_answers_nothing_about_the_store():
    record = Dispatch(Point(0.0, 0.0), DispatchOutcome.DECLINED, ())

    assert not record
    assert record.store_id is None
    assert record.fee_tier is None
    assert record.moment is None
    assert "0 zone(s) cover" in record.describe()
