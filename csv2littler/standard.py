"""The standard CSV: the checked file that sits between your data and little_R.

One row per station and time. The unit is part of every column name, a blank
cell means missing, and the time is always UTC.
"""
from __future__ import annotations

import csv
import io

from .convert import ConversionError, Options, _read_table, convert_csv

# column, Report field, decimals, needed?, description
COLUMNS = [
    ("station_id", "station_id", None, "required", "Station number, for example the WMO number"),
    ("station_name", "name", None, "optional", "Station name"),
    ("latitude_deg", "lat", 6, "required", "Degrees north, south is negative"),
    ("longitude_deg", "lon", 6, "required", "Degrees east, west is negative"),
    ("elevation_m", "elevation", 2, "recommended", "Station height above sea level, m"),
    ("datetime_utc", "time", None, "required", "UTC, as 2024-08-19T00:00Z"),
    ("temperature_C", "temperature", 2, "measured", "Air temperature, deg C"),
    ("dew_point_C", "dewpoint", 2, "measured", "Dew point, deg C"),
    ("relative_humidity_pct", "rh", 1, "measured", "Relative humidity, %. Not needed if dew point is given"),
    ("wind_speed_ms", "wind_speed", 3, "measured", "Wind speed, m/s"),
    ("wind_direction_deg", "wind_dir", 0, "measured", "Direction the wind comes from, degrees"),
    ("station_pressure_hPa", "psfc", 2, "measured", "Pressure at station height, hPa"),
    ("sea_level_pressure_hPa", "slp", 2, "measured", "Pressure reduced to sea level, hPa"),
    ("precipitation_mm", "precip", 2, "optional", "Rain, mm. Stored in little_R, not used by WRFDA"),
]
NAMES = [c[0] for c in COLUMNS]
SCALE = {"temperature": lambda v: v - 273.15, "dewpoint": lambda v: v - 273.15,
         "psfc": lambda v: v / 100, "slp": lambda v: v / 100}


def _write(rows):
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows(rows)
    return out.getvalue()


def write_standard(result, domains=None) -> str:
    """A checked CSV from a Result. With domains, adds the innermost domain of each station."""
    rows = [NAMES + (["domain"] if domains else []) + ["remarks"]]
    for r, had, remarks in zip(result.reports, result.measured, result.remarks):
        row = []
        for _, name, decimals, _, _ in COLUMNS:
            v = getattr(r, name)
            if name == "time":
                v = v.strftime("%Y-%m-%dT%H:%MZ" if not v.second else "%Y-%m-%dT%H:%M:%SZ")
            elif decimals is not None:
                v = "" if v is None or name not in had | {"lat", "lon", "elevation"} else \
                    f"{SCALE.get(name, float)(v) + 0.0:.{decimals}f}"
            row.append(v)
        if domains:
            row.append(domain_of(r, domains))
        rows.append(row + ["; ".join(remarks)])
    return _write(rows)


def domain_of(report, domains):
    inside = [n for i, n in enumerate(domains.names(), 1) if domains.inside(report.lat, report.lon, i)]
    return inside[-1] if inside else "outside"


def read_standard(data, platform="FM-12 SYNOP"):
    """Read a checked CSV. Refuses a file that has not been through the check."""
    header, _, _ = _read_table(data)
    absent = [c[0] for c in COLUMNS if c[3] == "required" and c[0] not in header]
    if absent:
        raise ConversionError("This is not a checked CSV (no " + ", ".join(absent) + " column). "
                              "Run 'csv2littler check' on it first.")
    return convert_csv(data, Options(platform=platform))


def template() -> str:
    """An empty standard CSV with two example rows."""
    return _write([NAMES,
                   ["10001", "Example Town", "23.7000", "90.3000", "8", "2024-08-19T00:00Z", "27.2", "26.0", "",
                    "2.1", "180", "1001.5", "1002.4", ""],
                   ["10002", "Example Hill", "24.9000", "91.9000", "35", "2024-08-19T00:00Z", "26.4", "", "94",
                    "0", "0", "", "1002.0", "12"]])
