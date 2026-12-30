"""Read an observation CSV, check it, and build little_R reports.

Standard library only, so the same code can run from Python, a command line or
in the browser. Anything that cannot be worked out safely (wind unit, day/month
order) raises ConversionError instead of being guessed.
"""
from __future__ import annotations

import csv
import io
import math
import re
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

from .littler import Report, format_report


class ConversionError(ValueError):
    """The file cannot be converted without a decision or a fix from the user.

    `need` names the Options field that would settle it, when there is one.
    """

    def __init__(self, message, need=None):
        super().__init__(message)
        self.need = need


@dataclass
class Options:
    wind_unit: Optional[str] = None         # 'm/s', 'kt', 'km/h', 'mph'
    temperature_unit: Optional[str] = None  # 'C', 'K', 'F'
    pressure_unit: Optional[str] = None     # 'hPa', 'Pa', 'kPa', 'inHg'
    date_order: Optional[str] = None        # 'DMY', 'MDY', 'YMD'
    utc_offset: Optional[float] = None      # hours ahead of UTC, 6 for Bangladesh
    platform: str = "FM-12 SYNOP"
    source: str = "CSV"
    columns: dict = field(default_factory=dict)  # {'temperature': 'my header'}


@dataclass
class Result:
    text: str
    reports: list
    columns: dict       # field -> CSV header used
    notes: list         # what was assumed
    warnings: list      # what needs a look
    skipped: list       # (CSV line, reason)


ALIASES = {
    "station_id": "stationid stnid stid wmoid wmo stationnumber stationno stationcode station id icao",
    "name": "stationname stnname name site location",
    "lat": "lat latitude",
    "lon": "lon long longitude lng",
    "elevation": "altitude elevation elev alt alti height stationelevation stationheight stationaltitude",
    "datetime": "timeofobs datetime dateandtime timestamp validtime observationtime obstime time date valid",
    "clock": "time hourminute hhmm obshour clock",
    "year": "year yyyy", "month": "month mon mm", "day": "day dd",
    "hour": "hour hh hr", "minute": "minute min mi",
    "temperature": "temperature temp airtemperature airtemp drybulb drybulbtemperature t tem t2m tmpc tmpf",
    "dewpoint": "dewpointtemperature dewpoint dewpointtemp dpt td dewp dwpt d2m dwpc dwpf",
    "rh": "rh relativehumidity humidity rhu relh",
    "wind_speed": "windspeed wspd ws ff wins spd wind windspd ws10 sknt",
    "wind_dir": "winddirection winddir wdir wd dd wind_dir wind_direction wind drct dir",
    "psfc": "stationlevelpressure stationpressure surfacepressure psfc prs pressure stnp slevp",
    "slp": "sealevelpressure meansealevelpressure mslp slp msl prssea pmsl qff",
    "precip": "precipitation precip rain rainfall pre1h rr",
}

UNIT_WORDS = {
    "ms": "m/s", "mps": "m/s", "ms1": "m/s", "kt": "kt", "kts": "kt", "knot": "kt", "knots": "kt",
    "kmh": "km/h", "kph": "km/h", "kmph": "km/h", "kmhr": "km/h", "mph": "mph",
    "c": "C", "degc": "C", "celsius": "C", "k": "K", "kelvin": "K",
    "f": "F", "degf": "F", "fahrenheit": "F",
    "hpa": "hPa", "mb": "hPa", "mbar": "hPa", "millibar": "hPa", "pa": "Pa", "kpa": "kPa", "inhg": "inHg",
    "m": "m", "ft": "ft", "feet": "ft", "mm": "mm", "in": "in", "inch": "in", "inches": "in",
    "deg": "deg", "degree": "deg", "degrees": "deg", "percent": "%", "utc": "UTC", "gmt": "UTC", "z": "UTC",
}
UNITS_FOR = {
    "wind_speed": {"m/s": 1.0, "kt": 1852 / 3600, "km/h": 1 / 3.6, "mph": 0.44704},
    "pressure": {"hPa": 100.0, "Pa": 1.0, "kPa": 1000.0, "inHg": 3386.389},
    "elevation": {"m": 1.0, "ft": 0.3048},
    "precip": {"mm": 1.0, "in": 25.4},
}
# Headers that state their unit by name (Iowa Mesonet style)
NAMED_UNITS = {"sknt": "kt", "tmpc": "C", "dwpc": "C", "tmpf": "F", "dwpf": "F"}

