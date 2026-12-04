from decimal import Decimal

from django.test import SimpleTestCase

from routing.services.fuel_planner import UnreachableRoute, plan_fuel_stops
from routing.services.geo import CorridorStation

from .helpers import station_record

R, MPG = 500, 10


def stations(*specs):
    """specs: (mile, price[, opis_id]) -> CorridorStation list sorted like the corridor search."""
    result = []
    for n, spec in enumerate(specs, start=1):
        mile, price = spec[0], spec[1]
        opis_id = spec[2] if len(spec) > 2 else n
        result.append(CorridorStation(
            record=station_record(opis_id, 35.0, -100.0, price=price),
            mile=float(mile),
            off_route=0.0,
        ))
    result.sort(key=lambda c: (c.mile, c.record.price, c.record.opis_id))
    return result


def summary(plan):
    return [(s.station.mile, round(s.gallons, 6), s.station.record.opis_id) for s in plan.stops]


def cost(plan):
    return sum(Decimal(repr(round(s.gallons, 6))) * s.station.record.price for s in plan.stops)


class PlanFuelStopsTests(SimpleTestCase):
    def test_s1_short_route_needs_no_stop(self):
        plan = plan_fuel_stops(300.0, stations((100, '3.00')), R, MPG)
        self.assertEqual(plan.stops, [])
        self.assertAlmostEqual(plan.remaining_gallons, 20.0)

    def test_s2_two_equal_price_stops(self):
        plan = plan_fuel_stops(1200.0, stations((400, '3.00'), (800, '3.00')), R, MPG)
        self.assertEqual(summary(plan), [(400.0, 40.0, 1), (800.0, 30.0, 2)])
        self.assertEqual(cost(plan), Decimal('210.00'))
        self.assertAlmostEqual(plan.remaining_gallons, 0.0)

    def test_s3_partial_purchase_before_cheaper_station(self):
        plan = plan_fuel_stops(900.0, stations((300, '4.00'), (600, '3.00')), R, MPG)
        self.assertEqual(summary(plan), [(300.0, 10.0, 1), (600.0, 30.0, 2)])
        self.assertEqual(cost(plan), Decimal('130.00'))

    def test_s4_skips_to_cheapest_in_range(self):
        plan = plan_fuel_stops(
            1000.0, stations((450, '3.50'), (480, '3.20'), (700, '3.80')), R, MPG,
        )
        self.assertEqual(summary(plan), [(480.0, 48.0, 2), (700.0, 2.0, 3)])
        self.assertEqual(cost(plan), Decimal('161.20'))

    def test_s5_unreachable_gap(self):
        with self.assertRaises(UnreachableRoute) as ctx:
            plan_fuel_stops(1200.0, stations((400, '3.00'), (950, '3.00')), R, MPG)
        self.assertEqual(ctx.exception.at_mile, 400.0)
        self.assertEqual(ctx.exception.next_station_mile, 950.0)

    def test_s5_unreachable_without_stations(self):
        with self.assertRaises(UnreachableRoute) as ctx:
            plan_fuel_stops(600.0, [], R, MPG)
        self.assertEqual(ctx.exception.at_mile, 0.0)
        self.assertIsNone(ctx.exception.next_station_mile)

    def test_s6_same_mile_picks_cheaper(self):
        plan = plan_fuel_stops(800.0, stations((400, '3.10', 1), (400, '3.00', 2)), R, MPG)
        self.assertEqual([s.station.record.opis_id for s in plan.stops], [2])
        self.assertAlmostEqual(plan.stops[0].gallons, 30.0)

    def test_s6_same_mile_same_price_picks_smaller_opis_id(self):
        plan = plan_fuel_stops(800.0, stations((400, '3.00', 9), (400, '3.00', 4)), R, MPG)
        self.assertEqual([s.station.record.opis_id for s in plan.stops], [4])

    def test_s6_fill_branch_tie_picks_farthest(self):
        plan = plan_fuel_stops(900.0, stations((200, '3.00', 1), (400, '3.00', 2)), R, MPG)
        self.assertEqual(summary(plan), [(400.0, 40.0, 2)])

    def test_s7_exact_range_needs_no_stop(self):
        plan = plan_fuel_stops(500.0, stations((250, '3.00')), R, MPG)
        self.assertEqual(plan.stops, [])
        self.assertAlmostEqual(plan.remaining_gallons, 0.0)
        plan = plan_fuel_stops(500.0 + 1e-7, [], R, MPG)
        self.assertEqual(plan.stops, [])

    def test_purchased_fuel_is_not_wasted(self):
        plan = plan_fuel_stops(
            1700.0,
            stations((300, '3.90'), (450, '3.10'), (700, '3.60'), (900, '2.90'), (1300, '3.30')),
            R, MPG,
        )
        bought = sum(s.gallons for s in plan.stops)
        self.assertAlmostEqual(bought + 50.0 - plan.remaining_gallons, 170.0)
        self.assertAlmostEqual(plan.remaining_gallons, 0.0)
