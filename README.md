# csv2littler

Converts a surface-observation CSV to little_R, the format that WRFDA's
observation preprocessor (OBSPROC) reads.

    station CSV  ->  csv2littler  ->  obsproc.exe  ->  da_wrfvar.exe

Needs Python 3.9 or newer and nothing else. The output was tested by running it
through OBSPROC compiled from the WRF 4.8.1 source.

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

    csv2littler obs.csv --wind-unit kt -o obs.little_r

Then put the file name in `obs_gts_filename` in `namelist.obsproc` and run
`obsproc.exe`. `da_wrfvar.exe` reads the file OBSPROC writes, not the little_R file.

| To do this | Add |
|---|---|
| Convert local times to UTC (Bangladesh) | `--utc-offset 6` |
| Take positions from a separate station list | `--stations stations.csv` |
| Name a column it did not recognise | `--column temperature="Air T"` |
| See which stations are in d01, d02, ... | `--domains namelist.wps` |
| Check a little_R file you already have | `csv2littler --check obs.little_r` |

`csv2littler --help` lists everything.

## Try it with the example data

    csv2littler examples/bmd_2024081900.csv --wind-unit kt --domains examples/namelist.wps -o obs.little_r

| File in `examples` | What it is |
|---|---|
| `bmd_2024081900.csv` | Real observations from 43 stations of the Bangladesh Meteorological Department (BMD), 19 August 2024 00 UTC. A small sample to show the tool; ask BMD for data for other uses. The MIT licence does not cover it. |
| `demo_observations.csv`, `demo_stations.csv` | 12 invented stations. One has a deliberate pressure mistake, to show the warning. Not for science. |
| `namelist.obsproc` | Settings for running OBSPROC on `obs.little_r` from the command above |
| `namelist.wps` | Example d01 and d02 for `--domains` |

## What the CSV needs

One row per station and time, with a header line. Latitude, longitude (or a
station list), time, and at least one of temperature, dew point, relative
humidity, wind, station pressure or sea level pressure. Elevation is strongly
recommended. Units can be written in the header, as in `Wind Speed (knots)`.

## How it treats your data

| Quantity | Written as | If the unit is not in the header |
|---|---|---|
| Temperature, dew point | K | worked out from the size of the values, and reported |
| Pressure | Pa | worked out from the size of the values, and reported |
| Wind speed | m/s | it asks you |
| Time | UTC | read as UTC, and reported |
| Elevation | m | read as m |

- It asks when a date such as 1/8/2024 could be 1 August or 8 January.
- Blank cells and impossible values are written as missing, and never as 0.
- Rows with no position or time are skipped and listed.
- Relative humidity is computed from temperature and dew point, or the reverse,
  if one is absent.
- It warns when station pressure, sea level pressure and elevation disagree by
  more than 5 hPa.

## Problems and answers

**OBSPROC reads the file but uses 0 stations.** Either the stations are outside
the domain or their times are outside `time_window_min` to `time_window_max`.
Set `print_gts_read = .TRUE.` and look in `obs_gts_read.diag`: each station is
marked `OUT WINDOW` or `OUT DOMAIN`. If the date there looks cut off, such as
`19000000`, the little_R date is misaligned. `--check` finds this.

**I see -888888 or -777777.** These are not misread data. -888888 means "missing"
and -777777 marks the end of a report. OBSPROC and WRFDA skip them. Any other
strange number is a real problem, and `--check` looks for those.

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

    from csv2littler import convert_csv, Options
    r = convert_csv(open("obs.csv", "rb").read(), Options(wind_unit="kt"))
    open("obs.little_r", "w", newline="\n").write(r.text)
    print(r.notes, r.warnings, r.skipped)

## Tests

    python -m pytest

Set `OBSPROC_EXE` to a compiled `obsproc.exe` to also test against the real program.

## Help and licence

Found a problem, or have a CSV it cannot read?
[Open an issue](https://github.com/ArnobSen85/csv2littler/issues) and paste the
command, the message, and a few lines of the CSV.

The code is under the MIT licence. Copyright (c) 2026 Arnob Kumar Sen.
