import csv
import re
import socket
import tempfile
from decimal import Decimal
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError
from django.test import SimpleTestCase, TestCase

from routing.fuel_import import (
    CANADIAN_PROVINCES,
    US_STATE_CODES,
    FuelRow,
    dedupe_lowest_price,
    read_fuel_rows,
)
from routing.models import FuelStation

FIXTURES = Path(__file__).resolve().parent / 'fixtures'
FUEL_CSV = FIXTURES / 'fuel_prices_sample.csv'
GEONAMES_TXT = FIXTURES / 'geonames_postal_sample.txt'
ROUTING_DIR = Path(__file__).resolve().parent.parent


def run_loader(**options):
    out = StringIO()
    options.setdefault('csv_path', str(FUEL_CSV))
    options.setdefault('geonames_path', str(GEONAMES_TXT))
    call_command('load_fuel_stations', stdout=out, **options)
    return out.getvalue()


class ReadFuelRowsTests(SimpleTestCase):
    def test_counters_and_trimming(self):
        rows, counters = read_fuel_rows(FUEL_CSV)
        self.assertEqual(counters.rows_read, 18)
        self.assertEqual(counters.canadian_skipped, 2)
        self.assertEqual(counters.unknown_state_skipped, 1)
        self.assertEqual(counters.unknown_states, {'ZZ': 1})
        self.assertEqual(counters.invalid_skipped, 2)
        self.assertEqual(len(rows), 13)
        fort_wayne = [r for r in rows if r.opis_id == 30 and r.name == 'CHEAP STOP'][0]
        self.assertEqual(fort_wayne.city, 'Fort Wayne')
        self.assertEqual(rows[0].retail_price, Decimal('3.00733333'))

    def test_state_constants(self):
        self.assertEqual(len(US_STATE_CODES), 51)
        self.assertIn('DC', US_STATE_CODES)
        self.assertEqual(len(CANADIAN_PROVINCES), 13)
        self.assertFalse(US_STATE_CODES & CANADIAN_PROVINCES)

    def test_utf8_bom_header_is_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'bom.csv'
            path.write_bytes(b'\xef\xbb\xbf' + FUEL_CSV.read_bytes())
            rows, counters = read_fuel_rows(path)
        self.assertEqual(counters.rows_read, 18)
        self.assertEqual(len(rows), 13)


class DedupeLowestPriceTests(SimpleTestCase):
    def _row(self, opis_id, name, price):
        return FuelRow(opis_id, name, 'addr', 'City', 'TX', Decimal(price))

    def test_lowest_price_wins_and_ties_keep_first(self):
        rows = [
            self._row(2, 'B-high', '3.5'),
            self._row(1, 'A-first', '3.0'),
            self._row(2, 'B-low', '3.1'),
            self._row(1, 'A-second', '3.0'),
            self._row(2, 'B-mid', '3.2'),
        ]
        result = dedupe_lowest_price(rows)
        self.assertEqual([(r.opis_id, r.name) for r in result], [(1, 'A-first'), (2, 'B-low')])


class FuelStationModelTests(SimpleTestCase):
    def test_meta(self):
        meta = FuelStation._meta
        self.assertTrue(meta.get_field('opis_id').unique)
        self.assertTrue(meta.get_field('state').db_index)
        self.assertEqual(meta.get_field('retail_price').max_digits, 12)
        self.assertEqual(meta.get_field('retail_price').decimal_places, 8)
        self.assertTrue(meta.get_field('latitude').null)
        self.assertTrue(meta.get_field('longitude').null)
        self.assertEqual(meta.ordering, ['opis_id'])
        self.assertIn(['latitude', 'longitude'], [list(index.fields) for index in meta.indexes])


