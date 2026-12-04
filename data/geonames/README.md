# GeoNames US postal codes

`us-postal-codes.zip` is the unmodified GeoNames postal code export for the
United States. It is used by `manage.py load_fuel_stations` to geocode truck
stops offline by (city, state). No network access is needed at load time.

| Field | Value |
| --- | --- |
| Source URL | https://download.geonames.org/export/zip/US.zip |
| Downloaded | 2026-12-04 (server Last-Modified: Fri, 04 Dec 2026 03:01:08 GMT) |
| Size | 634328 bytes |
| SHA-256 | `4e4d5f841346b6f993d89a9e58fbd8ddea0182f23b014b09134f1a9c028ebaa3` |
| Members | `readme.txt` (2893 bytes), `US.txt` (2668858 bytes, 41490 rows) |

`US.txt` is UTF-8, tab separated, without a header. Columns:
country code, postal code, place name, admin name1 (state name),
admin code1 (state code), admin name2 (county), admin code2, admin name3,
admin code3, latitude, longitude, accuracy.

Note: this is the *postal code* export (`export/zip/`), not the much larger
`export/dump/US.zip` gazetteer dump.

To refresh, download the file again, save it here as `us-postal-codes.zip`,
update the table above and rerun `python manage.py load_fuel_stations`.

## Licence and attribution

Data © GeoNames, geonames.org, CC BY 4.0
(https://creativecommons.org/licenses/by/4.0/).