# Limits in little_R units. Values outside are treated as missing and reported.
LIMITS = {
    "temperature": (180.0, 335.0), "dewpoint": (150.0, 310.0), "rh": (0.0, 100.0),
    "wind_speed": (0.0, 115.0), "wind_dir": (0.0, 360.0),
    "psfc": (40000.0, 110000.0), "slp": (85000.0, 110000.0),
    "elevation": (-450.0, 9000.0), "precip": (0.0, 2000.0),
}
LABEL = {"temperature": "temperature", "dewpoint": "dew point", "rh": "relative humidity",
         "wind_speed": "wind speed", "wind_dir": "wind direction", "psfc": "station pressure",
         "slp": "sea level pressure", "elevation": "elevation", "precip": "precipitation"}
BLANK = {"", "na", "n/a", "nan", "null", "none", "m", "-", "--", "missing", "nil"}


# ---------------------------------------------------------------- reading

def _decode(data) -> str:
    if isinstance(data, str):
        return data.lstrip("\ufeff")
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")


def _read_table(data):
    text = _decode(data)
    first = next((ln for ln in text.splitlines() if ln.strip()), "")
    delim = max(",;\t|", key=first.count)
    rows = csv.reader(io.StringIO(text), delimiter=delim)
    header, body = None, []
    for row in rows:
        if not any(c.strip() for c in row):
            continue
        if header is None:
            header = [h.strip() for h in row]
        else:
            body.append((rows.line_num, [c.strip() for c in row] + [""] * (len(header) - len(row))))
    if not header or not body:
        raise ConversionError("The file has no data rows under its header line.")
    return header, body, delim != ","


def _key(text):
    return re.sub(r"[^a-z0-9%]", "", text.lower())


def _split_header(h):
    """'Wind Speed (knots)' -> ('windspeed', 'kt')"""
    m = re.match(r"^(.*?)[\s_]*[\(\[](.*?)[\)\]]\s*$", h)
    if m and m.group(1).strip():
        return _key(m.group(1)), "%" if m.group(2).strip() == "%" else UNIT_WORDS.get(_key(m.group(2)))
    parts = re.split(r"[\s_]+", h.strip())
    if len(parts) > 1 and _key(parts[-1]) in UNIT_WORDS and len(_key("".join(parts[:-1]))) > 1:
        return _key("".join(parts[:-1])), UNIT_WORDS[_key(parts[-1])]
    return _key(h), NAMED_UNITS.get(_key(h))


def _match_columns(header, wanted):
    split = [_split_header(h) for h in header]
    found, units = {}, {}
    for name, col in wanted.items():
        if name not in ALIASES:
            raise ConversionError(f"Unknown field {name!r}. Fields: {', '.join(ALIASES)}.")
        if col not in header:
            raise ConversionError(f"Column {col!r} is not in the file. Columns: {', '.join(header)}.")
        found[name] = header.index(col)
    keys = [k for k, _ in split]
    if "date" in keys and "time" in keys and "datetime" not in found:   # separate columns
        found["datetime"] = keys.index("date")
        found.setdefault("clock", keys.index("time"))
    for name, aliases in ALIASES.items():
        if name in found:
            continue
        for alias in aliases.split():
            i = next((i for i, (k, _) in enumerate(split) if k == alias and i not in found.values()), None)
            if i is not None:
                found[name] = i
                break
    for name, i in found.items():
        units[name] = split[i][1]
    return found, units


# ---------------------------------------------------------------- values

def _number(cell, decimal_comma):
    if cell.lower() in BLANK:
        return None
    if decimal_comma:
        cell = cell.replace(",", ".")
    try:
        value = float(cell)
    except ValueError:
        return "bad"
    if not math.isfinite(value) or value in (-888888.0, -777777.0, -9999.0, -999.0, -999.9, -99999.0):
        return None
    return value


def _guess_temperature(values):
    mid = statistics.median(values)
    return "K" if mid > 170 else "F" if mid > 55 else "C"


def _guess_pressure(values):
    mid = statistics.median(values)
    for unit, low, high in (("Pa", 40000, 110000), ("hPa", 400, 1100), ("kPa", 40, 110), ("inHg", 12, 33)):
        if low <= mid <= high:
            return unit
    return None


def _to_kelvin(v, unit):
    return {"K": v, "C": v + 273.15, "F": (v - 32) / 1.8 + 273.15}[unit]


def _vapour(t):
    c = t - 273.15
    return 6.112 * math.exp(17.67 * c / (c + 243.5))


def _dewpoint(t, rh):
    ln = math.log(max(rh, 0.1) / 100 * _vapour(t) / 6.112)
    return 243.5 * ln / (17.67 - ln) + 273.15


# ---------------------------------------------------------------- time

