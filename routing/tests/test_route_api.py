import json
import re
import socket
from decimal import Decimal
from unittest import mock

import requests
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from routing import geocoding
from routing.models import FuelStation
from routing.services.geo import MILES_PER_DEGREE
from routing.services.locations import clear_geo_lookup_cache
from routing.services.route_planner import METERS_PER_MILE
from routing.services.stations import clear_station_cache

from .helpers import GEONAMES_TXT, linear_geometry, mock_response, osrm_ok_response

URL = '/api/route/'
OKC = (35.47, -97.52)          # "Oklahoma City, OK" in the GeoNames fixture
EAST = (35.47, -85.0)          # synthetic finish, same latitude
ROUTE_COORDS = linear_geometry((OKC[1], OKC[0]), (EAST[1], EAST[0]), 600)
LON_SPAN = EAST[1] - OKC[1]


def lon_at(fraction):
    return OKC[1] + LON_SPAN * fraction


def no_network(*args, **kwargs):
    raise AssertionError('Network access is not allowed in tests')


@override_settings(
    GEONAMES_POSTAL_PATH=GEONAMES_TXT,
    OSRM_BASE_URL='https://osrm.test',
    OSRM_PROFILE='driving',
    OSRM_TIMEOUT_SECONDS=5.0,
    ROUTE_VEHICLE_RANGE_MILES=500,
    ROUTE_MILES_PER_GALLON=10,
    ROUTE_CORRIDOR_MILES=10,
)
class RoutePlanApiTests(TestCase):
    def setUp(self):
        clear_station_cache()
        clear_geo_lookup_cache()
        self.addCleanup(clear_station_cache)
        self.addCleanup(clear_geo_lookup_cache)
        socket_patch = mock.patch.object(socket.socket, 'connect', side_effect=no_network)
        socket_patch.start()
        self.addCleanup(socket_patch.stop)
        get_patch = mock.patch('routing.services.osrm.requests.get')
        self.get = get_patch.start()
        self.addCleanup(get_patch.stop)
        self.client = APIClient(enforce_csrf_checks=True)

    def add_station(self, opis_id, lat, lon, price):
        return FuelStation.objects.create(
            opis_id=opis_id, name=f'Stop {opis_id}', address=f'{opis_id} Hwy', city='Somewhere',
            state='OK', retail_price=Decimal(price), latitude=lat, longitude=lon,
        )

    def route_response(self, miles, coords=ROUTE_COORDS, duration_s=40000.0):
        return osrm_ok_response(coords, miles * METERS_PER_MILE, duration_s)

    def post(self, body):
        return self.client.post(URL, body, format='json')

    def assert_error(self, response, status, code):
        self.assertEqual(response.status_code, status, response.content)
        body = json.loads(response.content)
        self.assertEqual(set(body), {'error'})
        self.assertEqual(body['error']['code'], code)
        self.assertIsInstance(body['error']['message'], str)
        self.assertIsInstance(body['error']['details'], dict)
        return body['error']

    # AC1
    def test_url_method_and_no_auth(self):
        self.assertEqual(reverse('routing:route-plan'), URL)
        self.assertEqual(self.client.get(URL).status_code, 405)
        self.get.return_value = self.route_response(300.0)
        response = self.post({'start': 'Oklahoma City, OK', 'finish': {'lat': EAST[0], 'lon': EAST[1]}})
        self.assertEqual(response.status_code, 200, response.content)

    # AC2, AC4, AC6, AC8 (short route)
    def test_mixed_inputs_and_short_route(self):
        self.get.return_value = self.route_response(300.0, duration_s=12345.0)
        response = self.post({'start': 'Oklahoma City, OK', 'finish': {'lat': EAST[0], 'lon': EAST[1]}})
        self.assertEqual(response.status_code, 200, response.content)
        body = json.loads(response.content)

        self.assertEqual(body['start']['source'], 'geonames')
        self.assertEqual(body['start']['query'], 'Oklahoma City, OK')
        self.assertAlmostEqual(body['start']['lat'], OKC[0])
        self.assertAlmostEqual(body['start']['lon'], OKC[1])
        self.assertEqual(body['finish']['source'], 'input')
        self.assertEqual(body['finish']['query'], {'lat': EAST[0], 'lon': EAST[1]})
        self.assertEqual(body['finish']['label'], '35.47000,-85.00000')

        self.assertEqual(self.get.call_count, 1)
        args, kwargs = self.get.call_args
        self.assertEqual(args[0], 'https://osrm.test/route/v1/driving/-97.52,35.47;-85.0,35.47')
        self.assertEqual(kwargs['params'], {'overview': 'full', 'geometries': 'geojson'})
        self.assertEqual(kwargs['timeout'], 5.0)
        self.assertEqual(body['meta']['routing_api_calls'], 1)
        self.assertEqual(body['meta']['routing_provider'], 'osrm')
        self.assertEqual(set(body['meta']['timings_ms']), {'routing', 'planning'})

        self.assertEqual(body['route']['type'], 'Feature')
        self.assertEqual(body['route']['geometry']['type'], 'LineString')
        self.assertEqual(body['route']['geometry']['coordinates'], ROUTE_COORDS)
        self.assertEqual(body['route']['properties']['distance_miles'], 300.0)
        self.assertEqual(body['route']['properties']['duration_seconds'], 12345.0)

        self.assertEqual(body['fuel_stops'], [])
        self.assertEqual(body['summary']['total_fuel_cost'], '0.00')
        self.assertEqual(body['summary']['total_gallons_purchased'], '0.000')
        self.assertEqual(body['summary']['fuel_remaining_at_finish_gallons'], '20.000')
        self.assertEqual(body['summary']['fuel_stop_count'], 0)
        self.assertEqual(body['assumptions']['tank_capacity_gallons'], 50)

    def test_lowercase_state_and_country_suffix(self):
        self.get.return_value = self.route_response(300.0)
        response = self.post({'start': 'Fort Wayne, in', 'finish': 'Tomah, WI, USA'})
        self.assertEqual(response.status_code, 200, response.content)
        body = json.loads(response.content)
        self.assertEqual(body['start']['label'], 'Fort Wayne, IN')
        self.assertAlmostEqual(body['start']['lat'], 41.08)
        self.assertEqual(body['finish']['label'], 'Tomah, WI')

    def test_distance_conversion(self):
        self.get.return_value = osrm_ok_response(ROUTE_COORDS, 1609344.0)
        self.add_station(1, OKC[0], lon_at(0.4), '3.00')
        self.add_station(2, OKC[0], lon_at(0.8), '3.00')
        response = self.post({'start': 'Oklahoma City, OK', 'finish': {'lat': EAST[0], 'lon': EAST[1]}})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(json.loads(response.content)['route']['properties']['distance_miles'], 1000.0)

    # AC3
    def test_invalid_inputs_do_not_call_osrm(self):
        cases = {
            'missing finish': ({'start': 'Oklahoma City, OK'}, 'finish'),
            'missing start': ({'finish': 'Oklahoma City, OK'}, 'start'),
            'no comma': ({'start': 'Oklahoma City OK', 'finish': 'Tomah, WI'}, 'start'),
            'canadian province': ({'start': 'Toronto, ON', 'finish': 'Tomah, WI'}, 'start'),
            'unknown state': ({'start': 'X, ZZ', 'finish': 'Tomah, WI'}, 'start'),
            'unknown city': ({'start': 'Oklahoma City, OK', 'finish': 'Nowhereville, WI'}, 'finish'),
            'outside us': ({'start': {'lat': 51.5, 'lon': -0.12}, 'finish': 'Tomah, WI'}, 'start'),
            'string lat': ({'start': {'lat': '35.4', 'lon': -97.5}, 'finish': 'Tomah, WI'}, 'start'),
            'bool': ({'start': True, 'finish': 'Tomah, WI'}, 'start'),
            'bool lat': ({'start': {'lat': True, 'lon': -97.5}, 'finish': 'Tomah, WI'}, 'start'),
            'empty city': ({'start': ', OK', 'finish': 'Tomah, WI'}, 'start'),
            'too long': ({'start': 'A' * 199 + ', OK', 'finish': 'Tomah, WI'}, 'start'),
            'out of range': ({'start': {'lat': 95, 'lon': -97.5}, 'finish': 'Tomah, WI'}, 'start'),
            'same place': (
                {'start': 'Oklahoma City, OK', 'finish': {'lat': OKC[0] + 0.0005, 'lon': OKC[1]}},
                'finish',
            ),
        }
        for label, (body, field) in cases.items():
            with self.subTest(label=label):
                error = self.assert_error(self.post(body), 400, 'invalid_request')
                self.assertIn(field, error['details'])
        self.assertEqual(self.get.call_count, 0)

    def test_malformed_json_body(self):
        response = self.client.post(URL, '{"start": ', content_type='application/json')
        self.assert_error(response, 400, 'invalid_request')
        self.assertEqual(self.get.call_count, 0)

    # AC5
    def test_osrm_errors_are_mapped(self):
        cases = {
            'timeout': (requests.Timeout('slow'), 504, 'routing_timeout'),
            'connection': (requests.ConnectionError('down'), 502, 'routing_unavailable'),
            'no route': (mock_response(400, {'code': 'NoRoute'}), 422, 'no_route'),
            'rate limited': (mock_response(429, {'message': 'Too Many Requests'}), 502, 'routing_unavailable'),
            'server error': (mock_response(500, None), 502, 'routing_unavailable'),
            'bad json': (mock_response(200, ValueError), 502, 'routing_error'),
            'bad code': (mock_response(200, {'code': 'InvalidQuery'}), 502, 'routing_error'),
            'empty routes': (mock_response(200, {'code': 'Ok', 'routes': []}), 502, 'routing_error'),
        }
        body = {'start': 'Oklahoma City, OK', 'finish': {'lat': EAST[0], 'lon': EAST[1]}}
        for label, (outcome, status, code) in cases.items():
            with self.subTest(label=label):
                self.get.reset_mock(return_value=True, side_effect=True)
                if isinstance(outcome, Exception):
                    self.get.side_effect = outcome
                else:
                    self.get.return_value = outcome
                self.assert_error(self.post(body), status, code)
                self.assertEqual(self.get.call_count, 1)

    # AC7, AC8, AC10
    def test_multi_stop_plan(self):
        self.add_station(1, OKC[0], lon_at(1 / 3), '3.00000000')
        self.add_station(2, OKC[0] + 2.0 / MILES_PER_DEGREE, lon_at(2 / 3), '3.12900000')
        self.add_station(3, OKC[0] + 15.0 / MILES_PER_DEGREE, lon_at(0.5), '1.00000000')  # 15 mi off route
        self.add_station(4, None, None, '0.50000000')  # not geocoded
        self.get.return_value = self.route_response(1200.0)

        response = self.post({'start': 'Oklahoma City, OK', 'finish': {'lat': EAST[0], 'lon': EAST[1]}})
        self.assertEqual(response.status_code, 200, response.content)
        body = json.loads(response.content)
        stops = body['fuel_stops']

        self.assertEqual([s['opis_id'] for s in stops], [1, 2])
        self.assertEqual([s['sequence'] for s in stops], [1, 2])
        self.assertEqual(body['summary']['corridor_station_count'], 2)
        self.assertAlmostEqual(stops[0]['mile_marker'], 400.0, delta=0.3)
        self.assertAlmostEqual(stops[1]['mile_marker'], 800.0, delta=0.3)
        self.assertAlmostEqual(stops[1]['distance_from_route_miles'], 2.0, delta=0.05)
        self.assertEqual(stops[0]['gallons_purchased'], '40.000')
        self.assertEqual(stops[0]['cost'], '120.00')
        self.assertEqual(stops[1]['gallons_purchased'], '30.000')
        self.assertEqual(stops[1]['price_per_gallon'], '3.12900000')
        self.assertEqual(stops[1]['cost'], '93.87')
        self.assertEqual(stops[0]['name'], 'Stop 1')
        self.assertEqual(stops[0]['state'], 'OK')

        for stop in stops:
            self.assertRegex(stop['gallons_purchased'], r'^\d+\.\d{3}$')
            self.assertRegex(stop['cost'], r'^\d+\.\d{2}$')
            self.assertLessEqual(stop['mile_marker'], body['summary']['total_distance_miles'])
        summary = body['summary']
        self.assertEqual(
            sum(Decimal(s['cost']) for s in stops), Decimal(summary['total_fuel_cost']),
        )
        self.assertEqual(
            sum(Decimal(s['gallons_purchased']) for s in stops),
            Decimal(summary['total_gallons_purchased']),
        )
        self.assertEqual(summary['total_fuel_cost'], '213.87')
        self.assertEqual(summary['fuel_stop_count'], 2)
        self.assertEqual(summary['fuel_remaining_at_finish_gallons'], '0.000')
        self.assertTrue(re.fullmatch(r'\d+\.\d{2}', summary['total_fuel_cost']))

    def test_cost_rounding_half_up(self):
        # 30 gal at mile 400 x 3.00150000 = 90.045 -> 90.05 (ROUND_HALF_UP, not half-even)
        self.add_station(1, OKC[0], lon_at(0.5), '3.00150000')
        self.get.return_value = self.route_response(800.0)
        response = self.post({'start': 'Oklahoma City, OK', 'finish': {'lat': EAST[0], 'lon': EAST[1]}})
        self.assertEqual(response.status_code, 200, response.content)
        stops = json.loads(response.content)['fuel_stops']
        self.assertEqual(stops[0]['gallons_purchased'], '30.000')
        self.assertEqual(stops[0]['cost'], '90.05')

    # AC9
    def test_unreachable_route(self):
        self.add_station(1, OKC[0], lon_at(1 / 3), '3.00')
        self.add_station(2, OKC[0], lon_at(0.9), '3.00')
        self.get.return_value = self.route_response(1200.0)
        response = self.post({'start': 'Oklahoma City, OK', 'finish': {'lat': EAST[0], 'lon': EAST[1]}})
        error = self.assert_error(response, 422, 'unreachable')
        self.assertAlmostEqual(error['details']['at_mile'], 400.0, delta=0.3)
        self.assertAlmostEqual(error['details']['next_station_mile'], 1080.0, delta=0.3)
        self.assertEqual(error['details']['range_miles'], 500)

    def test_unreachable_without_stations(self):
        self.get.return_value = self.route_response(600.0)
        response = self.post({'start': 'Oklahoma City, OK', 'finish': {'lat': EAST[0], 'lon': EAST[1]}})
        error = self.assert_error(response, 422, 'unreachable')
        self.assertEqual(error['details']['at_mile'], 0.0)
        self.assertIsNone(error['details']['next_station_mile'])

    # AC11
    def test_caches_are_loaded_once(self):
        self.add_station(1, OKC[0], lon_at(1 / 3), '3.00')
        self.add_station(2, OKC[0], lon_at(2 / 3), '3.00')
        self.get.return_value = self.route_response(1200.0)
        body = {'start': 'Oklahoma City, OK', 'finish': {'lat': EAST[0], 'lon': EAST[1]}}
        with mock.patch(
            'routing.services.locations.load_geonames_lookup',
            wraps=geocoding.load_geonames_lookup,
        ) as loader:
            first = self.post(body)
            self.assertEqual(first.status_code, 200, first.content)
            with self.assertNumQueries(0):
                second = self.post(body)
            self.assertEqual(second.status_code, 200, second.content)
        self.assertEqual(loader.call_count, 1)
        self.assertEqual(
            json.loads(first.content)['fuel_stops'], json.loads(second.content)['fuel_stops'],
        )

    def test_coordinate_inputs_do_not_load_geonames(self):
        self.get.return_value = self.route_response(300.0)
        with mock.patch('routing.services.locations.load_geonames_lookup') as loader:
            response = self.post({'start': {'lat': OKC[0], 'lon': OKC[1]}, 'finish': {'lat': EAST[0], 'lon': EAST[1]}})
        self.assertEqual(response.status_code, 200, response.content)
        loader.assert_not_called()

    def test_geocoding_unavailable(self):
        with override_settings(GEONAMES_POSTAL_PATH=GEONAMES_TXT.parent / 'missing.zip'):
            response = self.post({'start': 'Oklahoma City, OK', 'finish': {'lat': EAST[0], 'lon': EAST[1]}})
        self.assert_error(response, 503, 'geocoding_unavailable')
        self.assertEqual(self.get.call_count, 0)
