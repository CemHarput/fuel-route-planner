"""Offline city/state geocoding backed by the GeoNames US postal code file.

The lookup is built only from a local file (``US.zip`` from
https://download.geonames.org/export/zip/ or its extracted ``US.txt``).
No network access is performed here.
"""

import csv
import io
import re
import unicodedata
import zipfile
from collections import defaultdict
from pathlib import Path

GEONAMES_MEMBER_NAME = 'US.txt'

# Column positions in the GeoNames postal code export (tab separated, no header).
_COL_PLACE_NAME = 2
_COL_STATE_CODE = 4
_COL_COUNTY = 5
_COL_LATITUDE = 9
_COL_LONGITUDE = 10
_MIN_COLUMNS = 11

_TOKEN_REPLACEMENTS = {
    'st': 'saint',
    'ste': 'sainte',
    'ft': 'fort',
    'mt': 'mount',
    'mtn': 'mountain',
    'pt': 'port',
    'hts': 'heights',
    'spgs': 'springs',
    'spg': 'springs',
    'jct': 'junction',
    'twp': 'township',
}

_LEADING_DIRECTIONS = {'n': 'north', 's': 'south', 'e': 'east', 'w': 'west'}

_WHITESPACE_RE = re.compile(r'\s+')


def normalize_place_name(value):
    """Return a canonical form of a place name used as a lookup key.

    Applied identically to GeoNames place names and CSV city names.
    """
    folded = unicodedata.normalize('NFKD', value or '')
    folded = folded.encode('ascii', 'ignore').decode('ascii').lower()
    folded = folded.replace('.', '').replace("'", '')
    for char in '-/,':
        folded = folded.replace(char, ' ')
    tokens = _WHITESPACE_RE.split(folded.strip())
    tokens = [_TOKEN_REPLACEMENTS.get(token, token) for token in tokens if token]
    if tokens and tokens[0] in _LEADING_DIRECTIONS:
        tokens[0] = _LEADING_DIRECTIONS[tokens[0]]
    return ' '.join(tokens)


class GeoLookup(dict):
    """Mapping of ``(normalized_name, state_code) -> (latitude, longitude)``.

    ``ambiguous_groups`` counts keys whose place name occurs in more than one
    county of the same state; for those the county with the most postal codes
    (ties: alphabetically first county name) was used.
    """

    def __init__(self, *args, ambiguous_groups=0, **kwargs):
        super().__init__(*args, **kwargs)
        self.ambiguous_groups = ambiguous_groups

    def match(self, city, state):
        """Return ``(latitude, longitude, method)`` or ``None``.

        Deterministic fallback chain, no fuzzy matching:
        1. exact normalized name;
        2. trailing " township" removed;
        3. trailing " city" removed, or " city" appended.
        """
        state = (state or '').strip().upper()
        name = normalize_place_name(city)
        if not name or not state:
            return None

        candidates = [('exact', name)]
        if name.endswith(' township'):
            candidates.append(('without_township', name[: -len(' township')]))
        if name.endswith(' city'):
            candidates.append(('without_city', name[: -len(' city')]))
        else:
            candidates.append(('with_city', f'{name} city'))

        for method, candidate in candidates:
            if not candidate:
                continue
            coords = self.get((candidate, state))
            if coords is not None:
                return coords[0], coords[1], method
        return None


def _open_geonames_text(path):
    """Return ``(archive_or_None, text_stream)`` for a GeoNames .zip or .txt file."""
    path = Path(path)
    if zipfile.is_zipfile(path):
        archive = zipfile.ZipFile(path)
        names = archive.namelist()
        if GEONAMES_MEMBER_NAME in names:
            member = GEONAMES_MEMBER_NAME
        else:
            txt_members = [n for n in names if n.lower().endswith('.txt') and n.lower() != 'readme.txt']
            if len(txt_members) != 1:
                archive.close()
                raise ValueError(f'{path} does not contain {GEONAMES_MEMBER_NAME}')
            member = txt_members[0]
        raw = archive.open(member)
        return archive, io.TextIOWrapper(raw, encoding='utf-8', newline='')
    return None, open(path, encoding='utf-8', newline='')


def _parse_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def load_geonames_lookup(path):
    """Build a :class:`GeoLookup` from a GeoNames postal code file.

    Records are grouped by ``(normalized place name, state code)``. When the
    same name occurs in several counties of one state, the county with the
    most postal codes is chosen (ties broken by county name) and the
    coordinates of that county's records are averaged.
    """
    groups = defaultdict(lambda: defaultdict(list))
    archive, stream = _open_geonames_text(path)
    try:
        reader = csv.reader(stream, delimiter='\t', quoting=csv.QUOTE_NONE)
        for row in reader:
            if len(row) < _MIN_COLUMNS:
                continue
            name = normalize_place_name(row[_COL_PLACE_NAME])
            state = row[_COL_STATE_CODE].strip().upper()
            lat = _parse_float(row[_COL_LATITUDE])
            lon = _parse_float(row[_COL_LONGITUDE])
            if not name or not state or lat is None or lon is None:
                continue
            county = row[_COL_COUNTY].strip()
            groups[(name, state)][county].append((lat, lon))
    finally:
        stream.close()
        if archive is not None:
            archive.close()

    lookup = {}
    ambiguous = 0
    for key, counties in groups.items():
        if len(counties) > 1:
            ambiguous += 1
        county = min(counties, key=lambda c: (-len(counties[c]), c))
        points = counties[county]
        lat = sum(p[0] for p in points) / len(points)
        lon = sum(p[1] for p in points) / len(points)
        lookup[key] = (lat, lon)
    return GeoLookup(lookup, ambiguous_groups=ambiguous)
