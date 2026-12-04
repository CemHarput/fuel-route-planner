# spotterAI case study

Django project for planning fuel stops along a US route. It loads truck stop
fuel prices into the `routing.FuelStation` table with offline geocoding and
exposes `POST /api/route/`, which returns a driving route and the cheapest
fuel stops along it.

## Setup

Requires Python 3 (developed with 3.14). Dependencies: Django, Django REST
Framework, numpy (corridor search), requests (OSRM), python-dotenv.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # then set DJANGO_SECRET_KEY
python manage.py migrate
python manage.py load_fuel_stations
```

`DJANGO_SECRET_KEY` is required; settings raise `ImproperlyConfigured` without it.

## Data files

| Path | Content |
| --- | --- |
| `data/fuel-prices.csv` | OPIS truck stop fuel prices (assessment data) |
| `data/geonames/us-postal-codes.zip` | GeoNames US postal codes, used for offline (city, state) geocoding; see `data/geonames/README.md` |

## Loading fuel stations

```bash
python manage.py load_fuel_stations [--csv PATH] [--geonames PATH] [--unmatched-report PATH]
```

- Rows with Canadian province codes are skipped; rows with other non-US state
  codes or an invalid id/price are skipped and counted separately.
- Duplicate OPIS ids keep the row with the lowest retail price (first row on ties).
- Coordinates come only from the local GeoNames file (no network calls).
  Stations whose city cannot be matched are stored with NULL latitude/longitude
  and listed in the output (and in `--unmatched-report` as CSV).
- The command is idempotent: it syncs the table in one transaction, updating
  existing stations, creating new ones and deleting ids no longer in the CSV.
- `--geonames` accepts the GeoNames zip or the extracted `US.txt`.

## Route planning API

`POST /api/route/` (Django REST Framework, no authentication, no CSRF token).

```bash
python manage.py runserver
curl -X POST http://127.0.0.1:8000/api/route/ -H "Content-Type: application/json" -d "{\"start\": \"Los Angeles, CA\", \"finish\": \"New York, NY\"}"
```

Postman: `POST http://127.0.0.1:8000/api/route/`, Body → raw → JSON. The
trailing `/` is required.

### Request

`start` and `finish` each accept one of:

- `"City, ST"`: a US city and two-letter state code (case-insensitive, max 200
  characters); a trailing `, USA` / `, US` / `, United States` is allowed.
  Cities are resolved offline from the GeoNames file (`GEONAMES_POSTAL_PATH`).
- `{"lat": 40.7128, "lon": -74.006}`: numeric coordinates inside the US
  (contiguous US, Alaska or Hawaii bounding boxes).

```json
{"start": "Los Angeles, CA", "finish": {"lat": 40.7128, "lon": -74.0060}}
```

### Response (200)

- `start` / `finish`: original `query`, `label`, resolved `lat`/`lon` and
  `source` (`geonames` or `input`).
- `route`: GeoJSON `Feature` with the full-resolution OSRM `LineString`
  (`[lon, lat]` pairs) and `properties.distance_miles`, `duration_seconds`.
- `fuel_stops`: in driving order, each with `sequence`, station fields
  (`opis_id`, `name`, `address`, `city`, `state`, `latitude`, `longitude`),
  `price_per_gallon`, `mile_marker`, `distance_from_route_miles`,
  `gallons_purchased`, `cost`.
- `summary`: `total_distance_miles`, `total_duration_seconds`,
  `fuel_stop_count`, `total_gallons_purchased`, `total_fuel_cost`,
  `fuel_remaining_at_finish_gallons`, `corridor_station_count`.
- `assumptions` and `meta` (`routing_api_calls` is always 1,
  `timings_ms.routing` / `timings_ms.planning`).

Money, prices and gallons are decimal strings (`cost`: 2 decimals,
`ROUND_HALF_UP` of rounded gallons × price; gallons: 3 decimals; price: the
stored 8-decimal value). Miles and coordinates are numbers.

### Errors

Body: `{"error": {"code": "...", "message": "...", "details": {...}}}`.

| Situation | HTTP | `code` |
| --- | --- | --- |
| Missing/invalid field, unknown or Canadian state, unknown city, coordinates outside the US, start and finish closer than 0.1 mile | 400 | `invalid_request` (`details` per field) |
| City input but the GeoNames file cannot be read | 503 | `geocoding_unavailable` |
| OSRM `NoRoute` / `NoSegment` | 422 | `no_route` |
| A gap between stations longer than the vehicle range | 422 | `unreachable` (`details`: `at_mile`, `next_station_mile` or `null`, `range_miles`) |
| OSRM connection error, HTTP error (incl. 429), invalid JSON, unexpected `code`, missing route/geometry | 502 | `routing_unavailable` / `routing_error` |
| OSRM timeout | 504 | `routing_timeout` |

### Assumptions

- Vehicle range 500 miles, 10 miles per gallon (50 gallon tank), corridor
  10 miles (`ROUTE_VEHICLE_RANGE_MILES`, `ROUTE_MILES_PER_GALLON`,
  `ROUTE_CORRIDOR_MILES` in `config/settings.py`).
- The tank starts full; that fuel is free and not part of `total_fuel_cost`.
  Purchased fuel is never left over at the finish.
- Greedy plan: from each stop, drive to the first cheaper station in range
  buying only what is needed; otherwise fill up and go to the cheapest station
  in range.
- Station coordinates are approximate (city centroid from GeoNames), so
  `distance_from_route_miles` and `mile_marker` are approximate too. Only
  geocoded stations are considered.
- The route comes from a single OSRM call per request (`OSRM_BASE_URL`,
  default the public demo server, which allows about 1 request per second and
  may answer 429). Use your own OSRM instance for heavier use.

### Implementation notes

- Stations within the corridor are found with numpy (vectorised): the route
  is resampled every 0.5 mile, a 0.25° grid prefilters candidate stations and
  the closest point on the route is computed in bounded chunks.
- Fuel stations and the GeoNames lookup are cached in memory once per process.
  **Restart the server after running `load_fuel_stations`** so the new data is
  used.

## Tests

```bash
python manage.py test routing
```

Tests use small fixtures under `routing/tests/fixtures/` and need neither the
real GeoNames file nor network access (OSRM is mocked).

## Attribution

Geocoding data: Data © GeoNames, geonames.org, CC BY 4.0
(https://creativecommons.org/licenses/by/4.0/).
