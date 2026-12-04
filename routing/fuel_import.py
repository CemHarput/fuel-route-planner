"""Parsing and de-duplication of the OPIS truck stop fuel price CSV."""

import csv
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

CANADIAN_PROVINCES = frozenset({
    'AB', 'BC', 'MB', 'NB', 'NL', 'NS', 'NT', 'NU', 'ON', 'PE', 'QC', 'SK', 'YT',
})

# 50 states + District of Columbia.
US_STATE_CODES = frozenset({
    'AL', 'AK', 'AZ', 'AR', 'CA', 'CO', 'CT', 'DE', 'FL', 'GA',
    'HI', 'ID', 'IL', 'IN', 'IA', 'KS', 'KY', 'LA', 'ME', 'MD',
    'MA', 'MI', 'MN', 'MS', 'MO', 'MT', 'NE', 'NV', 'NH', 'NJ',
    'NM', 'NY', 'NC', 'ND', 'OH', 'OK', 'OR', 'PA', 'RI', 'SC',
    'SD', 'TN', 'TX', 'UT', 'VT', 'VA', 'WA', 'WV', 'WI', 'WY',
    'DC',
})

COLUMN_OPIS_ID = 'OPIS Truckstop ID'
COLUMN_NAME = 'Truckstop Name'
COLUMN_ADDRESS = 'Address'
COLUMN_CITY = 'City'
COLUMN_STATE = 'State'
COLUMN_PRICE = 'Retail Price'
REQUIRED_COLUMNS = (
    COLUMN_OPIS_ID, COLUMN_NAME, COLUMN_ADDRESS, COLUMN_CITY, COLUMN_STATE, COLUMN_PRICE,
)

# Matches FuelStation.retail_price (max_digits=12, decimal_places=8).
PRICE_QUANTUM = Decimal('0.00000001')
PRICE_LIMIT = Decimal('10000')

MAX_NAME_LENGTH = 255
MAX_CITY_LENGTH = 100


@dataclass(frozen=True)
class FuelRow:
    opis_id: int
    name: str
    address: str
    city: str
    state: str
    retail_price: Decimal


@dataclass
class ReadCounters:
    rows_read: int = 0
    canadian_skipped: int = 0
    unknown_state_skipped: int = 0
    invalid_skipped: int = 0
    unknown_states: dict = field(default_factory=dict)


class FuelCsvError(ValueError):
    """Raised when the CSV does not have the expected columns."""


def _parse_opis_id(value):
    try:
        opis_id = int(value)
    except (TypeError, ValueError):
        return None
    return opis_id if opis_id >= 0 else None


def _parse_price(value):
    try:
        price = Decimal(value)
    except (TypeError, ValueError, InvalidOperation):
        return None
    if not price.is_finite() or price < 0 or price >= PRICE_LIMIT:
        return None
    return price.quantize(PRICE_QUANTUM)


def read_fuel_rows(path):
    """Read and validate the fuel price CSV.

    Returns ``(rows, counters)`` where ``rows`` is the list of valid US rows in
    file order. Canadian provinces, unknown state codes and rows with an
    invalid id/price/city are skipped and counted separately.
    """
    counters = ReadCounters()
    rows = []
    with open(path, encoding='utf-8-sig', newline='') as handle:
        reader = csv.DictReader(handle)
        missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise FuelCsvError(f'{path} is missing columns: {", ".join(missing)}')
        for raw in reader:
            counters.rows_read += 1
            values = {key: (raw.get(key) or '').strip() for key in REQUIRED_COLUMNS}
            state = values[COLUMN_STATE].upper()
            if state in CANADIAN_PROVINCES:
                counters.canadian_skipped += 1
                continue
            if state not in US_STATE_CODES:
                counters.unknown_state_skipped += 1
                counters.unknown_states[state] = counters.unknown_states.get(state, 0) + 1
                continue
            opis_id = _parse_opis_id(values[COLUMN_OPIS_ID])
            price = _parse_price(values[COLUMN_PRICE])
            city = values[COLUMN_CITY]
            if opis_id is None or price is None or not city or len(city) > MAX_CITY_LENGTH:
                counters.invalid_skipped += 1
                continue
            rows.append(FuelRow(
                opis_id=opis_id,
                name=values[COLUMN_NAME][:MAX_NAME_LENGTH],
                address=values[COLUMN_ADDRESS][:MAX_NAME_LENGTH],
                city=city,
                state=state,
                retail_price=price,
            ))
    return rows, counters


def dedupe_lowest_price(rows):
    """Keep one row per OPIS id: the lowest price, first seen on ties.

    Returns the selected rows ordered by ``opis_id``.
    """
    selected = {}
    for row in rows:
        current = selected.get(row.opis_id)
        if current is None or row.retail_price < current.retail_price:
            selected[row.opis_id] = row
    return [selected[key] for key in sorted(selected)]
