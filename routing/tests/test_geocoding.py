import tempfile
import zipfile
from pathlib import Path

from django.test import SimpleTestCase

from routing.geocoding import GeoLookup, load_geonames_lookup, normalize_place_name

FIXTURES = Path(__file__).resolve().parent / 'fixtures'
GEONAMES_TXT = FIXTURES / 'geonames_postal_sample.txt'


class NormalizePlaceNameTests(SimpleTestCase):
    def test_abbreviations_and_punctuation(self):
        cases = {
            'St. Louis': 'saint louis',
            'Saint Louis': 'saint louis',
            'Ft. Wayne': 'fort wayne',
            'Fort Wayne                              ': 'fort wayne',
            'Mt Pleasant': 'mount pleasant',
            'Ste. Genevieve': 'sainte genevieve',
            'Port St Lucie': 'port saint lucie',
            'Big Spgs': 'big springs',
            'Hot Spg': 'hot springs',
            'Jct City': 'junction city',
            'Monroe Twp': 'monroe township',
            'Grand Mtn': 'grand mountain',
            'Pt Arthur': 'port arthur',
            'Dearborn Hts': 'dearborn heights',
            'Winston-Salem': 'winston salem',
            "O'Fallon": 'ofallon',
            'Española': 'espanola',
            'Wilkes/Barre, PA': 'wilkes barre pa',
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(normalize_place_name(raw), expected)

    def test_single_letter_direction_only_for_first_token(self):
        self.assertEqual(normalize_place_name('S Coffeyville'), 'south coffeyville')
        self.assertEqual(normalize_place_name('N. Little Rock'), 'north little rock')
        self.assertEqual(normalize_place_name('Bay W'), 'bay w')

    def test_empty_values(self):
        self.assertEqual(normalize_place_name(''), '')
        self.assertEqual(normalize_place_name(None), '')


class LoadGeonamesLookupTests(SimpleTestCase):
    def test_loads_txt_and_averages_same_county_records(self):
        lookup = load_geonames_lookup(GEONAMES_TXT)
        self.assertIsInstance(lookup, GeoLookup)
        lat, lon = lookup[('fort wayne', 'IN')]
        self.assertAlmostEqual(lat, 41.08)
        self.assertAlmostEqual(lon, -85.13)
        self.assertIn(('espanola', 'NM'), lookup)
        # Row with empty coordinates is ignored.
        self.assertNotIn(('broken row', 'TX'), lookup)

    def test_ambiguous_name_uses_county_with_most_postal_codes(self):
        lookup = load_geonames_lookup(GEONAMES_TXT)
        lat, lon = lookup[('springfield', 'OH')]
        self.assertAlmostEqual(lat, 39.93)
        self.assertAlmostEqual(lon, -83.81)
        self.assertEqual(lookup.ambiguous_groups, 2)

    def test_ambiguous_tie_uses_alphabetically_first_county(self):
        lookup = load_geonames_lookup(GEONAMES_TXT)
        # Salem, OR: Benton (1 code) and Marion (1 code) -> Benton.
        self.assertEqual(lookup[('salem', 'OR')], (44.5, -123.2))

    def test_zip_file_gives_same_result_as_txt(self):
        with tempfile.TemporaryDirectory() as tmp:
            zip_path = Path(tmp) / 'US.zip'
            with zipfile.ZipFile(zip_path, 'w') as archive:
                archive.writestr('readme.txt', 'GeoNames readme')
                archive.write(GEONAMES_TXT, arcname='US.txt')
            from_zip = load_geonames_lookup(zip_path)
        from_txt = load_geonames_lookup(GEONAMES_TXT)
        self.assertEqual(dict(from_zip), dict(from_txt))
        self.assertEqual(from_zip.ambiguous_groups, from_txt.ambiguous_groups)

    def test_zip_without_data_member_raises_value_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            zip_path = Path(tmp) / 'US.zip'
            with zipfile.ZipFile(zip_path, 'w') as archive:
                archive.writestr('readme.txt', 'GeoNames readme')
            with self.assertRaises(ValueError):
                load_geonames_lookup(zip_path)


class GeoLookupMatchTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.lookup = load_geonames_lookup(GEONAMES_TXT)

    def test_exact_match_after_normalization(self):
        lat, lon, method = self.lookup.match('St. Louis', 'MO')
        self.assertEqual((lat, lon, method), (38.63, -90.19, 'exact'))
        self.assertEqual(self.lookup.match('S Coffeyville', 'ok')[2], 'exact')

    def test_township_suffix_fallback(self):
        self.assertEqual(self.lookup.match('Monroe Township', 'NJ')[2], 'without_township')

    def test_city_suffix_fallbacks(self):
        self.assertEqual(self.lookup.match('Oklahoma', 'OK')[2], 'with_city')
        self.assertEqual(self.lookup.match('Ely City', 'NV')[2], 'without_city')

    def test_state_must_match(self):
        self.assertIsNone(self.lookup.match('Fort Wayne', 'OH'))

    def test_unmatched_returns_none(self):
        self.assertIsNone(self.lookup.match('Atlantis', 'TX'))
        self.assertIsNone(self.lookup.match('', 'TX'))
