# Changelog

## 0.2.0

- New two-step workflow. `check` reads any CSV and writes a standard, corrected
  CSV and a report. `convert` turns that checked CSV into little_R.
- Units now come from the CSV header, as in `Wind Speed (kt)`. The options
  `--wind-unit`, `--temperature-unit` and `--pressure-unit` are gone.
- `Time (UTC+6)` in the header converts local time to UTC.
- New commands: `verify` (was `--check`) and `template`.
- The check finds exact copies, conflicting reports, stations whose position
  changes, swapped latitude and longitude, and stations outside every domain.
- Optional bash script, `assimilate.sh`, that runs the check, conversion, OBSPROC,
  WRFDA and the boundary update between `real.exe` and `wrf.exe`.
- Fixed: rain is written in cm, as little_R expects. It was written in mm.
  WRFDA does not use rain, so earlier analyses are not affected.
- New example: Cyclone Midhili, 17 November 2023, with public NOAA observations.

## 0.1.0

- First version.
