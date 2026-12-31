"""The little_R file format: one surface report in, fixed-width text out.

The layout follows the READ statements in WRFDA's
var/obsproc/src/module_decoded.F90:

    header   2F20.5, 2A40, 2A40, F20.5, 5I10, 3L10, 2I10, A20, 13(F13.5,I7)
    data     10(F13.5,I7)
    end      10(F13.5,I7), pressure and height set to -777777
    tail     3I7
"""
from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

MISSING = -888888.0
MISSING_QC = -888888
END = -777777.0

HEADER_LEN, DATA_LEN, TAIL_LEN = 600, 200, 21


@dataclass
class Report:
    """One surface report in little_R units (Pa, K, m/s, degrees, m, %), rain in mm."""
    station_id: str
    name: str
    lat: float
    lon: float
    time: datetime                       # UTC
    elevation: Optional[float] = None
    slp: Optional[float] = None
    psfc: Optional[float] = None
    temperature: Optional[float] = None
    dewpoint: Optional[float] = None
    wind_speed: Optional[float] = None
    wind_dir: Optional[float] = None
    rh: Optional[float] = None
    precip: Optional[float] = None
    platform: str = "FM-12 SYNOP"
    source: str = "CSV"
    seq: int = 1


def _text(value: str, width: int = 40) -> str:
    """Plain ASCII, one line, exactly `width` characters."""
    ascii_ = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    ascii_ = " ".join("".join(c if c.isprintable() else " " for c in ascii_).split())
    return ascii_[:width].ljust(width)


def _pair(value: Optional[float]) -> str:
    if value is None:
        return f"{MISSING:13.5f}{MISSING_QC:7d}"
    value = round(value, 5) + 0.0        # + 0.0 turns -0.0 into 0.0
    return f"{value:13.5f}{0:7d}"


def wind_components(speed, direction):
    if speed is None or direction is None:
        return None, None
    rad = math.radians(direction)
    return -speed * math.sin(rad), -speed * math.cos(rad)


def format_report(r: Report) -> str:
    u, v = wind_components(r.wind_speed, r.wind_dir)
    ground = [None] * 13
    ground[0], ground[4], ground[5] = r.slp, r.psfc, None if r.precip is None else r.precip / 10  # mm to cm
    level = [r.psfc, r.elevation, r.temperature, r.dewpoint,
             r.wind_speed, r.wind_dir, u, v, r.rh, None]
    n_valid = sum(x is not None for x in level + [r.slp, r.precip])
    elevation = MISSING if r.elevation is None else r.elevation

    # OBSPROC reads the A20 date field into a 14-character variable, and Fortran
    # then keeps the LAST 14 characters, so the date must be right-justified.
    date = r.time.strftime("%Y%m%d%H%M%S").rjust(20)
    header = (
        f"{r.lat:20.5f}{r.lon:20.5f}"
        f"{_text(r.station_id)}{_text(r.name)}{_text(r.platform)}{_text(r.source)}"
        f"{elevation:20.5f}"
        f"{n_valid:10d}{0:10d}{0:10d}{r.seq:10d}{0:10d}"
        f"{'F':>10}{'F':>10}{'F':>10}"
        f"{MISSING_QC:10d}{MISSING_QC:10d}{date}"
        + "".join(map(_pair, ground))
    )
    data = "".join(map(_pair, level))
    end = f"{END:13.5f}{0:7d}" * 2 + _pair(None) * 8
    tail = f"{n_valid:7d}{0:7d}{0:7d}"
    if (len(header), len(data), len(end), len(tail)) != (
            HEADER_LEN, DATA_LEN, DATA_LEN, TAIL_LEN):
        raise ValueError(f"Station {r.station_id}: a value is too wide for its little_R field")
    return "\n".join((header, data, end, tail)) + "\n"


# little_R unit ranges for surface data: (label, unit, low, high)
_LEVEL = [("pressure", "Pa", 40000, 110000), ("height", "m", -450, 9000),
          ("temperature", "K", 180, 335), ("dew point", "K", 150, 335),
          ("wind speed", "m/s", 0, 115), ("wind direction", "degrees", 0, 360),
          ("u wind", "m/s", -115, 115), ("v wind", "m/s", -115, 115),
          ("relative humidity", "%", 0, 105)]


def _odd_values(header, data):
    """Values that are not the missing marker but cannot be right in their unit."""
    fields = [(*spec, data[20 * i:20 * i + 13]) for i, spec in enumerate(_LEVEL)]
    fields.append(("sea level pressure", "Pa", 85000, 110000, header[340:353]))
    for label, unit, low, high, text in fields:
        try:
            value = float(text)
        except ValueError:
            yield f"{label} {text.strip()!r} is not a number"
            continue
        if abs(value) != 888888 and not low <= value <= high:
            yield f"{label} {value:g} is not possible in {unit}; check the unit"
    try:
        lat, lon = float(header[:20]), float(header[20:40])
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            yield f"position {lat}, {lon} is not on the globe"
        elif lat == 0 and lon == 0:
            yield "position is 0, 0, which usually means it is missing"
    except ValueError:
        yield "latitude or longitude is not a number"


def check_littler(text: str) -> list[str]:
    """Check a surface little_R file the way OBSPROC reads it. Returns problems."""
    problems = []
    lines = text.splitlines()
    if len(lines) % 4:
        problems.append(f"{len(lines)} lines; a surface report has 4, so one is incomplete")
    for start in range(0, len(lines) - 3, 4):
        header, data, end, tail = lines[start:start + 4]
        where = f"Report {start // 4 + 1} (line {start + 1})"
        for label, line, want in (("header", header, HEADER_LEN), ("data", data, DATA_LEN),
                                  ("end", end, DATA_LEN), ("tail", tail, TAIL_LEN)):
            if len(line) != want:
                problems.append(f"{where}: {label} is {len(line)} characters, expected {want}")
        seen = header[320:340][-14:]
        try:
            datetime.strptime(seen, "%Y%m%d%H%M%S")
            if not seen.isdigit():
                raise ValueError
        except ValueError:
            problems.append(f"{where}: OBSPROC would read the date as {seen!r} and drop the report")
        if not header[120:123] == "FM-" or not header[123:126].strip().isdigit():
            problems.append(f"{where}: platform {header[120:132]!r} has no FM code")
        try:
            if float(end[:13]) != END or float(end[20:33]) != END:
                problems.append(f"{where}: the end record does not start with -777777")
        except ValueError:
            problems.append(f"{where}: the end record is not numeric")
        problems += [f"{where}: {p}" for p in _odd_values(header, data)]
    return problems