_YMD = re.compile(r"^(\d{4})[-/.]?(\d{1,2})[-/.]?(\d{1,2})(?!\d)|^(\d{4})(\d{2})(\d{2})")
_DM = re.compile(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})(?!\d)")
_DMON = re.compile(r"^(\d{1,2})[-/ .]([A-Za-z]{3})[A-Za-z]*[-/ .,]+(\d{4})")
_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()


def _date_order(values, option):
    if option:
        if option not in ("DMY", "MDY", "YMD"):
            raise ConversionError("date_order must be 'DMY', 'MDY' or 'YMD'.")
        return option
    pairs = [(int(m[1]), int(m[2])) for m in map(_DM.match, values) if m]
    if not pairs:
        return "YMD"
    day_first, month_first = any(a > 12 for a, _ in pairs), any(b > 12 for _, b in pairs)
    if day_first and month_first:
        raise ConversionError("The dates mix day/month and month/day order. Fix the file first.")
    if not day_first and not month_first:
        if all(a == b for a, b in pairs):
            return "DMY"
        example = next(v for v in values if _DM.match(v))
        raise ConversionError(f"The date {example!r} could be day/month or month/day. Set date_order to 'DMY' or 'MDY'.", need="date_order")
    return "DMY" if day_first else "MDY"


def _parse_time(value, order):
    """Return (naive datetime, had_timezone) or None."""
    value = value.strip()
    if re.fullmatch(r"\d{10}|\d{12}|\d{14}", value):
        value = f"{value[:4]}-{value[4:6]}-{value[6:8]} {value[8:10]}:{value[10:12] or '00'}:{value[12:] or '00'}"
    m = _DM.match(value)
    try:
        if m:
            a, b, y = int(m[1]), int(m[2]), int(m[3])
            y += 2000 if y < 100 else 0
            day, month = (a, b) if order != "MDY" else (b, a)
        elif (m := _DMON.match(value)):
            day, month, y = int(m[1]), _MONTHS.index(m[2].lower()) + 1, int(m[3])
        elif (m := _YMD.match(value)):
            y, month, day = (int(g) for g in m.groups() if g)
        else:
            return None
        rest = value[m.end():].strip(" T,_")
        zone = None
        z = re.search(r"(Z|UTC|GMT|[+-]\d{2}:?\d{2})$", rest, re.I)
        if z:
            tail = z[1].upper()
            zone = 0 if tail[0] in "ZUG" else (1 if tail[0] == "+" else -1) * (int(tail[1:3]) * 60 + int(tail[-2:]))
            rest = rest[:z.start()].strip()
        h = mi = s = 0
        if rest:
            c = re.fullmatch(r"(\d{1,2}):?(\d{2})?(?::?(\d{2})(?:\.\d+)?)?\s*([AP]M)?", rest, re.I)
            if not c:
                return None
            h, mi, s = int(c[1]), int(c[2] or 0), int(c[3] or 0)
            if c[4]:
                h = h % 12 + (12 if c[4].upper() == "PM" else 0)
        t = datetime(y, month, day) + timedelta(hours=h, minutes=mi, seconds=s)
        if h > 24 or mi > 59 or s > 59:
            return None
        return (t - timedelta(minutes=zone), True) if zone is not None else (t, False)
    except (ValueError, OverflowError):
        return None


# ---------------------------------------------------------------- main

