"""Single-call OSRM route client (route geometry + distance)."""

import math
from dataclasses import dataclass

import requests
from django.conf import settings

USER_AGENT = 'route-planner/1.0'
NO_ROUTE_CODES = frozenset({'NoRoute', 'NoSegment'})


@dataclass(frozen=True)
class OsrmRoute:
    distance_m: float
    duration_s: float
    coordinates: list  # [[lon, lat], ...] exactly as returned by OSRM


class RoutingError(Exception):
    """Base class for routing failures; carries an API error code and HTTP status."""

    code = 'routing_error'
    status = 502

    def __init__(self, message):
        super().__init__(message)
        self.message = message


class RoutingTimeout(RoutingError):
    code = 'routing_timeout'
    status = 504


class RoutingUnavailable(RoutingError):
    code = 'routing_unavailable'
    status = 502


class NoRouteFound(RoutingError):
    code = 'no_route'
    status = 422


class RoutingResponseError(RoutingError):
    code = 'routing_error'
    status = 502


def build_route_url(start_latlon, finish_latlon):
    (lat1, lon1), (lat2, lon2) = start_latlon, finish_latlon
    return (
        f'{settings.OSRM_BASE_URL}/route/v1/{settings.OSRM_PROFILE}/'
        f'{lon1},{lat1};{lon2},{lat2}'
    )


def _is_number(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _json_or_none(response):
    try:
        return response.json()
    except ValueError:
        return None


def fetch_route(start_latlon, finish_latlon):
    """Request one driving route from OSRM and return an :class:`OsrmRoute`.

    ``start_latlon`` / ``finish_latlon`` are ``(lat, lon)`` tuples.
    """
    url = build_route_url(start_latlon, finish_latlon)
    try:
        response = requests.get(
            url,
            params={'overview': 'full', 'geometries': 'geojson'},
            headers={'User-Agent': USER_AGENT},
            timeout=settings.OSRM_TIMEOUT_SECONDS,
        )
    except requests.Timeout as exc:
        raise RoutingTimeout('The routing service did not respond in time.') from exc
    except requests.RequestException as exc:
        raise RoutingUnavailable('The routing service could not be reached.') from exc

    body = _json_or_none(response)
    osrm_code = body.get('code') if isinstance(body, dict) else None

    if response.status_code >= 400:
        if 400 <= response.status_code < 500 and osrm_code in NO_ROUTE_CODES:
            raise NoRouteFound('No drivable route was found between start and finish.')
        if response.status_code == 429:
            raise RoutingUnavailable('The routing service is rate limiting requests; try again later.')
        raise RoutingUnavailable(
            f'The routing service returned HTTP {response.status_code}.'
        )

    if not isinstance(body, dict):
        raise RoutingResponseError('The routing service returned an invalid response.')
    if osrm_code in NO_ROUTE_CODES:
        raise NoRouteFound('No drivable route was found between start and finish.')
    if osrm_code != 'Ok':
        raise RoutingResponseError(f'The routing service returned code {osrm_code!r}.')

    routes = body.get('routes')
    if not isinstance(routes, list) or not routes or not isinstance(routes[0], dict):
        raise RoutingResponseError('The routing service returned no routes.')
    route = routes[0]

    distance = route.get('distance')
    duration = route.get('duration', 0.0)
    if not _is_number(distance) or distance < 0:
        raise RoutingResponseError('The routing service returned an invalid distance.')
    if not _is_number(duration) or duration < 0:
        duration = 0.0

    geometry = route.get('geometry')
    coordinates = geometry.get('coordinates') if isinstance(geometry, dict) else None
    if not isinstance(coordinates, list) or len(coordinates) < 2:
        raise RoutingResponseError('The routing service returned no route geometry.')
    for point in coordinates:
        if (
            not isinstance(point, list)
            or len(point) < 2
            or not _is_number(point[0])
            or not _is_number(point[1])
        ):
            raise RoutingResponseError('The routing service returned invalid route geometry.')

    return OsrmRoute(
        distance_m=float(distance),
        duration_s=float(duration),
        coordinates=coordinates,
    )
