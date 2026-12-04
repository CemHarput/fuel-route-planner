import csv
from collections import Counter
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from routing.fuel_import import FuelCsvError, dedupe_lowest_price, read_fuel_rows
from routing.geocoding import load_geonames_lookup
from routing.models import FuelStation

GEONAMES_DOWNLOAD_URL = 'https://download.geonames.org/export/zip/US.zip'
UPDATE_FIELDS = ['name', 'address', 'city', 'state', 'retail_price', 'latitude', 'longitude']
BATCH_SIZE = 500


def default_csv_path():
    return Path(settings.BASE_DIR) / 'data' / 'fuel-prices.csv'


def default_geonames_path():
    return Path(settings.BASE_DIR) / 'data' / 'geonames' / 'us-postal-codes.zip'


class Command(BaseCommand):
    help = (
        'Load truck stop fuel prices from the OPIS CSV into FuelStation, '
        'geocoding city/state offline with the local GeoNames postal code file.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--csv', dest='csv_path', default=None,
                            help='Fuel price CSV (default: data/fuel-prices.csv).')
        parser.add_argument('--geonames', dest='geonames_path', default=None,
                            help='GeoNames US postal code zip or US.txt '
                                 '(default: data/geonames/us-postal-codes.zip).')
        parser.add_argument('--unmatched-report', dest='unmatched_report', default=None,
                            help='Optional CSV path for unmatched (city, state, station_count).')

    def handle(self, *args, **options):
        csv_path = Path(options['csv_path']) if options['csv_path'] else default_csv_path()
        geonames_path = (Path(options['geonames_path']) if options['geonames_path']
                         else default_geonames_path())

        if not csv_path.is_file():
            raise CommandError(
                f'Fuel price CSV not found at {csv_path}. Place the assessment CSV '
                f'(OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price) '
                f'there or pass --csv <path>.'
            )
        if not geonames_path.is_file():
            raise CommandError(
                f'GeoNames postal code file not found at {geonames_path}. Download '
                f'{GEONAMES_DOWNLOAD_URL} and save it as {geonames_path} '
                f'(or pass --geonames <path to US.zip or US.txt>).'
            )

        # 1. Read and compute everything before touching the database.
        try:
            rows, read_counters = read_fuel_rows(csv_path)
        except (FuelCsvError, UnicodeDecodeError) as exc:
            raise CommandError(f'Could not read fuel price CSV {csv_path}: {exc}') from exc
        if not rows:
            # Syncing an empty set would delete every station; refuse instead.
            raise CommandError(
                f'No valid US fuel stations found in {csv_path} '
                f'(rows read: {read_counters.rows_read}, '
                f'Canadian skipped: {read_counters.canadian_skipped}, '
                f'unknown state skipped: {read_counters.unknown_state_skipped}, '
                f'invalid skipped: {read_counters.invalid_skipped}). '
                f'The database was left unchanged.'
            )
        try:
            lookup = load_geonames_lookup(geonames_path)
        except (ValueError, OSError, UnicodeDecodeError) as exc:
            raise CommandError(f'Could not read GeoNames file {geonames_path}: {exc}') from exc

        stations = dedupe_lowest_price(rows)
        objects = []
        unmatched_stations = Counter()
        matched_pairs = set()
        methods = Counter()
        for row in stations:
            result = lookup.match(row.city, row.state)
            if result is None:
                latitude = longitude = None
                unmatched_stations[(row.city, row.state)] += 1
            else:
                latitude, longitude, method = result
                methods[method] += 1
                matched_pairs.add((row.city, row.state))
            objects.append(FuelStation(
                opis_id=row.opis_id,
                name=row.name,
                address=row.address,
                city=row.city,
                state=row.state,
                retail_price=row.retail_price,
                latitude=latitude,
                longitude=longitude,
            ))

        unmatched_list = sorted(
            unmatched_stations.items(), key=lambda item: (-item[1], item[0][1], item[0][0])
        )
        if options['unmatched_report']:
            self._write_unmatched_report(Path(options['unmatched_report']), unmatched_list)

        # 2. Sync the table in a single transaction.
        current_ids = {obj.opis_id for obj in objects}
        with transaction.atomic():
            existing_ids = set(FuelStation.objects.values_list('opis_id', flat=True))
            stale_ids = sorted(existing_ids - current_ids)
            deleted = 0
            for start in range(0, len(stale_ids), BATCH_SIZE):
                chunk = stale_ids[start:start + BATCH_SIZE]
                deleted += FuelStation.objects.filter(opis_id__in=chunk).delete()[0]
            if objects:
                FuelStation.objects.bulk_create(
                    objects,
                    update_conflicts=True,
                    unique_fields=['opis_id'],
                    update_fields=UPDATE_FIELDS,
                    batch_size=BATCH_SIZE,
                )
        created = len(current_ids - existing_ids)
        updated = len(current_ids & existing_ids)

        # 3. Report.
        unique_count = len(objects)
        unmatched_count = sum(unmatched_stations.values())
        matched_count = unique_count - unmatched_count
        rate = (100.0 * matched_count / unique_count) if unique_count else 0.0
        write = self.stdout.write
        write(f'rows_read: {read_counters.rows_read}')
        write(f'skipped_canadian: {read_counters.canadian_skipped}')
        write(f'skipped_unknown_state: {read_counters.unknown_state_skipped}')
        if read_counters.unknown_states:
            states = ', '.join(f'{k or "<empty>"}={v}'
                               for k, v in sorted(read_counters.unknown_states.items()))
            write(f'unknown_state_codes: {states}')
        write(f'skipped_invalid: {read_counters.invalid_skipped}')
        write(f'unique_stations: {unique_count}')
        write(f'matched_stations: {matched_count}')
        write(f'unmatched_stations: {unmatched_count}')
        write(f'matched_city_state_pairs: {len(matched_pairs)}')
        write(f'unmatched_city_state_pairs: {len(unmatched_list)}')
        write(f'match_rate: {rate:.2f}%')
        write('match_methods: ' + ', '.join(f'{k}={v}' for k, v in sorted(methods.items())))
        write(f'geonames_ambiguous_groups: {lookup.ambiguous_groups}')
        write(f'created: {created}')
        write(f'updated: {updated}')
        write(f'deleted: {deleted}')
        if unmatched_list:
            write('unmatched (city, state, station_count):')
            for (city, state), count in unmatched_list:
                write(f'  {city}, {state}, {count}')
        self.stdout.write(self.style.SUCCESS(
            f'Loaded {unique_count} fuel stations ({rate:.2f}% geocoded).'
        ))

    def _write_unmatched_report(self, path, unmatched_list):
        try:
            with open(path, 'w', encoding='utf-8', newline='') as handle:
                writer = csv.writer(handle)
                writer.writerow(['city', 'state', 'station_count'])
                for (city, state), count in unmatched_list:
                    writer.writerow([city, state, count])
        except OSError as exc:
            raise CommandError(f'Could not write unmatched report {path}: {exc}') from exc
