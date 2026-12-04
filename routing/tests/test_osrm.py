from unittest import mock

import requests
from django.test import SimpleTestCase, override_settings

from routing.services.osrm import (
    NoRouteFound,
    RoutingError,
    RoutingResponseError,
    RoutingTimeout,
    RoutingUnavailable,
    fetch_route,
)

from .helpers import linear_geometry, mock_response, osrm_ok_body, osrm_ok_response

START = (34.05, -118.24)
FINISH = (36.17, -115.14)
COORDS = linear_geometry((-118.24, 34.05), (-115.14, 36.17), 5)


@override_settings(OSRM_BASE_URL='https://osrm.test', OSRM_PROFILE='driving', OSRM_TIMEOUT_SECONDS=7.5)
class FetchRouteTests(SimpleTestCase):
    def setUp(self):
        patcher = mock.patch('routing.services.osrm.requests.get')
        self.get = patcher.start()
        self.addCleanup(patcher.stop)

    def test_request_url_params_and_timeout(self):
        self.get.return_value = osrm_ok_response(COORDS, 434000.0, 15000.0)
        route = fetch_route(START, FINISH)
        self.assertEqual(self.get.call_count, 1)
        args, kwargs = self.get.call_args
        self.assertEqual(args[0], 'https://osrm.test/route/v1/driving/-118.24,34.05;-115.14,36.17')
        self.assertEqual(kwargs['params'], {'overview': 'full', 'geometries': 'geojson'})
        self.assertEqual(kwargs['timeout'], 7.5)
        self.assertIn('User-Agent', kwargs['headers'])
        self.assertEqual(route.distance_m, 434000.0)
        self.assertEqual(route.duration_s, 15000.0)
        self.assertEqual(route.coordinates, COORDS)

    def assert_error(self, expected_cls, status, code):
        with self.assertRaises(expected_cls) as ctx:
            fetch_route(START, FINISH)
        self.assertIsInstance(ctx.exception, RoutingError)
        self.assertEqual(ctx.exception.status, status)
        self.assertEqual(ctx.exception.code, code)
        self.assertTrue(ctx.exception.message)

    def test_timeout(self):
        self.get.side_effect = requests.Timeout('slow')
        self.assert_error(RoutingTimeout, 504, 'routing_timeout')

    def test_connection_error(self):
        self.get.side_effect = requests.ConnectionError('down')
        self.assert_error(RoutingUnavailable, 502, 'routing_unavailable')

    def test_no_route_and_no_segment(self):
        for osrm_code in ('NoRoute', 'NoSegment'):
            with self.subTest(osrm_code=osrm_code):
                self.get.return_value = mock_response(400, {'code': osrm_code, 'message': 'x'})
                self.assert_error(NoRouteFound, 422, 'no_route')

    def test_http_errors(self):
        for status in (429, 500, 503):
            with self.subTest(status=status):
                self.get.return_value = mock_response(status, {'message': 'busy'})
                self.assert_error(RoutingUnavailable, 502, 'routing_unavailable')
        self.get.return_value = mock_response(400, {'code': 'InvalidQuery'})
        self.assert_error(RoutingUnavailable, 502, 'routing_unavailable')
        self.get.return_value = mock_response(502, ValueError)
        self.assert_error(RoutingUnavailable, 502, 'routing_unavailable')

    def test_invalid_json(self):
        self.get.return_value = mock_response(200, ValueError)
        self.assert_error(RoutingResponseError, 502, 'routing_error')

    def test_unexpected_code(self):
        self.get.return_value = mock_response(200, {'code': 'InvalidUrl', 'routes': []})
        self.assert_error(RoutingResponseError, 502, 'routing_error')

    def test_invalid_bodies(self):
        bodies = {
            'not a dict': ['Ok'],
            'empty routes': {'code': 'Ok', 'routes': []},
            'missing routes': {'code': 'Ok'},
            'missing geometry': {'code': 'Ok', 'routes': [{'distance': 1.0, 'duration': 1.0}]},
            'one point': osrm_ok_body([[-118.0, 34.0]], 1000.0),
            'bad distance': osrm_ok_body(COORDS, 'far'),
            'negative distance': osrm_ok_body(COORDS, -5.0),
            'bad point': osrm_ok_body([[-118.0, 34.0], ['x', 35.0]], 1000.0),
        }
        for label, body in bodies.items():
            with self.subTest(label=label):
                self.get.return_value = mock_response(200, body)
                self.assert_error(RoutingResponseError, 502, 'routing_error')
