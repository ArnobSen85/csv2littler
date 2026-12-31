# csv2littler

[![tests](https://github.com/ArnobSen85/csv2littler/actions/workflows/tests.yml/badge.svg)](https://github.com/ArnobSen85/csv2littler/actions/workflows/tests.yml)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25834186.svg)](https://doi.org/10.5281/zenodo.25834186)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

Converts a surface-observation CSV to little_R, the format that WRFDA's
observation preprocessor (OBSPROC) reads.

    your CSV -> check -> checked CSV -> convert -> little_R -> obsproc.exe -> da_wrfvar.exe

Needs Python 3.9 or newer and nothing else. Tested through a complete WRF and
WRFDA 4.7.1 run: see [the Midhili case](#a-complete-tested-case-cyclone-midhili).

## Install

    git clone https://github.com/ArnobSen85/csv2littler.git
    cd csv2littler
    python3 -m pip install .

If Ubuntu answers `externally-managed-environment`, make a virtual environment
first, then install again:

    python3 -m venv .venv
    source .venv/bin/activate

You can also skip installing: run `python3 -m csv2littler` in this folder
wherever this guide says `csv2littler`.

## Use

    csv2littler check obs.csv
    csv2littler convert obs_checked.csv

1. **`check`** reads your CSV and writes two files. `obs_checked.csv` is a clean
   copy with standard columns and units. `obs_report.txt` says what was read,
   removed or needs a look. Your own file is never changed.
2. Read the report. Fix what it lists, in your CSV or in `obs_checked.csv`.
3. **`convert`** turns the checked CSV into `obs.little_r` and verifies the result.
   It refuses a CSV that has not been checked.

Then put the file name in `obs_gts_filename` in `namelist.obsproc` and run
`obsproc.exe`. `da_wrfvar.exe` reads the file OBSPROC writes, not the little_R file.

| To do this | Use |
|---|---|
| Start from an empty standard CSV | `csv2littler template` |
| Mark which domain each station is in | `check obs.csv --domains namelist.wps` |
| Take positions from a separate station list | `check obs.csv --stations stations.csv` |
| Name a column it did not recognise | `check obs.csv --column temperature="Air T"` |
| Verify a little_R file you already have | `csv2littler verify obs.little_r` |

`csv2littler check --help` lists everything.

## Optional: one bash command between real.exe and wrf.exe

If you like to work from shell scripts, `assimilate.sh` runs the whole chain:
check, convert, OBSPROC, WRFDA (3DVAR) and the boundary update. The two Python
commands above do the check and the conversion inside it. Run it in the folder where
`real.exe` ran, on Linux with WRFDA already compiled:

    mpirun -n 4 ./real.exe
    bash /path/to/csv2littler/assimilate.sh observations.csv --wrfda /path/to/WRFDA
    mpirun -n 4 ./wrf.exe

It reads the date, grid and physics from `wrfinput_d01` and writes the OBSPROC and
WRFDA namelists itself. It stops to ask you if the check finds something. If any
step fails, `wrfinput_d01` and `wrfbdy_d01` stay as they were. If all succeed, they
are replaced, and the originals are kept with `.before_da` at the end of the name.
Running it twice starts again from the originals, so nothing is assimilated twice.

This script is new. It has been tested with WRFDA 4.7.1 on one processor, but not yet in
a full forecast. The Midhili case below was run step by step, without it.

It uses WRFDA's generic background errors (`cv_options=3`). For your own background
errors, run OBSPROC and WRFDA yourself. `bash assimilate.sh --help` lists the options.

## Try it with the example data

    csv2littler check examples/bmd_2024081900.csv --domains examples/namelist.wps -o bmd_checked.csv
    csv2littler convert bmd_checked.csv -o obs.little_r

| File in `examples` | What it is |
|---|---|
| `bmd_2024081900.csv` | Real observations from 43 stations of the Bangladesh Meteorological Department (BMD), 19 August 2024 00 UTC. A small sample to show the tool; ask BMD for data for other uses. The MIT licence does not cover it. |
| `demo_observations.csv`, `demo_stations.csv` | 12 invented stations. One has a deliberate pressure mistake, to show the warning. Not for science. |
| `midhili/` | The complete case described below |
| `namelist.obsproc` | Settings for running OBSPROC on `obs.little_r` from the commands above |
| `namelist.wps` | Example d01 and d02 for `--domains` |

## What your CSV needs

One row per station and time, with a header line. **Write the unit in the
header**, as in `Wind Speed (kt)` or `Time (UTC+6)`. Column names can vary:
`Temp (C)`, `Air Temperature (C)` and `T (C)` all work.

| Quantity | Needed? | Units it reads | In the checked CSV |
|---|---|---|---|
| Station id, name | id yes, name optional | | `station_id`, `station_name` |
| Latitude, longitude | yes | degrees | `latitude_deg`, `longitude_deg` |
| Elevation | strongly recommended | m, ft | `elevation_m` |
| Date and time | yes | UTC, or `UTC+6` in the header | `datetime_utc` |
| Temperature, dew point | at least one of the measurements | C, K, F | `temperature_C`, `dew_point_C` |
| Relative humidity | if there is no dew point | % | `relative_humidity_pct` |
| Wind speed, direction | | m/s, kt, km/h, mph; degrees | `wind_speed_ms`, `wind_direction_deg` |
| Station and sea level pressure | | hPa, Pa, kPa, inHg | `station_pressure_hPa`, `sea_level_pressure_hPa` |
| Precipitation | optional; WRFDA does not use it | mm, in | `precipitation_mm` |

**Missing values:** leave the cell blank. `NA`, `-999`, `-9999` and `-888888` are
also read as missing. A missing value is never turned into 0.

## What the check looks for

| Problem | What happens |
|---|---|
| Wind speed without a unit | Stops, and shows the header to write |
| A date such as 1/8/2024 that could be read two ways | Stops, and asks for `--date-order` |
| Temperature or pressure without a unit | Worked out from the size of the values, and reported |
| Impossible value | Removed and reported |
| Dew point above temperature | Dew point removed and reported |
| No position, unreadable time, or an exact copy of another row | Row left out and listed |
| Latitude and longitude swapped | Row left out and named, when the latitude cannot be real |
| Station pressure, sea level pressure and elevation disagree by more than 5 hPa | Kept, marked `CHECK` |
| No elevation, or a station whose position changes | Kept, marked `CHECK` |
| Two different reports for one station and time | Both kept, marked `CHECK` |
| Station outside every domain (with `--domains`) | Marked `outside`; `convert` leaves it out |

Rows marked `CHECK` are your decision. Correct or delete them in the checked CSV.

## A complete tested case: Cyclone Midhili

`examples/midhili` holds the observations and namelists for 17 November 2023,
00 UTC: 36 stations in Bangladesh, one 15 km domain. The observations come from
NOAA's public Integrated Surface Database (Global Hourly).

    csv2littler check examples/midhili/observations.csv --domains examples/midhili/namelist.wps -o midhili_checked.csv
    csv2littler convert midhili_checked.csv -o midhili.little_r

With a background from WPS and `real.exe` (GFS data), OBSPROC accepted all 36
stations and WRFDA used 149 values. Difference between observations and model (RMSE):

| | Before assimilation | After |
|---|---|---|
| U wind (m/s) | 2.75 | 1.15 |
| V wind (m/s) | 2.75 | 1.87 |
| Temperature (K) | 1.13 | 0.83 |
| Pressure (Pa) | 130 | 114 |
| Humidity (g/kg) | 1.74 | 1.33 |

Two 24-hour forecasts, with and without these observations, were compared with
station reports from the following 24 hours. Over all times, dew point error fell from
1.76 to 1.53 degrees C and wind error from 5.64 to 5.53 m/s. Temperature error did not
change (1.24 degrees C), and sea level pressure error rose from 2.17 to 2.28 hPa. This is one
case with WRFDA's generic background errors (`cv_options=3`). It shows that the
files work, not how much surface observations improve forecasts in general.

## Problems and answers

**OBSPROC cannot find its files.** Run `obsproc.exe` from the folder that holds
`namelist.obsproc`, `obserr.txt` (from `WRFDA/var/obsproc`) and the little_R file.

**WRFDA says the first guess time differs from the analysis date, `an_date = 2002-08-03`.**
It is reading the wrong `namelist.input`, usually the one for `real.exe`. WRFDA
needs its own, with `analysis_date` in `&wrfvar18`.

**OBSPROC reads the file but uses 0 stations.** Either the stations are outside
the domain or their times are outside `time_window_min` to `time_window_max`.
Set `print_gts_read = .TRUE.` and look in `obs_gts_read.diag`: each station is
marked `OUT WINDOW` or `OUT DOMAIN`. If the date there looks cut off, such as
`19000000`, the little_R date is misaligned. `csv2littler verify` finds this.

**I see -888888 or -777777.** These are not misread data. -888888 means "missing"
and -777777 marks the end of a report. OBSPROC and WRFDA skip them. Any other
strange number is a real problem, and `verify` looks for those.

**Some stations are inside d01 but outside d02.** This is normal, and you do not
need to drop d02. Run OBSPROC and WRFDA separately for each domain, with that
domain's grid settings in `namelist.obsproc`. Each run uses the stations inside
its own domain.

**Wind is missing after OBSPROC for calm stations.** OBSPROC treats a wind speed
of exactly 0 as missing. The other variables are still used.

**Station pressure disappears for METAR.** OBSPROC discards it for `FM-15 METAR`
and `FM-16 SPECI` by default. Use the default `FM-12 SYNOP` if yours is a true
station pressure.

## From Python

    from csv2littler import convert_csv, read_standard, write_standard
    checked = write_standard(convert_csv(open("obs.csv", "rb").read()))
    r = read_standard(checked)
    open("obs.little_r", "w", newline="\n").write(r.text)

## Tests

    python -m pytest

Set `OBSPROC_EXE` to a compiled `obsproc.exe` to also test against the real program.

## Citing csv2littler

If csv2littler helps your research, please cite it. Use the **Cite this repository** button on GitHub,
or the DOI [10.5281/zenodo.25834186](https://doi.org/10.5281/zenodo.25834186), which always points to the latest version.

## Help and licence

Found a problem, or have a CSV it cannot read?
[Open an issue](https://github.com/ArnobSen85/csv2littler/issues) and paste the
command, the message, and a few lines of the CSV.

The code is under the MIT licence. Copyright (c) 2026 Arnob Kumar Sen.
