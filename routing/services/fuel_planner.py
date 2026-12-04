"""Greedy cheapest-fuel planner along a route.

Plain Python on purpose: the candidate list is small (hundreds) and the
algorithm is inherently sequential.
"""

from dataclasses import dataclass, field
from decimal import Decimal

EPS = 1e-6  # miles
MIN_PURCHASE_GALLONS = 1e-9


@dataclass(frozen=True)
class PlannedStop:
    station: object  # CorridorStation
    gallons: float


@dataclass(frozen=True)
class FuelPlan:
    stops: list = field(default_factory=list)
    remaining_gallons: float = 0.0


class UnreachableRoute(Exception):
    """No station within range before running out of fuel."""

    def __init__(self, at_mile, next_station_mile):
        super().__init__(
            f'Cannot continue from mile {at_mile:.1f}: no fuel station within range.'
        )
        self.at_mile = at_mile
        self.next_station_mile = next_station_mile


def plan_fuel_stops(total_miles, stations, range_miles, mpg):
    """Choose purchases minimising fuel cost.

    ``stations`` are corridor stations sorted by ``(mile, price, opis_id)``;
    each has ``.mile`` and ``.record.price`` / ``.record.opis_id``. The tank
    starts full (free); the start is modelled as a virtual node with price 0.
    """
    capacity = range_miles / mpg
    pos = 0.0
    fuel = capacity
    price = Decimal(0)
    current = -1  # index of the current station; -1 is the virtual start
    stops = []

    def buy(gallons):
        if current >= 0 and gallons > MIN_PURCHASE_GALLONS:
            stops.append(PlannedStop(station=stations[current], gallons=gallons))

    n = len(stations)
    while True:
        in_range = []
        for j in range(current + 1, n):
            if stations[j].mile - pos > range_miles + EPS:
                break
            in_range.append(j)

        cheaper = next((j for j in in_range if stations[j].record.price < price), None)

        if total_miles - pos <= range_miles + EPS and cheaper is None:
            needed = max(0.0, (total_miles - pos) / mpg - fuel)
            buy(needed)
            fuel = fuel + needed - (total_miles - pos) / mpg
            return FuelPlan(stops=stops, remaining_gallons=max(0.0, fuel))

        if cheaper is not None:
            target = stations[cheaper]
            leg = (target.mile - pos) / mpg
            needed = max(0.0, leg - fuel)
            buy(needed)
            fuel = fuel + needed - leg
            pos, price, current = target.mile, target.record.price, cheaper
            continue

        if not in_range:
            next_mile = stations[current + 1].mile if current + 1 < n else None
            raise UnreachableRoute(at_mile=pos, next_station_mile=next_mile)

        buy(capacity - fuel)
        best = min(
            in_range,
            key=lambda j: (stations[j].record.price, -stations[j].mile, stations[j].record.opis_id),
        )
        target = stations[best]
        fuel = capacity - (target.mile - pos) / mpg
        pos, price, current = target.mile, target.record.price, best
