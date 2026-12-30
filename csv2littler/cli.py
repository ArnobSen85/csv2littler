"""The csv2littler command."""
from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from pathlib import Path

from . import __version__
from .convert import ALIASES, ConversionError, Options, convert_csv
from .domains import NamelistError, read_wps
from .littler import check_littler

EXAMPLES = """\
examples:
  csv2littler obs.csv --wind-unit kt
  csv2littler obs.csv -o obs.little_r --wind-unit m/s --utc-offset 6
  csv2littler obs.csv --wind-unit kt --stations stations.csv
  csv2littler obs.csv --wind-unit kt --domains namelist.wps
  csv2littler obs.csv --column temperature="Air T" --column slp=PMER
  csv2littler --check obs.little_r

fields for --column:
  """ + ", ".join(ALIASES) + """

Next step: set obs_gts_filename in namelist.obsproc to the new file and run
obsproc.exe. da_wrfvar.exe reads what OBSPROC writes, not the little_R file.
"""

ASK = {
    "wind_unit": ("Which unit is the wind speed in?", ["m/s", "kt", "km/h", "mph"]),
    "date_order": ("Which order are the dates in? DMY is day first, MDY is month first.", ["DMY", "MDY"]),
}


def _parser():
    p = argparse.ArgumentParser(
        prog="csv2littler", epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Convert a surface-observation CSV to little_R for WRF Data Assimilation (OBSPROC).")
    p.add_argument("csv", nargs="?", help="observation CSV file")
    p.add_argument("-o", "--output", help="output file (default: the CSV name with .little_r)")
    p.add_argument("--wind-unit", choices=["m/s", "kt", "km/h", "mph"])
    p.add_argument("--temperature-unit", choices=["C", "K", "F"])
    p.add_argument("--pressure-unit", choices=["hPa", "Pa", "kPa", "inHg"])
    p.add_argument("--date-order", choices=["DMY", "MDY", "YMD"], help="order used in dates such as 1/8/2024")
    p.add_argument("--utc-offset", type=float, metavar="HOURS",
                   help="hours the CSV times are ahead of UTC, 6 for Bangladesh (default: times are UTC)")
    p.add_argument("--stations", metavar="CSV", help="station list that fills in missing positions, by station id")
    p.add_argument("--column", action="append", default=[], metavar="FIELD=HEADER",
                   help="use this CSV column for a field; repeat as needed")
    p.add_argument("--platform", default="FM-12 SYNOP", help="report type (default: %(default)s)")
    p.add_argument("--domains", metavar="NAMELIST.WPS", help="report which stations are inside d01, d02, ...")
    p.add_argument("--check", metavar="FILE", help="check an existing little_R file and stop")
    p.add_argument("--version", action="version", version=f"csv2littler {__version__}")
    return p


def _say(text=""):
    print(text, file=sys.stderr)


def _ask(need):
    question, choices = ASK[need]
    _say(question)
    for n, c in enumerate(choices, 1):
        _say(f"  {n}. {c}")
    while True:
        _say("Type the number or the name:")
        answer = input().strip()
        if answer.isdigit() and 1 <= int(answer) <= len(choices):
            return choices[int(answer) - 1]
        for c in choices:
            if answer.lower() == c.lower():
                return c


def _some(names, limit=8):
    return ", ".join(names[:limit]) + (f" and {len(names) - limit} more" if len(names) > limit else "")


def _report_domains(domains, reports):
    stations = {}
    for r in reports:
        stations.setdefault((r.station_id, r.lat, r.lon), r)
    _say("\nStations inside each domain:")
    for n, name in enumerate(domains.names(), 1):
        out = [r.station_id for r in stations.values() if not domains.inside(r.lat, r.lon, n)]
        _say(f"  {name}: {len(stations) - len(out)} of {len(stations)}"
             + (f"; outside: {_some(out)}" if out else ""))
    _say("  A station outside d02 can still be used in d01. Run OBSPROC and WRFDA for each\n"
         "  domain with that domain's settings; each run ignores the stations outside it.")


def _check(path):
    problems = check_littler(Path(path).read_text("ascii", "replace"))
    for p in problems[:20]:
        _say(f"  {p}")
    if len(problems) > 20:
        _say(f"  ... and {len(problems) - 20} more")
    _say(f"{path}: {len(problems)} problem(s) found." if problems else f"{path}: no problems found.")
    return 1 if problems else 0


def _convert(args):
    source = Path(args.csv)
    output = Path(args.output) if args.output else source.with_suffix(".little_r")
    columns = {}
    for item in args.column:
        name, sep, head = item.partition("=")
        if not sep:
            raise ConversionError(f"--column needs FIELD=HEADER, not {item!r}.")
        columns[name.strip()] = head.strip()
    options = Options(wind_unit=args.wind_unit, temperature_unit=args.temperature_unit,
                      pressure_unit=args.pressure_unit, date_order=args.date_order,
                      utc_offset=args.utc_offset, platform=args.platform, columns=columns)
    data = source.read_bytes()
    stations = Path(args.stations).read_bytes() if args.stations else None
    domains = read_wps(Path(args.domains).read_text("utf-8", "replace")) if args.domains else None
    for other in (args.csv, args.stations, args.domains):
        if other and output.exists() and os.path.samefile(output, other):
            raise ConversionError(f"The output would overwrite {other}. Choose another name with -o.")

    while True:
        try:
            result = convert_csv(data, options, stations)
            break
        except ConversionError as e:
            if e.need not in ASK:
                raise
            if not sys.stdin.isatty():
                raise ConversionError(f"{e} Use --{e.need.replace('_', '-')}.") from None
            setattr(options, e.need, _ask(e.need))

    # newline="\n": Fortran compilers on Linux may not accept Windows line endings
    with open(output, "w", encoding="ascii", newline="\n") as f:
        f.write(result.text)

    _say("Columns used:")
    for name, head in result.columns.items():
        _say(f"  {name:12s} <- {head}")
    for title, items in (("Assumed", result.notes), ("Please check", result.warnings),
                         ("Rows skipped", [f"line {n}: {why}" for n, why in result.skipped])):
        if items:
            _say(f"\n{title}:")
            for item in items[:20]:
                _say(f"  {item}")
            if len(items) > 20:
                _say(f"  ... and {len(items) - 20} more")
    if domains:
        _report_domains(domains, result.reports)
    times = Counter(r.time for r in result.reports)
    first, last = min(times), max(times)
    _say(f"\nWrote {len(result.reports)} reports to {output}.")
    _say(f"Times: {first:%Y-%m-%d %H:%M} UTC" + (f" to {last:%Y-%m-%d %H:%M} UTC" if last != first else "")
         + ". The time window in namelist.obsproc must include them.")
    return 0


def main(argv=None):
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if args.check:
            return _check(args.check)
        if not args.csv:
            parser.print_help()
            return 2
        return _convert(args)
    except (ConversionError, NamelistError) as e:
        _say(f"Error: {e}")
    except OSError as e:
        _say(f"Error: {e.strerror}: {e.filename}")
    except (KeyboardInterrupt, EOFError):
        _say("Stopped. Nothing was written.")
    return 1
