"""Vectorised (numpy) route geometry helpers and the station corridor search."""

import math
from dataclasses import dataclass

import numpy as np

from routing.services.stations import GRID_CELL_DEGREES, cell_index, cell_key

EARTH_RADIUS_MILES = 3958.8
# Length of one degree of latitude on the haversine sphere (~69.09 miles).
MILES_PER_DEGREE = EARTH_RADIUS_MILES * math.pi / 180.0
# Conservative (smaller) value used only to size the cell neighbourhood.
_PREFILTER_MILES_PER_DEGREE = 69.0

RESAMPLE_STEP_MILES = 0.5
# Max elements of one float64 (candidates x samples) intermediate array (16 MB).
CHUNK_ELEMENTS = 2_000_000


@dataclass(frozen=True)
class CorridorStation:
    record: object  # StationRecord
    mile: float
    off_route: float


def haversine_miles(lat1, lon1, lat2, lon2):
    """Great-circle distance in miles; accepts scalars or numpy arrays."""
    lat1, lon1, lat2, lon2 = (np.radians(np.asarray(v, dtype=np.float64)) for v in (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2.0) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2.0) ** 2
    result = 2.0 * EARTH_RADIUS_MILES * np.arcsin(np.sqrt(np.clip(a, 0.0, 1.0)))
    if result.ndim == 0:
        return float(result)
    return result


def route_arrays(coordinates):
    """Split ``[[lon, lat], ...]`` into ``(lat, lon)`` arrays without consecutive duplicates."""
    points = np.asarray(coordinates, dtype=np.float64)
    lon = points[:, 0]
    lat = points[:, 1]
    if len(lat) > 1:
        keep = np.ones(len(lat), dtype=bool)
        keep[1:] = (np.diff(lat) != 0) | (np.diff(lon) != 0)
        lat, lon = lat[keep], lon[keep]
    return np.ascontiguousarray(lat), np.ascontiguousarray(lon)


def cumulative_miles(lat, lon, total_miles=None):
    """Cumulative distance along the polyline, optionally scaled so the last value is ``total_miles``."""
    if len(lat) < 2:
        return np.zeros(len(lat), dtype=np.float64)
    segments = haversine_miles(lat[:-1], lon[:-1], lat[1:], lon[1:])
    cum = np.concatenate(([0.0], np.cumsum(segments)))
    if total_miles is not None and cum[-1] > 0:
        cum *= total_miles / cum[-1]
    return cum


def resample_polyline(lat, lon, cum, step_miles=RESAMPLE_STEP_MILES):
    """Evenly spaced samples (every ``step_miles``) on the polyline, end point included.

    Returns ``(s, lat, lon)`` where ``s`` is the mile of each sample.
    """
    total = float(cum[-1]) if len(cum) else 0.0
    if len(cum) < 2 or total <= 0:
        return np.zeros(1), np.asarray(lat[:1], dtype=np.float64), np.asarray(lon[:1], dtype=np.float64)
    s = np.arange(0.0, total, step_miles)
    if total - s[-1] > 1e-9:
        s = np.append(s, total)
    else:
        s[-1] = total
    return s, np.interp(s, cum, lat), np.interp(s, cum, lon)


def _route_cell_keys(sample_lat, sample_lon, corridor_miles, step_miles):
    reach = corridor_miles + step_miles
    k_lat = max(1, math.ceil(reach / _PREFILTER_MILES_PER_DEGREE / GRID_CELL_DEGREES))
    max_abs_lat = min(89.0, float(np.max(np.abs(sample_lat))) + reach / _PREFILTER_MILES_PER_DEGREE)
    lon_miles_per_degree = _PREFILTER_MILES_PER_DEGREE * math.cos(math.radians(max_abs_lat))
    k_lon = max(1, math.ceil(reach / lon_miles_per_degree / GRID_CELL_DEGREES))

    cells = np.unique(np.stack((cell_index(sample_lat), cell_index(sample_lon)), axis=1), axis=0)
    d_lat = np.arange(-k_lat, k_lat + 1, dtype=np.int64)
    d_lon = np.arange(-k_lon, k_lon + 1, dtype=np.int64)
    ilat = cells[:, 0][:, None, None] + d_lat[None, :, None]
    ilon = cells[:, 1][:, None, None] + d_lon[None, None, :]
    return np.unique(cell_key(ilat, ilon).ravel())


