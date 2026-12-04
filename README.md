# EV charging route planner (work in progress)

Plans the cheapest charging stops for an electric-vehicle trip in Türkiye:
given a start, a destination and a vehicle profile, it returns the route and
where (and how much) to charge so the trip costs the least.

## Status
This repository is being converted from an earlier fuel-stop route planner.
Reusable parts already in place:

- OSRM routing client (one routing call per request)
- Fast corridor search for stations near a route (numpy)
- Offline place-name geocoding (GeoNames postal codes)
- Django REST Framework API with a consistent error format

Planned next steps:

1. Import charging stations from EPDK's open API
2. Operator tariff table (TL/kWh)
3. Cost/time optimal charging planner
4. Map UI

## Development
```
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt
cp .env.example .env   # set DJANGO_SECRET_KEY
python manage.py migrate
python manage.py test routing
```

## Data sources
- Routing: OSRM public demo server (https://router.project-osrm.org)
- Geocoding: GeoNames postal codes, CC BY 4.0 (see `data/geonames/README.md`)
