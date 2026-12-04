import time
from unittest import mock

import numpy as np
from django.test import SimpleTestCase

from routing.services import geo
from routing.services.fuel_planner import plan_fuel_stops
from routing.services.geo import (
    MILES_PER_DEGREE,
    cumulative_miles,
    find_corridor_stations,
    haversine_miles,
    resample_polyline,
    route_arrays,
)
from routing.services.stations import StationIndex

from .helpers import linear_geometry, station_record

LAT0 = 35.0


def route_miles(coords):
    lat, lon = route_arrays(coords)
    return float(cumulative_miles(lat, lon)[-1])


def east_west_route():
    return linear_geometry((-100.0, LAT0), (-98.0, LAT0), 400)


class HaversineTests(SimpleTestCase):
    def test_one_degree_latitude(self):
        self.assertAlmostEqual(haversine_miles(35.0, -100.0, 36.0, -100.0), 69.09, delta=0.1)
        self.assertIsInstance(haversine_miles(35.0, -100.0, 36.0, -100.0), float)

    def test_arrays(self):
        result = haversine_miles(np.array([0.0, 10.0]), np.zeros(2), np.array([1.0, 10.0]), np.zeros(2))
        self.assertEqual(result.shape, (2,))
        self.assertAlmostEqual(result[0], 69.09, delta=0.1)
        self.assertEqual(result[1], 0.0)


class PolylineTests(SimpleTestCase):
    def test_route_arrays_drops_consecutive_duplicates(self):
        lat, lon = route_arrays([[-100.0, 35.0], [-100.0, 35.0], [-99.0, 35.0], [-99.0, 35.0], [-98.0, 35.0]])
        self.assertEqual(lat.tolist(), [35.0, 35.0, 35.0])
        self.assertEqual(lon.tolist(), [-100.0, -99.0, -98.0])

    def test_cumulative_miles_scaled_to_osrm_distance(self):
        lat, lon = route_arrays(east_west_route())
        cum = cumulative_miles(lat, lon, total_miles=150.0)
        self.assertEqual(cum[0], 0.0)
        self.assertAlmostEqual(cum[-1], 150.0, places=9)
        self.assertTrue(np.all(np.diff(cum) > 0))

    def test_resample_keeps_endpoints_and_spacing(self):
        lat, lon = route_arrays(east_west_route())
        cum = cumulative_miles(lat, lon)
        s, s_lat, s_lon = resample_polyline(lat, lon, cum)
        self.assertEqual(s[0], 0.0)
        self.assertAlmostEqual(s[-1], cum[-1], places=9)
        self.assertLessEqual(float(np.max(np.diff(s))), 0.5 + 1e-9)
        self.assertAlmostEqual(s_lon[0], -100.0)
        self.assertAlmostEqual(s_lon[-1], -98.0)
        self.assertAlmostEqual(s_lat[-1], LAT0)

    def test_resample_densifies_long_straight_segment(self):
        lat = np.array([35.0, 35.0 + 100.0 / MILES_PER_DEGREE])
        lon = np.array([-100.0, -100.0])
        cum = cumulative_miles(lat, lon)
        self.assertAlmostEqual(cum[-1], 100.0, places=6)
        s, s_lat, _ = resample_polyline(lat, lon, cum)
        self.assertEqual(len(s), 201)
        self.assertAlmostEqual(s_lat[100], 35.0 + 50.0 / MILES_PER_DEGREE, places=9)


