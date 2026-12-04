import math
import re

from rest_framework import serializers

from routing.fuel_import import CANADIAN_PROVINCES, US_STATE_CODES
from routing.services.locations import (
    KIND_CITY,
    KIND_COORDINATES,
    ParsedLocation,
    is_within_us,
)

MAX_LOCATION_LENGTH = 200
_COUNTRY_SUFFIX_RE = re.compile(r',\s*(usa|us|united states)\s*$', re.IGNORECASE)
_STATE_RE = re.compile(r'^[A-Za-z]{2}$')


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


class LocationField(serializers.Field):
    """Accepts ``"City, ST"`` or ``{"lat": <number>, "lon": <number>}``."""

    default_error_messages = {
        'invalid_type': 'Must be a "City, ST" string or an object with numeric "lat" and "lon".',
        'too_long': f'Must be at most {MAX_LOCATION_LENGTH} characters.',
        'format': 'Expected "City, ST" (for example "Oklahoma City, OK").',
        'empty_city': 'City must not be empty.',
        'canadian_state': 'Canadian provinces are not supported; only US locations are allowed.',
        'unknown_state': 'Unknown US state code "{state}".',
        'missing_coordinate': 'Both "lat" and "lon" are required.',
        'coordinate_type': '"lat" and "lon" must be numbers.',
        'coordinate_range': 'Latitude must be within [-90, 90] and longitude within [-180, 180].',
        'outside_us': 'Coordinates must be inside the United States.',
    }

    def to_internal_value(self, data):
        if isinstance(data, str):
            return self._parse_city(data)
        if isinstance(data, dict):
            return self._parse_coordinates(data)
        self.fail('invalid_type')

    def to_representation(self, value):
        return value.query

    def _parse_city(self, data):
        if len(data) > MAX_LOCATION_LENGTH:
            self.fail('too_long')
        text = data.strip()
        without_country = _COUNTRY_SUFFIX_RE.sub('', text)
        if ',' in without_country:
            text = without_country
        if ',' not in text:
            self.fail('format')
        city, state = (part.strip() for part in text.rsplit(',', 1))
        if not city:
            self.fail('empty_city')
        if not _STATE_RE.match(state):
            self.fail('format')
        state = state.upper()
        if state in CANADIAN_PROVINCES:
            self.fail('canadian_state')
        if state not in US_STATE_CODES:
            self.fail('unknown_state', state=state)
        return ParsedLocation(kind=KIND_CITY, query=data, city=city, state=state)

    def _parse_coordinates(self, data):
        if 'lat' not in data or 'lon' not in data:
            self.fail('missing_coordinate')
        lat, lon = data['lat'], data['lon']
        if not (_is_number(lat) and _is_number(lon)):
            self.fail('coordinate_type')
        lat, lon = float(lat), float(lon)
        if not (math.isfinite(lat) and math.isfinite(lon)):
            self.fail('coordinate_type')
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            self.fail('coordinate_range')
        if not is_within_us(lat, lon):
            self.fail('outside_us')
        return ParsedLocation(
            kind=KIND_COORDINATES, query={'lat': lat, 'lon': lon}, lat=lat, lon=lon,
        )


class RoutePlanRequestSerializer(serializers.Serializer):
    start = LocationField()
    finish = LocationField()
