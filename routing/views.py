from django.conf import settings
from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from routing.serializers import RoutePlanRequestSerializer
from routing.services.fuel_planner import UnreachableRoute
from routing.services.geo import haversine_miles
from routing.services.locations import (
    GeocodingUnavailable,
    LocationNotFound,
    resolve_location,
)
from routing.services.osrm import RoutingError
from routing.services.route_planner import plan_route

MIN_ROUTE_MILES = 0.1


def error_response(http_status, code, message, details=None):
    return Response(
        {'error': {'code': code, 'message': message, 'details': details or {}}},
        status=http_status,
    )


def _invalid(details, message='The request is invalid.'):
    return error_response(status.HTTP_400_BAD_REQUEST, 'invalid_request', message, details)


class RoutePlanView(APIView):
    """POST /api/route/: route between two US locations with cheapest fuel stops."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        try:
            data = request.data
        except APIException as exc:
            return error_response(exc.status_code, 'invalid_request', str(exc.detail))

        serializer = RoutePlanRequestSerializer(data=data)
        if not serializer.is_valid():
            return _invalid(serializer.errors)

        resolved = {}
        not_found = {}
        try:
            for field in ('start', 'finish'):
                try:
                    resolved[field] = resolve_location(serializer.validated_data[field], field)
                except LocationNotFound as exc:
                    not_found[exc.field] = [exc.message]
        except GeocodingUnavailable as exc:
            return error_response(
                status.HTTP_503_SERVICE_UNAVAILABLE, 'geocoding_unavailable', str(exc),
            )
        if not_found:
            return _invalid(not_found, 'A location could not be found.')

        start, finish = resolved['start'], resolved['finish']
        if haversine_miles(start.lat, start.lon, finish.lat, finish.lon) < MIN_ROUTE_MILES:
            return _invalid(
                {'finish': [f'Finish must be at least {MIN_ROUTE_MILES} miles from start.']},
                'Start and finish are the same location.',
            )

        try:
            result = plan_route(start, finish)
        except RoutingError as exc:
            return error_response(exc.status, exc.code, exc.message)
        except UnreachableRoute as exc:
            next_mile = exc.next_station_mile
            return error_response(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                'unreachable',
                str(exc),
                {
                    'at_mile': round(float(exc.at_mile), 1),
                    'next_station_mile': None if next_mile is None else round(float(next_mile), 1),
                    'range_miles': settings.ROUTE_VEHICLE_RANGE_MILES,
                },
            )
        return Response(result, status=status.HTTP_200_OK)
