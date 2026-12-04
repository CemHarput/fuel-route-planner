"""Process-wide in-memory index of geocoded fuel stations."""

import math
import threading
from dataclasses import dataclass
from decimal import Decimal

import numpy as np

from routing.models import FuelStation

GRID_CELL_DEGREES = 0.25
_CELL_OFFSET = 1000
_CELL_MULTIPLIER = 10000


def cell_index(value):
    """Grid cell index for a latitude/longitude (scalar or array)."""
    return np.floor(np.asarray(value, dtype=np.float64) / GRID_CELL_DEGREES).astype(np.int64)


def cell_key(ilat, ilon):
    """Combine lat/lon cell indexes (scalars or int64 arrays) into one int64 key."""
    return (np.asarray(ilat, dtype=np.int64) + _CELL_OFFSET) * _CELL_MULTIPLIER + (
        np.asarray(ilon, dtype=np.int64) + _CELL_OFFSET
    )


@dataclass(frozen=True, slots=True)
class StationRecord:
    opis_id: int
    name: str
    address: str
    city: str
    state: str
    price: Decimal
    lat: float
    lon: float


@dataclass(frozen=True)
class StationIndex:
    records: tuple
    lat: np.ndarray
    lon: np.ndarray
    cell_keys: np.ndarray

    @classmethod
    def from_records(cls, records):
        records = tuple(records)
        lat = np.fromiter((r.lat for r in records), dtype=np.float64, count=len(records))
        lon = np.fromiter((r.lon for r in records), dtype=np.float64, count=len(records))
        keys = cell_key(cell_index(lat), cell_index(lon))
        return cls(records=records, lat=lat, lon=lon, cell_keys=keys)

    def __len__(self):
        return len(self.records)


def load_station_records():
    rows = FuelStation.objects.filter(
        latitude__isnull=False, longitude__isnull=False,
    ).values_list(
        'opis_id', 'name', 'address', 'city', 'state', 'retail_price', 'latitude', 'longitude',
    )
    records = []
    for opis_id, name, address, city, state, price, lat, lon in rows:
        if not (math.isfinite(lat) and math.isfinite(lon)):
            continue
        records.append(StationRecord(
            opis_id=opis_id, name=name, address=address, city=city, state=state,
            price=price, lat=float(lat), lon=float(lon),
        ))
    return records


_station_index = None
_station_lock = threading.Lock()


def get_station_index():
    """Return the cached :class:`StationIndex`, loading it from the DB on first use.

    The cache lives for the whole process; restart the server after
    re-running ``load_fuel_stations``.
    """
    global _station_index
    index = _station_index
    if index is not None:
        return index
    with _station_lock:
        if _station_index is None:
            _station_index = StationIndex.from_records(load_station_records())
        return _station_index


def clear_station_cache():
    global _station_index
    with _station_lock:
        _station_index = None