def _nearest_sample(c_lat, c_lon, c_cos, s_lat, s_lon):
    """Index of the closest sample for every candidate, computed in bounded chunks."""
    m = len(s_lat)
    chunk = max(1, CHUNK_ELEMENTS // m)
    nearest = np.empty(len(c_lat), dtype=np.int64)
    for start in range(0, len(c_lat), chunk):
        stop = start + chunk
        dx = s_lon[None, :] - c_lon[start:stop, None]
        dx *= (c_cos[start:stop] * MILES_PER_DEGREE)[:, None]
        dy = s_lat[None, :] - c_lat[start:stop, None]
        dy *= MILES_PER_DEGREE
        np.multiply(dx, dx, out=dx)
        np.multiply(dy, dy, out=dy)
        dx += dy
        del dy
        nearest[start:stop] = np.argmin(dx, axis=1)
        del dx
    return nearest


def _segment_projection(j, c_lat, c_lon, c_cos, s, s_lat, s_lon):
    """Distance and mile of the closest point on segment ``j..j+1`` (station-local plane)."""
    scale_x = c_cos * MILES_PER_DEGREE
    ax = (s_lon[j] - c_lon) * scale_x
    ay = (s_lat[j] - c_lat) * MILES_PER_DEGREE
    bx = (s_lon[j + 1] - c_lon) * scale_x
    by = (s_lat[j + 1] - c_lat) * MILES_PER_DEGREE
    abx, aby = bx - ax, by - ay
    len2 = abx * abx + aby * aby
    dot = -(ax * abx + ay * aby)
    safe_len2 = np.where(len2 > 0, len2, 1.0)
    t = np.where(len2 > 0, np.clip(dot / safe_len2, 0.0, 1.0), 0.0)
    px = ax + t * abx
    py = ay + t * aby
    distance = np.sqrt(px * px + py * py)
    mile = s[j] + t * (s[j + 1] - s[j])
    return distance, mile


def find_corridor_stations(coordinates, total_miles, index, corridor_miles, step_miles=RESAMPLE_STEP_MILES):
    """Stations within ``corridor_miles`` of the route, sorted by ``(mile, price, opis_id)``.

    ``coordinates`` is the OSRM ``[[lon, lat], ...]`` geometry, ``index`` a
    :class:`~routing.services.stations.StationIndex`.
    """
    if len(index) == 0:
        return []
    lat, lon = route_arrays(coordinates)
    cum = cumulative_miles(lat, lon, total_miles)
    s, s_lat, s_lon = resample_polyline(lat, lon, cum, step_miles)

    route_keys = _route_cell_keys(s_lat, s_lon, corridor_miles, step_miles)
    candidate_idx = np.nonzero(np.isin(index.cell_keys, route_keys))[0]
    if len(candidate_idx) == 0:
        return []

    c_lat = index.lat[candidate_idx]
    c_lon = index.lon[candidate_idx]
    c_cos = np.cos(np.radians(c_lat))

    if len(s) < 2:
        dx = (s_lon[0] - c_lon) * c_cos * MILES_PER_DEGREE
        dy = (s_lat[0] - c_lat) * MILES_PER_DEGREE
        off_route = np.sqrt(dx * dx + dy * dy)
        miles = np.zeros(len(candidate_idx))
    else:
        nearest = _nearest_sample(c_lat, c_lon, c_cos, s_lat, s_lon)
        last_segment = len(s) - 2
        j_before = np.clip(nearest - 1, 0, last_segment)
        j_after = np.clip(nearest, 0, last_segment)
        d_before, m_before = _segment_projection(j_before, c_lat, c_lon, c_cos, s, s_lat, s_lon)
        d_after, m_after = _segment_projection(j_after, c_lat, c_lon, c_cos, s, s_lat, s_lon)
        use_after = d_after < d_before
        off_route = np.where(use_after, d_after, d_before)
        miles = np.clip(np.where(use_after, m_after, m_before), 0.0, float(s[-1]))

    inside = np.nonzero(off_route <= corridor_miles)[0]
    records = index.records
    result = [
        CorridorStation(
            record=records[int(candidate_idx[i])],
            mile=float(miles[i]),
            off_route=float(off_route[i]),
        )
        for i in inside.tolist()
    ]
    result.sort(key=lambda c: (c.mile, c.record.price, c.record.opis_id))
    return result