class FindCorridorStationsTests(SimpleTestCase):
    def corridor(self, coords, records, corridor_miles=10):
        index = StationIndex.from_records(records)
        return find_corridor_stations(coords, route_miles(coords), index, corridor_miles)

    def test_station_north_of_route(self):
        coords = east_west_route()
        total = route_miles(coords)
        near = station_record(1, LAT0 + 5.0 / MILES_PER_DEGREE, -99.0)
        far = station_record(2, LAT0 + 10.5 / MILES_PER_DEGREE, -99.0)
        result = self.corridor(coords, [near, far])
        self.assertEqual([c.record.opis_id for c in result], [1])
        self.assertAlmostEqual(result[0].off_route, 5.0, delta=0.05)
        self.assertAlmostEqual(result[0].mile, total / 2.0, delta=0.3)
        self.assertIs(type(result[0].mile), float)
        self.assertIs(type(result[0].off_route), float)

    def test_station_behind_start_has_mile_zero(self):
        coords = east_west_route()
        result = self.corridor(coords, [station_record(1, LAT0, -100.1)])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].mile, 0.0)
        self.assertAlmostEqual(
            result[0].off_route, 0.1 * MILES_PER_DEGREE * np.cos(np.radians(LAT0)), delta=0.05,
        )

    def test_mile_marker_within_route(self):
        coords = east_west_route()
        total = route_miles(coords)
        result = self.corridor(coords, [station_record(1, LAT0, -97.95), station_record(2, LAT0, -100.05)])
        self.assertEqual(len(result), 2)
        for item in result:
            self.assertGreaterEqual(item.mile, 0.0)
            self.assertLessEqual(item.mile, total)
        self.assertAlmostEqual(result[-1].mile, total, places=6)

    def test_route_passing_twice_uses_closest_pass(self):
        out = linear_geometry((-100.0, 35.0), (-98.0, 35.0), 200)
        back = linear_geometry((-98.0, 35.2), (-100.0, 35.2), 200)
        coords = out + back
        first_leg = route_miles(out)
        result = self.corridor(coords, [station_record(1, 35.17, -99.0)])
        self.assertEqual(len(result), 1)
        self.assertAlmostEqual(result[0].off_route, 0.03 * MILES_PER_DEGREE, delta=0.05)
        self.assertGreater(result[0].mile, first_leg)

    def test_station_in_neighbouring_cell_is_found(self):
        # Route in lat cell 140 (35.0-35.25) and ending in lon cell -393;
        # stations sit exactly on / just beyond 0.25 degree cell borders.
        coords = linear_geometry((-100.0, 35.24), (-98.01, 35.24), 300)
        records = [
            station_record(1, 35.35, -99.0),     # next lat cell, ~7.6 mi north, lon on a border
            station_record(2, 35.24, -97.95),    # next lon cell, past the end
            station_record(3, 35.25, -99.25),    # exactly on a lat and lon border
        ]
        result = self.corridor(coords, records)
        self.assertEqual(sorted(c.record.opis_id for c in result), [1, 2, 3])

    def test_sorted_by_mile_price_opis_id(self):
        coords = east_west_route()
        records = [
            station_record(5, LAT0, -99.0, price='3.50'),
            station_record(3, LAT0, -99.0, price='3.10'),
            station_record(4, LAT0, -99.0, price='3.10'),
            station_record(1, LAT0, -99.5, price='3.90'),
        ]
        result = self.corridor(coords, records)
        self.assertEqual([c.record.opis_id for c in result], [1, 3, 4, 5])

    def test_empty_index(self):
        self.assertEqual(self.corridor(east_west_route(), []), [])

    def test_chunking_gives_same_result(self):
        rng = np.random.default_rng(7)
        coords = east_west_route()
        records = [
            station_record(i, LAT0 + rng.uniform(-0.2, 0.2), rng.uniform(-100.2, -97.8))
            for i in range(1, 301)
        ]
        expected = self.corridor(coords, records)
        with mock.patch.object(geo, 'CHUNK_ELEMENTS', 1000):
            chunked = self.corridor(coords, records)
        self.assertGreater(len(expected), 50)
        self.assertEqual(
            [(c.record.opis_id, c.mile, c.off_route) for c in expected],
            [(c.record.opis_id, c.mile, c.off_route) for c in chunked],
        )


class CorridorPerformanceTests(SimpleTestCase):
    """AC12: loose bound to avoid CI flakiness (expected ~tens of ms)."""

    def test_coast_to_coast_corridor_and_plan_under_half_second(self):
        rng = np.random.default_rng(42)
        n_points = 30_000
        t = np.linspace(0.0, 1.0, n_points)
        lon = -118.24 + (-74.0 + 118.24) * t
        lat = 34.05 + (40.71 - 34.05) * t + 0.02 * np.sin(t * 600.0)
        coords = np.stack((lon, lat), axis=1).tolist()

        near_t = rng.uniform(0.0, 1.0, 1500)
        near = [
            station_record(
                i + 1,
                34.05 + (40.71 - 34.05) * tt + rng.uniform(-0.15, 0.15),
                -118.24 + (-74.0 + 118.24) * tt,
                price=f'{rng.uniform(2.8, 4.5):.8f}',
            )
            for i, tt in enumerate(near_t)
        ]
        others = [
            station_record(
                10_000 + i,
                rng.uniform(25.0, 49.0),
                rng.uniform(-124.0, -67.0),
                price=f'{rng.uniform(2.8, 4.5):.8f}',
            )
            for i in range(5100)
        ]
        index = StationIndex.from_records(near + others)
        self.assertEqual(len(index), 6600)
        total = route_miles(coords)

        started = time.perf_counter()
        corridor = find_corridor_stations(coords, total, index, 10)
        plan = plan_fuel_stops(total, corridor, 500, 10)
        elapsed = time.perf_counter() - started

        self.assertGreater(len(corridor), 1000)
        self.assertGreater(len(plan.stops), 3)
        self.assertLess(elapsed, 0.5)
