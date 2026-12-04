"""Location parsing results, US bounds checks and offline city geocoding."""

import threading
from dataclasses import dataclass

from django.conf import settings

from routing.geocoding import load_geonames_lookup

# Rough US bounding boxes: (lat_min, lat_max, lon_min, lon_max).
US_BOUNDING_BOXES = (
    (24.0, 50.0, -125.0, -66.5),     # contiguous US
    (51.0, 72.0, -180.0, -129.0),    # Alaska
    (18.5, 22.5, -161.0, -154.0),    # Hawaii
)

KIND_CITY = 'city'
KIND_COORDINATES = 'coordinates'


@dataclass(frozen=True)
class ParsedLocation:
    kind: str
    query: object
    city: str = ''
    state: str = ''
    lat: float = None
    lon: float = None


@dataclass(frozen=True)
class ResolvedLocation:
    label: str
    lat: float
    lon: float
    source: str
    query: object

    def as_dict(self):
        return {
            'query': self.query,
            'label': self.label,
            'lat': float(self.lat),
            'lon': float(self.lon),
            'source': self.source,
        }


class LocationNotFound(Exception):
    """A city/state input could not be matched (HTTP 400)."""

    def __init__(self, field, message):
        super().__init__(message)
        self.field = field
        self.message = message


class GeocodingUnavailable(Exception):
    """The GeoNames file could not be read (HTTP 503)."""


def is_within_us(lat, lon):
    return any(
        lat_min <= lat <= lat_max and lon_min <= lon <= lon_max
        for lat_min, lat_max, lon_min, lon_max in US_BOUNDING_BOXES
    )


_geo_lookup = None
_geo_lock = threading.Lock()


def get_geo_lookup():
    """Return the process-wide GeoNames lookup, loading it once on first use."""
    global _geo_lookup
    lookup = _geo_lookup
    if lookup is not None:
        return lookup
    with _geo_lock:
        if _geo_lookup is None:
            try:
                _geo_lookup = load_geonames_lookup(settings.GEONAMES_POSTAL_PATH)
            except (OSError, ValueError) as exc:
                raise GeocodingUnavailable(
                    'The offline geocoding data could not be loaded.'
                ) from exc
        return _geo_lookup


def clear_geo_lookup_cache():
    global _geo_lookup
    with _geo_lock:
        _geo_lookup = None


def resolve_location(parsed, field):
    """Turn a :class:`ParsedLocation` into a :class:`ResolvedLocation`.

    Coordinate inputs never load the GeoNames lookup.
    """
    if parsed.kind == KIND_COORDINATES:
        return ResolvedLocation(
            label=f'{parsed.lat:.5f},{parsed.lon:.5f}',
            lat=float(parsed.lat),
            lon=float(parsed.lon),
            source='input',
            query=parsed.query,
        )

    match = get_geo_lookup().match(parsed.city, parsed.state)
    if match is None:
        raise LocationNotFound(
            field, f'City "{parsed.city}, {parsed.state}" was not found.'
        )
    lat, lon, _method = match
    return ResolvedLocation(
        label=f'{parsed.city}, {parsed.state}',
        lat=float(lat),
        lon=float(lon),
        source='geonames',
        query=parsed.query,
    )
