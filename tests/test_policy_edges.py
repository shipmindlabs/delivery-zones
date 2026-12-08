"""Policies as plain callables: what they refuse, and what they do with nothing.

A policy is the slot a business rule drops into, so its edges are the ones a
caller meets first: a tie-break that is not one, an empty list of matches, a
measure that prefers larger values, and a stage handing on something other
than a tuple. These tests pin those down away from any index.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from delivery_zones import (
    AmbiguousCoverage,
    TieBreak,
    Zone,
    all_matches,
    by_priority,
    by_smallest_area,
    open_at,
    ranked_by,
    then,
    zone_area,
)

UNIT = (0.0, 0.0, 1.0, 1.0)
MONDAY_MORNING = datetime(2026, 8, 24, 10, 0)


def _ring(min_lon, min_lat, max_lon, max_lat):
    return [
        [min_lon, min_lat],
        [max_lon, min_lat],
        [max_lon, max_lat],
        [min_lon, max_lat],
        [min_lon, min_lat],
    ]


def _properties(zone_id, priority):
    return {
        "store_id": f"store-{zone_id}",
        "fee_tier": "standard",
        "priority": priority,
    }


def _zone(zone_id, box=UNIT, *, priority=0):
    return Zone.from_geojson(
        {
            "type": "Feature",
            "id": zone_id,
            "geometry": {"type": "Polygon", "coordinates": [_ring(*box)]},
            "properties": _properties(zone_id, priority),
        }
    )


def _islands(zone_id, *boxes):
    return Zone.from_geojson(
        {
            "type": "Feature",
            "id": zone_id,
            "geometry": {
                "type": "MultiPolygon",
                "coordinates": [[_ring(*box)] for box in boxes],
            },
            "properties": _properties(zone_id, 0),
        }
    )


def test_a_ranking_needs_a_real_tie_break():
    for tie_break in (None, "first", 0, TieBreak):
        with pytest.raises(TypeError):
            ranked_by(zone_area, tie_break)

        with pytest.raises(TypeError):
            by_priority(tie_break)

        with pytest.raises(TypeError):
            by_smallest_area(tie_break)


def test_an_ambiguity_names_the_zones_that_rank_equally():
    west = _zone("west", priority=5)
    east = _zone("east", (0.5, 0.0, 1.5, 1.0), priority=5)

    with pytest.raises(AmbiguousCoverage) as refusal:
        by_priority(TieBreak.RAISE)([west, east])

    assert isinstance(refusal.value, LookupError)
    assert refusal.value.zones == (west, east)
    assert "west" in str(refusal.value)
    assert "east" in str(refusal.value)


def test_a_policy_handed_nothing_elects_nothing_and_measures_nothing():
    measured = []

    def measure(zone):
        measured.append(zone)
        return 0.0

    policies = (
        all_matches,
        by_priority(TieBreak.RAISE),
        by_smallest_area(TieBreak.ALL),
        open_at(MONDAY_MORNING),
        ranked_by(measure, TieBreak.RAISE),
        then(open_at(MONDAY_MORNING), by_priority(TieBreak.RAISE)),
    )

    for policy in policies:
        assert policy(()) == ()

    assert measured == []


def test_a_tie_break_decides_only_between_the_leaders():
    zones = [
        _zone("hub", priority=5),
        _zone("ring", priority=5),
        _zone("far", priority=1),
    ]

    assert [zone.zone_id for zone in by_priority(TieBreak.ALL)(zones)] == [
        "hub",
        "ring",
    ]
    assert [zone.zone_id for zone in by_priority(TieBreak.FIRST)(zones)] == ["hub"]

    with pytest.raises(AmbiguousCoverage) as refusal:
        by_priority(TieBreak.RAISE)(zones)

    assert [zone.zone_id for zone in refusal.value.zones] == ["hub", "ring"]


def test_a_lone_match_is_never_a_tie():
    for tie_break in TieBreak:
        chosen = by_priority(tie_break)([_zone("hub", priority=5)])

        assert [zone.zone_id for zone in chosen] == ["hub"]


def test_a_measure_that_prefers_larger_values_negates_itself():
    zones = [_zone("quiet", priority=1), _zone("busy", priority=9)]

    lowest = ranked_by(lambda zone: float(zone.priority), TieBreak.FIRST)
    highest = ranked_by(lambda zone: float(-zone.priority), TieBreak.FIRST)

    assert [zone.zone_id for zone in lowest(zones)] == ["quiet"]
    assert highest(zones) == by_priority(TieBreak.FIRST)(zones)


def test_zone_area_adds_up_the_polygons_a_zone_is_made_of():
    single = _zone("single")
    islands = _islands("islands", (0.0, 0.0, 1.0, 1.0), (2.0, 0.0, 3.0, 1.0))

    assert zone_area(single) == pytest.approx(1.0)
    assert zone_area(islands) == pytest.approx(2.0)

    chosen = by_smallest_area(TieBreak.RAISE)([islands, single])

    assert [zone.zone_id for zone in chosen] == ["single"]


def test_a_stage_may_hand_on_any_sequence_and_the_chain_returns_a_tuple():
    zones = [_zone("hub"), _zone("ring")]

    chosen = then(lambda matched: list(reversed(matched)), all_matches)(zones)

    assert isinstance(chosen, tuple)
    assert [zone.zone_id for zone in chosen] == ["ring", "hub"]


def test_a_chain_runs_every_stage_even_once_nothing_is_left():
    seen = []

    def spy(matched):
        seen.append(tuple(matched))
        return tuple(matched)

    assert then(lambda matched: (), spy)([_zone("hub")]) == ()
    assert seen == [()]


def test_a_chain_checks_its_stages_before_it_is_ever_called():
    with pytest.raises(TypeError):
        then(all_matches, None)

    with pytest.raises(TypeError):
        then(42)
