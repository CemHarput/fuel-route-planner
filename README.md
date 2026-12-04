# spotterAI case study

Django project for planning fuel stops along a US route. This part loads
truck stop fuel prices into the `routing.FuelStation` table with offline
geocoding.

## Setup

Requires Python 3 (developed with 3.14).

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

## Tests

```bash
python manage.py test routing
```

Tests use small fixtures under `routing/tests/fixtures/` and need neither the
real GeoNames file nor network access.

## Attribution

Geocoding data: Data © GeoNames, geonames.org, CC BY 4.0
(https://creativecommons.org/licenses/by/4.0/).
