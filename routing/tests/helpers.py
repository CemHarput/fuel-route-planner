"""Shared test helpers: fake OSRM responses and synthetic geometry (no network)."""

from decimal import Decimal
from pathlib import Path
from unittest import mock

import requests

from routing.services.stations import StationRecord

FIXTURES = Path(__file__).resolve().parent / 'fixtures'
GEONAMES_TXT = FIXTURES / 'geonames_postal_sample.txt'


def linear_geometry(start_lonlat, finish_lonlat, points):
    """``points`` evenly interpolated ``[lon, lat]`` pairs from start to finish."""
    (lon1, lat1), (lon2, lat2) = start_lonlat, finish_lonlat
    if points < 2:
        raise ValueError('points must be >= 2')
    return [
        [lon1 + (lon2 - lon1) * i / (points - 1), lat1 + (lat2 - lat1) * i / (points - 1)]
        for i in range(points)
    ]


def osrm_ok_body(coords, distance_m, duration_s=3600.0):
    return {
        'code': 'Ok',
        'routes': [{
            'distance': distance_m,
            'duration': duration_s,
            'geometry': {'type': 'LineString', 'coordinates': coords},
        }],
        'waypoints': [],
    }


def mock_response(status_code=200, json_body=None):
    """A stand-in for ``requests.Response``; pass ``ValueError`` as body for invalid JSON."""
    response = mock.Mock(spec=requests.Response)
    response.status_code = status_code
    response.ok = status_code < 400
    if json_body is ValueError or isinstance(json_body, ValueError):
        response.json.side_effect = ValueError('invalid json')
    else:
        response.json.return_value = json_body
    return response


def osrm_ok_response(coords, distance_m, duration_s=3600.0):
    return mock_response(200, osrm_ok_body(coords, distance_m, duration_s))


def station_record(opis_id, lat, lon, price='3.00000000', city='Testville', state='OK'):
    return StationRecord(
        opis_id=opis_id,
        name=f'Station {opis_id}',
        address=f'{opis_id} Test Rd',
        city=city,
        state=state,
        price=Decimal(price),
        lat=float(lat),
        lon=float(lon),
    )