class LoadFuelStationsCommandTests(TestCase):
    def test_loads_deduplicated_us_stations(self):
        output = run_loader()
        self.assertEqual(
            list(FuelStation.objects.values_list('opis_id', flat=True)),
            [7, 9, 20, 30, 40, 50, 51, 60, 70, 100],
        )
        # Equal prices: first row in the file wins.
        self.assertEqual(FuelStation.objects.get(opis_id=20).name, 'PILOT TRAVEL CENTER #1243')
        # Different prices: lowest price row, with its own fields.
        station = FuelStation.objects.get(opis_id=30)
        self.assertEqual(station.name, 'CHEAP STOP')
        self.assertEqual(station.address, 'I-69, EXIT 311')
        self.assertEqual(station.city, 'Fort Wayne')
        self.assertEqual(station.retail_price, Decimal('3.10000000'))
        self.assertEqual(FuelStation.objects.get(opis_id=7).retail_price, Decimal('3.00733333'))
        self.assertIn('Loaded 10 fuel stations', output)

    def test_canadian_unknown_and_invalid_rows_are_skipped_and_counted(self):
        output = run_loader()
        self.assertFalse(FuelStation.objects.filter(state__in=['ON', 'QC', 'ZZ']).exists())
        self.assertFalse(FuelStation.objects.filter(opis_id__in=[80, 90, 91, 110]).exists())
        self.assertIn('rows_read: 18', output)
        self.assertIn('skipped_canadian: 2', output)
        self.assertIn('skipped_unknown_state: 1', output)
        self.assertIn('unknown_state_codes: ZZ=1', output)
        self.assertIn('skipped_invalid: 2', output)

    def test_geocoding_and_unmatched_stations_kept_with_null_coordinates(self):
        output = run_loader()
        st_louis = FuelStation.objects.get(opis_id=50)
        self.assertEqual((st_louis.latitude, st_louis.longitude), (38.63, -90.19))
        self.assertIsNotNone(FuelStation.objects.get(opis_id=40).latitude)  # S Coffeyville
        self.assertIsNotNone(FuelStation.objects.get(opis_id=60).latitude)  # Monroe Township
        self.assertIsNotNone(FuelStation.objects.get(opis_id=100).latitude)  # Oklahoma -> Oklahoma City
        unmatched = FuelStation.objects.get(opis_id=70)
        self.assertIsNone(unmatched.latitude)
        self.assertIsNone(unmatched.longitude)
        for line in (
            'unique_stations: 10',
            'matched_stations: 9',
            'unmatched_stations: 1',
            'matched_city_state_pairs: 9',
            'unmatched_city_state_pairs: 1',
            'match_rate: 90.00%',
            'created: 10',
            'updated: 0',
            'deleted: 0',
            'unmatched (city, state, station_count):',
            '  Atlantis, TX, 1',
        ):
            self.assertIn(line, output)

    def test_runs_without_network(self):
        def refuse(*args, **kwargs):
            raise AssertionError('network access attempted')

        with mock.patch.object(socket.socket, 'connect', side_effect=refuse), \
                mock.patch.object(socket, 'create_connection', side_effect=refuse), \
                mock.patch.object(socket, 'getaddrinfo', side_effect=refuse):
            run_loader()
        self.assertEqual(FuelStation.objects.count(), 10)

    def test_non_test_routing_code_does_not_import_network_modules(self):
        pattern = re.compile(r'^\s*(import|from)\s+(requests|urllib|socket)\b', re.MULTILINE)
        # The OSRM client is the only module allowed to use the network (route API only).
        network_allowed = {ROUTING_DIR / 'services' / 'osrm.py'}
        for path in ROUTING_DIR.rglob('*.py'):
            if 'tests' in path.relative_to(ROUTING_DIR).parts or path in network_allowed:
                continue
            with self.subTest(path=str(path)):
                self.assertIsNone(pattern.search(path.read_text(encoding='utf-8')))

    def test_idempotent_and_deletes_stale_rows(self):
        FuelStation.objects.create(
            opis_id=999999, name='STALE', address='x', city='Gone', state='TX',
            retail_price=Decimal('9.99'),
        )
        first_output = run_loader()
        self.assertIn('deleted: 1', first_output)
        self.assertIn('created: 10', first_output)
        self.assertFalse(FuelStation.objects.filter(opis_id=999999).exists())
        first = list(FuelStation.objects.values())

        second_output = run_loader()
        second = list(FuelStation.objects.values())
        self.assertEqual(first, second)
        self.assertIn('created: 0', second_output)
        self.assertIn('updated: 10', second_output)
        self.assertIn('deleted: 0', second_output)

    def test_failed_upsert_rolls_back_stale_deletion(self):
        FuelStation.objects.create(
            opis_id=999999, name='STALE', address='x', city='Gone', state='TX',
            retail_price=Decimal('9.99'),
        )
        with mock.patch.object(
            FuelStation.objects, 'bulk_create', side_effect=DatabaseError('upsert failed'),
        ):
            with self.assertRaises(DatabaseError):
                run_loader()
        self.assertEqual(
            list(FuelStation.objects.values_list('opis_id', 'name')), [(999999, 'STALE')],
        )

    def test_no_valid_rows_raise_command_error_without_touching_db(self):
        FuelStation.objects.create(
            opis_id=1, name='KEEP', address='x', city='Tomah', state='WI',
            retail_price=Decimal('3.00'),
        )
        header = 'OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n'
        cases = {
            'header_only.csv': header,
            'all_invalid.csv': header + (
                '5,BAD PRICE,addr,Tomah,WI,1,$3.10\n'
                '6,CANADA,addr,Toronto,ON,1,3.10\n'
                '7,UNKNOWN,addr,Nowhere,ZZ,1,3.10\n'
            ),
        }
        with tempfile.TemporaryDirectory() as tmp:
            for filename, content in cases.items():
                with self.subTest(filename=filename):
                    path = Path(tmp) / filename
                    path.write_text(content, encoding='utf-8')
                    with self.assertRaises(CommandError) as ctx:
                        run_loader(csv_path=str(path))
                    message = str(ctx.exception)
                    self.assertIn('No valid US fuel stations', message)
                    self.assertIn('database was left unchanged', message)
        self.assertEqual(list(FuelStation.objects.values_list('name', flat=True)), ['KEEP'])

    def test_existing_row_is_updated_in_place(self):
        FuelStation.objects.create(
            opis_id=20, name='OLD NAME', address='old', city='Old', state='AZ',
            retail_price=Decimal('1.00000000'),
        )
        run_loader()
        station = FuelStation.objects.get(opis_id=20)
        self.assertEqual(station.name, 'PILOT TRAVEL CENTER #1243')
        self.assertEqual(station.retail_price, Decimal('3.89900000'))

    def test_unmatched_report_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / 'unmatched.csv'
            run_loader(unmatched_report=str(report))
            with open(report, encoding='utf-8', newline='') as handle:
                rows = list(csv.reader(handle))
        self.assertEqual(rows, [['city', 'state', 'station_count'], ['Atlantis', 'TX', '1']])

    def test_missing_files_raise_command_error_without_touching_db(self):
        FuelStation.objects.create(
            opis_id=1, name='KEEP', address='x', city='Tomah', state='WI',
            retail_price=Decimal('3.00'),
        )
        with tempfile.TemporaryDirectory() as tmp:
            missing_csv = Path(tmp) / 'missing.csv'
            with self.assertRaisesMessage(CommandError, str(missing_csv)):
                run_loader(csv_path=str(missing_csv))
            missing_geo = Path(tmp) / 'missing.zip'
            with self.assertRaises(CommandError) as ctx:
                run_loader(geonames_path=str(missing_geo))
        self.assertIn(str(missing_geo), str(ctx.exception))
        self.assertIn('https://download.geonames.org/export/zip/US.zip', str(ctx.exception))
        self.assertEqual(list(FuelStation.objects.values_list('name', flat=True)), ['KEEP'])