def convert_csv(data, options: Optional[Options] = None, stations=None) -> Result:
    """Convert CSV content (bytes or str) to little_R.

    `stations` is an optional station list CSV. It fills in name, latitude,
    longitude and elevation by station id where the observations lack them.
    """
    opt = options or Options()
    header, rows, dec = _read_table(data)
    col, unit = _match_columns(header, opt.columns)
    notes, warnings, skipped = [], [], []

    def cell(row, name):
        return row[col[name]] if name in col else ""

    lookup = {}
    if stations is not None:
        s_header, s_rows, s_dec = _read_table(stations)
        s_col, s_unit = _match_columns(s_header, {})
        if "station_id" not in s_col or "station_id" not in col:
            raise ConversionError("A station list needs a station id column in both files.")
        factor = UNITS_FOR["elevation"].get(s_unit.get("elevation"), 1.0)
        for _, r in s_rows:
            entry = {k: _number(r[s_col[k]], s_dec) for k in ("lat", "lon", "elevation") if k in s_col}
            entry = {k: v for k, v in entry.items() if isinstance(v, float)}
            if "elevation" in entry:
                entry["elevation"] *= factor
            if "name" in s_col:
                entry["name"] = r[s_col["name"]]
            lookup[_clean_id(r[s_col["station_id"]])] = entry

    # --- required columns
    has_parts = all(k in col for k in ("year", "month", "day"))
    if "datetime" not in col and not has_parts:
        raise ConversionError(f"No date/time column found. Columns: {', '.join(header)}.")
    for k in ("lat", "lon"):
        if k not in col and not lookup:
            raise ConversionError(f"No {'latitude' if k == 'lat' else 'longitude'} column found. "
                                  "Add it, or give a station list.")
    measured = [k for k in ("temperature", "dewpoint", "rh", "wind_speed", "psfc", "slp") if k in col]
    if not measured:
        raise ConversionError(f"No weather columns recognised. Columns: {', '.join(header)}.")

    # --- numbers
    raw = {}
    for k in ("lat", "lon", *LIMITS):
        if k in col:
            raw[k] = [_number(r[col[k]], dec) for _, r in rows]
            bad = [r[col[k]] for (_, r), v in zip(rows, raw[k]) if v == "bad"]
            if bad:
                warnings.append(f"{header[col[k]]}: {len(bad)} value(s) are not numbers and were treated "
                                f"as missing, for example {bad[0]!r}.")
            raw[k] = [None if v == "bad" else v for v in raw[k]]

    def pick_unit(kind, option, fields, allowed, guess):
        values = [v for f in fields for v in raw.get(f, []) if v is not None]
        if not values:
            return None
        if option:
            if option not in allowed:
                raise ConversionError(f"{kind} unit must be one of: {', '.join(allowed)}.")
            return option
        stated = {unit[f] for f in fields if f in raw and unit.get(f) in allowed}
        if len(stated) == 1:
            return stated.pop()
        guessed = guess(values)
        if guessed is None:
            raise ConversionError(f"The {kind} unit is not stated in the file. "
                                  f"Set it to one of: {', '.join(allowed)}.",
                                  need={"wind speed": "wind_unit", "temperature": "temperature_unit"}.get(kind, "pressure_unit"))
        notes.append(f"{kind.capitalize()} unit not stated; read as {guessed} from the size of the values.")
        return guessed

    t_unit = pick_unit("temperature", opt.temperature_unit, ("temperature", "dewpoint"), ("C", "K", "F"), _guess_temperature)
    w_unit = pick_unit("wind speed", opt.wind_unit, ("wind_speed",), tuple(UNITS_FOR["wind_speed"]), lambda v: None)
    p_unit = {}
    for f in ("psfc", "slp"):
        p_unit[f] = pick_unit(f"{LABEL[f]}", opt.pressure_unit, (f,), tuple(UNITS_FOR["pressure"]), _guess_pressure)

    def convert(k, v):
        if k in ("temperature", "dewpoint"):
            return _to_kelvin(v, t_unit)
        if k in ("psfc", "slp"):
            return v * UNITS_FOR["pressure"][p_unit[k]]
        if k == "wind_speed":
            return v * UNITS_FOR["wind_speed"][w_unit]
        if k in ("elevation", "precip"):
            return v * UNITS_FOR[k].get(unit.get(k), 1.0)
        return v

    # --- times
    def time_text(r):
        if has_parts and "datetime" not in col:
            y, mo, d = (cell(r, k) for k in ("year", "month", "day"))
            hour, minute = cell(r, "hour") or "0", cell(r, "minute") or "0"
            try:
                return f"{int(float(y)):04d}-{int(float(mo)):02d}-{int(float(d)):02d} {int(float(hour)):02d}:{int(float(minute)):02d}"
            except ValueError:
                return ""
        text = cell(r, "datetime")
        clock = cell(r, "clock") or cell(r, "hour")
        if clock and not re.search(r"\d[ T_]+\d{1,2}(:?\d{2})?", text) and not re.fullmatch(r"\d{10,14}", text):
            if re.fullmatch(r"\d{3}", clock):
                clock = "0" + clock
            text = f"{text} {clock}"
        return text

    times = [time_text(r) for _, r in rows]
    order = _date_order(times, opt.date_order)
    if any(map(_DM.match, times)):
        notes.append(f"Dates read as {'day/month/year' if order == 'DMY' else 'month/day/year'}.")
    states_utc = "datetime" in col and unit.get("datetime") == "UTC"
    zoned = False

    out_of_range, reports, seen = {}, [], {}
    for n, (line, r) in enumerate(rows):
        sid = _clean_id(cell(r, "station_id"))
        extra = lookup.get(sid, {})
        val = {}
        for k in ("lat", "lon"):
            val[k] = raw[k][n] if k in raw else None
            if val[k] is None:
                val[k] = extra.get(k)
        if val["lat"] is None or val["lon"] is None:
            skipped.append((line, f"{sid or 'station'}: no latitude/longitude"))
            continue
        if not -90 <= val["lat"] <= 90 or not -180 <= val["lon"] <= 360:
            skipped.append((line, f"{sid or 'station'}: position {val['lat']}, {val['lon']} is not on the globe"))
            continue
        if val["lon"] > 180:
            val["lon"] -= 360
        if val["lat"] == 0 and val["lon"] == 0:
            skipped.append((line, f"{sid or 'station'}: position is 0, 0, which usually means it is missing"))
            continue
        parsed = _parse_time(times[n], order)
        if parsed is None:
            skipped.append((line, f"{sid or 'station'}: cannot read the time {times[n]!r}"))
            continue
        when, has_zone = parsed
        zoned = zoned or has_zone
        if not has_zone and opt.utc_offset:
            when -= timedelta(hours=opt.utc_offset)

        for k, (low, high) in LIMITS.items():
            v = raw[k][n] if k in raw else None
            if v is not None:
                v = convert(k, v)
                if not low <= v <= high:
                    out_of_range.setdefault(k, []).append(sid or f"line {line}")
                    v = None
            val[k] = v
        if val["elevation"] is None:
            val["elevation"] = extra.get("elevation")

        t, td = val["temperature"], val["dewpoint"]
        if t is not None and td is not None and td > t:
            if td - t > 0.1:
                warnings.append(f"{sid}: dew point is above temperature; dew point treated as missing.")
                td = None
            else:
                td = t
        if val["rh"] is None and t is not None and td is not None:
            val["rh"] = min(100.0, 100 * _vapour(td) / _vapour(t))
        elif td is None and t is not None and val["rh"] is not None:
            td = min(t, _dewpoint(t, val["rh"]))
        val["dewpoint"] = td

        if all(val[k] is None for k in ("temperature", "dewpoint", "rh", "wind_speed", "psfc", "slp")):
            skipped.append((line, f"{sid or 'station'}: no usable measurements"))
            continue

        # Station pressure, sea level pressure and elevation should agree.
        if None not in (val["psfc"], val["slp"], val["elevation"]):
            mean_t = (t or 288.15) + 0.00325 * val["elevation"]
            expected = val["psfc"] * math.exp(9.80665 * val["elevation"] / (287.05 * mean_t))
            gap = (val["slp"] - expected) / 100
            if abs(gap) > 5:
                warnings.append(f"{sid}: station pressure {val['psfc'] / 100:.1f} hPa at {val['elevation']:g} m implies "
                                f"{expected / 100:.1f} hPa at sea level, but the file says {val['slp'] / 100:.1f}. "
                                "Check the pressure or the elevation.")
        if (sid, when) in seen and sid:
            warnings.append(f"{sid}: more than one report for {when:%Y-%m-%d %H:%M} (lines {seen[sid, when]} and {line}).")
        seen.setdefault((sid, when), line)
        if not 1900 <= when.year < 2100:
            skipped.append((line, f"{sid or 'station'}: year {when.year} is outside what OBSPROC accepts"))
            continue
        name = cell(r, "name") or extra.get("name", "")
        reports.append(Report(station_id=sid or name or f"OBS{len(reports) + 1:05d}", name=name or sid,
                              time=when, platform=opt.platform, source=opt.source, seq=len(reports) + 1,
                              **{k: v for k, v in val.items()}))

    for k, ids in out_of_range.items():
        warnings.append(f"{LABEL[k].capitalize()}: {len(ids)} value(s) outside the possible range were treated "
                        f"as missing ({', '.join(ids[:5])}{', ...' if len(ids) > 5 else ''}).")
    no_elev = [r.station_id for r in reports if r.elevation is None]
    if no_elev:
        warnings.append(f"{len(no_elev)} report(s) have no elevation ({', '.join(no_elev[:5])}).")
    if opt.platform.startswith(("FM-15", "FM-16")) and any(r.psfc is not None for r in reports):
        warnings.append("OBSPROC drops the station pressure of METAR and SPECI reports; use FM-12 SYNOP to keep it.")
    if not zoned and not states_utc:
        notes.append("No time zone stated; times read as UTC." if not opt.utc_offset
                     else f"Times converted from UTC{opt.utc_offset:+g} to UTC.")
    if not reports:
        raise ConversionError("No row could be converted. First problem, line %d: %s." % skipped[0])
    return Result(text="".join(map(format_report, reports)), reports=reports,
                  columns={k: header[i] for k, i in col.items()},
                  notes=notes, warnings=warnings, skipped=skipped)


def _clean_id(text):
    return re.sub(r"\.0+$", "", text.strip())
