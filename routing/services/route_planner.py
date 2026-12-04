"""Route + fuel plan orchestration and response building."""

import time
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings

from routing.fuel_import import PRICE_QUANTUM
from routing.services.fuel_planner import plan_fuel_stops
from routing.services.geo import find_corridor_stations
from routing.services.osrm import fetch_route
from routing.services.stations import get_station_index

METERS_PER_MILE = 1609.344
GALLON_QUANTUM = Decimal('0.001')
MONEY_QUANTUM = Decimal('0.01')


def round_gallons(value):
    return Decimal(repr(max(0.0, float(value)))).quantize(GALLON_QUANTUM, ROUND_HALF_UP)


def round_money(value):
    return value.quantize(MONEY_QUANTUM, ROUND_HALF_UP)


def _number(value):
    """Plain int for whole numbers, float otherwise (never a numpy type)."""
    value = float(value)
    return int(value) if value.is_integer() else value


def plan_route(start, finish):
    """Plan a route with fuel stops between two :class:`ResolvedLocation` objects.

    Raises ``RoutingError`` subclasses and ``UnreachableRoute``.
    """
    range_miles = settings.ROUTE_VEHICLE_RANGE_MILES
    mpg = settings.ROUTE_MILES_PER_GALLON
    corridor_miles = settings.ROUTE_CORRIDOR_MILES

    routing_started = time.perf_counter()
    route = fetch_route((start.lat, start.lon), (finish.lat, finish.lon))
    planning_started = time.perf_counter()

    total_miles = route.distance_m / METERS_PER_MILE
    index = get_station_index()
    corridor = find_corridor_stations(route.coordinates, total_miles, index, corridor_miles)
    plan = plan_fuel_stops(total_miles, corridor, range_miles, mpg)

    fuel_stops = []
    total_gallons = Decimal('0.000')
    total_cost = Decimal('0.00')
    for sequence, stop in enumerate(plan.stops, start=1):
        record = stop.station.record
        price = Decimal(record.price).quantize(PRICE_QUANTUM)
        gallons = round_gallons(stop.gallons)
        cost = round_money(gallons * price)
        total_gallons += gallons
        total_cost += cost
        fuel_stops.append({
            'sequence': sequence,
            'opis_id': int(record.opis_id),
            'name': record.name,
            'address': record.address,
            'city': record.city,
            'state': record.state,
            'latitude': float(record.lat),
            'longitude': float(record.lon),
            'price_per_gallon': str(price),
            'mile_marker': round(float(stop.station.mile), 1),
            'distance_from_route_miles': round(float(stop.station.off_route), 2),
            'gallons_purchased': str(gallons),
            'cost': str(cost),
        })

    distance_miles = round(float(total_miles), 1)
    duration_seconds = float(route.duration_s)
    response = {
        'start': start.as_dict(),
        'finish': finish.as_dict(),
        'route': {
            'type': 'Feature',
            'geometry': {'type': 'LineString', 'coordinates': route.coordinates},
            'properties': {
                'distance_miles': distance_miles,
                'duration_seconds': duration_seconds,
                'provider': 'osrm',
            },
        },
        'fuel_stops': fuel_stops,
        'summary': {
            'total_distance_miles': distance_miles,
            'total_duration_seconds': duration_seconds,
            'fuel_stop_count': len(fuel_stops),
            'total_gallons_purchased': str(total_gallons),
            'total_fuel_cost': str(total_cost),
            'fuel_remaining_at_finish_gallons': str(round_gallons(plan.remaining_gallons)),
            'corridor_station_count': len(corridor),
        },
        'assumptions': {
            'vehicle_range_miles': _number(range_miles),
            'miles_per_gallon': _number(mpg),
            'tank_capacity_gallons': _number(range_miles / mpg),
            'start_tank': 'full, not included in total_fuel_cost',
            'corridor_miles': _number(corridor_miles),
            'station_coordinates': 'approximate (city centroid)',
        },
        'meta': {
            'routing_provider': 'osrm',
            'routing_api_calls': 1,
            'timings_ms': {},
        },
    }
    finished = time.perf_counter()
    response['meta']['timings_ms'] = {
        'routing': round((planning_started - routing_started) * 1000.0, 1),
        'planning': round((finished - planning_started) * 1000.0, 1),
    }
    return response
