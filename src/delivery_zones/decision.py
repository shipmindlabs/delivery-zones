"""Who serves an address, and which step ran out when nobody does.

A lookup narrowed by a policy answers with a tuple of zones, and an empty one
means several different things: the address lies outside every ring, or the
only zone reaching it is shut, or the caller's own rule elected nobody. A
dispatch keeps those apart. It collects the zones covering the address, applies
the moment before any ranking -- a closed hub must not win on priority -- hands
the survivors to the policy and records where the candidates ran out, together
with the distance hint for the zone that won.

The rule itself stays the caller's: the policy is a required argument, and a
tie it refuses to settle travels on as :class:`AmbiguousCoverage` rather than
becoming an outcome.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from .distance import ServiceHint, TravelTime, haversine_metres
from .geometry import Point
from .lookup import ZoneIndex
from .resolution import ZonePolicy, all_matches
from .zones import Zone

__all__ = ["Dispatch", "DispatchOutcome", "dispatch"]


def _as_point(value: Point | Sequence[float]) -> Point:
    return value if isinstance(value, Point) else Point.from_coordinates(value)


class DispatchOutcome(Enum):
    """Served, or the step at which the candidates ran out."""

    SERVED = "served"
    UNCOVERED = "uncovered"
    CLOSED = "closed"
    DECLINED = "declined"


@dataclass(frozen=True, slots=True)
class Dispatch:
    """The answer for one address: who takes the order, or why nobody does.

    ``considered`` holds every zone covering the address whatever the outcome,
    which is what a refusal needs to be explained. ``hint`` carries the
    distance to the elected store and is ``None`` for a zone that declares no
    ``store_location``. The record is truthy only when an address is served.
    """

    address: Point
    outcome: DispatchOutcome
    considered: tuple[Zone, ...]
    zone: Zone | None = None
    hint: ServiceHint | None = None
    moment: datetime | None = None

    def __bool__(self) -> bool:
        return self.outcome is DispatchOutcome.SERVED

    @property
    def store_id(self) -> str | None:
        return None if self.zone is None else self.zone.store_id

    @property
    def fee_tier(self) -> str | None:
        return None if self.zone is None else self.zone.fee_tier

    def describe(self) -> str:
        """A single line for a log entry or a failing assertion."""
        where = f"({self.address.lon:.6f}, {self.address.lat:.6f})"
        if self.zone is not None:
            distance = (
                "" if self.hint is None else f", {self.hint.distance_m:.0f} m away"
            )
            return (
                f"{self.zone.store_id} serves {where} from zone "
                f"{self.zone.zone_id!r} at fee tier {self.zone.fee_tier!r}{distance}"
            )
        if self.outcome is DispatchOutcome.UNCOVERED:
            return f"no zone covers {where}"
        names = ", ".join(zone.zone_id for zone in self.considered)
        if self.outcome is DispatchOutcome.CLOSED:
            when = "" if self.moment is None else f" at {self.moment.isoformat()}"
            return (
                f"{len(self.considered)} zone(s) cover {where} but none accepts "
                f"orders{when}: {names}"
            )
        return (
            f"{len(self.considered)} zone(s) cover {where} but the policy elected "
            f"none of them: {names}"
        )


def dispatch(
    index: ZoneIndex,
    address: Point | Sequence[float],
    *,
    policy: ZonePolicy,
    moment: datetime | None = None,
    travel_time: TravelTime | None = None,
) -> Dispatch:
    """Decide who serves *address*, or report which step left nothing.

    *policy* elects the winner and is required, because picking one is a
    business rule. A *moment* filters the covering zones by their service hours
    before *policy* ranks them, so a zone that is shut cannot win and then be
    discarded; without a moment the hours are not consulted at all. The elected
    zone's distance hint is built when it declares a ``store_location``, and
    *travel_time* is handed to it as in :func:`service_hints`.
    """
    if not callable(policy):
        raise TypeError(f"policy must be a policy callable, got {policy!r}")
    target = _as_point(address)
    covering = tuple(index.zones_containing(target, policy=all_matches))
    if not covering:
        return Dispatch(target, DispatchOutcome.UNCOVERED, (), moment=moment)

    candidates = covering
    if moment is not None:
        candidates = tuple(zone for zone in covering if zone.is_open_at(moment))
        if not candidates:
            return Dispatch(target, DispatchOutcome.CLOSED, covering, moment=moment)

    chosen = tuple(policy(candidates))
    if not chosen:
        return Dispatch(target, DispatchOutcome.DECLINED, covering, moment=moment)

    return Dispatch(
        target,
        DispatchOutcome.SERVED,
        covering,
        zone=chosen[0],
        hint=_hint(chosen[0], target, travel_time),
        moment=moment,
    )


def _hint(
    zone: Zone, address: Point, travel_time: TravelTime | None
) -> ServiceHint | None:
    store = zone.store_location
    if store is None:
        return None
    metres = haversine_metres(store, address)
    return ServiceHint(
        zone=zone,
        store=store,
        distance_m=metres,
        travel_time_s=(
            None if travel_time is None else float(travel_time(store, address, metres))
        ),
    )
