"""The csv2littler command: check, convert, verify, template."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import __version__
from .convert import ALIASES, LABEL, ConversionError, Options, convert_csv
from .domains import NamelistError, read_wps
from .littler import check_littler
from .standard import COLUMNS, read_standard, template, write_standard

STEPS = """\
steps:
  1. csv2littler check obs.csv              writes obs_checked.csv and obs_report.txt
  2. read the report, fix what it lists     in obs.csv, or directly in obs_checked.csv
  3. csv2littler convert obs_checked.csv    writes obs.little_r and verifies it

Then set obs_gts_filename in namelist.obsproc to the little_R file and run
obsproc.exe. da_wrfvar.exe reads what OBSPROC writes, not the little_R file.
"""


def _parser():
    raw = argparse.RawDescriptionHelpFormatter
    p = argparse.ArgumentParser(prog="csv2littler", epilog=STEPS, formatter_class=raw,
                                description="Surface-observation CSV to little_R, for WRF Data Assimilation.")
    p.add_argument("--version", action="version", version=f"csv2littler {__version__}")
    sub = p.add_subparsers(dest="command", metavar="command")

    c = sub.add_parser("check", help="check a CSV and write a corrected, standard CSV", formatter_class=raw,
                       description="Check a CSV and write a standard CSV and a report. Your file is not changed.",
                       epilog="fields for --column:\n  " + ", ".join(ALIASES))
    c.add_argument("csv", help="your observation CSV")
    c.add_argument("-o", "--output", help="checked CSV to write (default: NAME_checked.csv)")
    c.add_argument("--stations", metavar="CSV", help="station list that fills in missing positions, by station id")
    c.add_argument("--domains", metavar="NAMELIST.WPS", help="mark which domain each station is in")
    c.add_argument("--utc-offset", type=float, metavar="HOURS",
                   help="hours the times are ahead of UTC, 6 for Bangladesh (or write 'Time (UTC+6)' in the header)")
    c.add_argument("--date-order", choices=["DMY", "MDY", "YMD"], help="for dates such as 1/8/2024")
    c.add_argument("--column", action="append", default=[], metavar="FIELD=HEADER",
                   help="use this column for a field; repeat as needed")

    v = sub.add_parser("convert", help="convert a checked CSV to little_R")
    v.add_argument("csv", help="the checked CSV")
    v.add_argument("-o", "--output", help="little_R file to write (default: NAME.little_r)")
    v.add_argument("--platform", default="FM-12 SYNOP", help="report type (default: %(default)s)")

    f = sub.add_parser("verify", help="verify an existing little_R file")
    f.add_argument("file")

    t = sub.add_parser("template", help="write an empty standard CSV to fill in")
    t.add_argument("-o", "--output", default="observations_template.csv")
    return p


def _say(text=""):
    print(text, file=sys.stderr)


def _guard(output, *inputs):
    for other in inputs:
        if other and output.exists() and os.path.samefile(output, other):
            raise ConversionError(f"The output would overwrite {other}. Choose another name with -o.")


def _some(names, limit=8):
    return ", ".join(names[:limit]) + (f" and {len(names) - limit} more" if len(names) > limit else "")


def _section(title, items):
    return ["", f"{title}:"] + [f"  {i}" for i in items] if items else []


def _domain_lines(domains, reports):
    stations = list({(r.station_id, r.lat, r.lon): r for r in reports}.values())
    lines = []
    for n, name in enumerate(domains.names(), 1):
        out = [r.station_id for r in stations if not domains.inside(r.lat, r.lon, n)]
        lines.append(f"{name}: {len(stations) - len(out)} of {len(stations)}" + (f"; outside: {_some(out)}" if out else ""))
    if len(domains.names()) > 1:
        lines.append("Stations outside d02 are still used in d01. Run OBSPROC and WRFDA once for each domain.")
    return lines


def _times(reports):
    times = sorted({r.time for r in reports})
    text = f"{times[0]:%Y-%m-%d %H:%M} UTC"
    return text if len(times) == 1 else f"{text} to {times[-1]:%Y-%m-%d %H:%M} UTC ({len(times)} times)"


def _values(result):
    """One line per variable: how many, how many missing, and the range."""
    show = {"temperature": ("deg C", lambda v: v - 273.15), "dewpoint": ("deg C", lambda v: v - 273.15),
            "rh": ("%", float), "wind_speed": ("m/s", float), "wind_dir": ("deg", float),
            "psfc": ("hPa", lambda v: v / 100), "slp": ("hPa", lambda v: v / 100),
            "elevation": ("m", float), "precip": ("mm", float)}
    yield f"{'':20s}{'values':>7s}{'missing':>9s}{'lowest':>10s}{'highest':>10s}"
    for k, (unit, scale) in show.items():
        got = [scale(getattr(r, k)) for r, had in zip(result.reports, result.measured) if k in had]
        if got:
            yield f"{LABEL[k]:20s}{len(got):7d}{result.missing[k]:9d}{min(got):10.1f}{max(got):10.1f} {unit}"
        elif k != "rh":
            yield f"{LABEL[k]:20s}{0:7d}{result.missing[k]:9d}"


def _check(args):
    source = Path(args.csv)
    output = Path(args.output) if args.output else source.with_name(source.stem + "_checked.csv")
    report = output.with_name(output.stem.removesuffix("_checked") + "_report.txt")
    _guard(output, args.csv, args.stations, args.domains)
    _guard(report, args.csv, args.stations, args.domains)
    columns = {}
    for item in args.column:
        name, sep, head = item.partition("=")
        if not sep:
            raise ConversionError(f"--column needs FIELD=HEADER, not {item!r}.")
        columns[name.strip()] = head.strip()
    result = convert_csv(source.read_bytes(),
                         Options(date_order=args.date_order, utc_offset=args.utc_offset, columns=columns),
                         Path(args.stations).read_bytes() if args.stations else None)
    domains = read_wps(Path(args.domains).read_text("utf-8", "replace")) if args.domains else None

    rows = len(result.reports) + len(result.skipped)
    removed = sum("removed" in m for ms in result.remarks for m in ms)
    look = sum(any(m.startswith("CHECK") for m in ms) for ms in result.remarks)
    lines = [f"csv2littler {__version__} check of {source.name}", "",
             f"Rows read:            {rows}", f"Rows ready:           {len(result.reports)}",
             f"Rows left out:        {len(result.skipped)}", f"Values removed:       {removed}",
             f"Rows to look at:      {look}",
             f"Stations:             {len({r.station_id for r in result.reports})}",
             f"Times:                {_times(result.reports)}"]
    lines += _section("Columns used", [f"{k:12s} <- {h}" for k, h in result.columns.items()])
    lines += _section("Values", list(_values(result)))
    lines += _section("Assumed", result.notes)
    lines += _section("Please check", result.warnings)
    lines += _section("Rows left out", [f"line {n}: {why}" for n, why in result.skipped])
    if domains:
        lines += _section("Stations inside each domain", _domain_lines(domains, result.reports))
    output.write_bytes(write_standard(result, domains).encode())
    report.write_bytes(("\n".join(lines) + "\n").encode())
    _say("\n".join(lines))
    _say(f"\nWrote {output} and {report}.")
    _say(f"Next: csv2littler convert {output}")
    return 0


def _convert(args):
    source = Path(args.csv)
    output = Path(args.output) if args.output else source.with_name(source.stem.removesuffix("_checked") + ".little_r")
    _guard(output, args.csv)
    result = read_standard(source.read_bytes(), args.platform)
    problems = check_littler(result.text)
    if problems:
        raise ConversionError(f"The little_R output failed its own check, so nothing was written: {problems[0]}")
    # Unix line endings: Fortran compilers on Linux may not accept Windows ones
    output.write_bytes(result.text.encode("ascii"))
    if result.skipped:
        _say("\n".join(_section("Rows left out", [f"line {n}: {why}" for n, why in result.skipped])[1:]))
    if result.warnings:
        _say("\n".join(_section("Please check", result.warnings)))
    _say(f"\nWrote {len(result.reports)} reports to {output} and verified it: no problems found.")
    _say(f"Times: {_times(result.reports)}. The time window in namelist.obsproc must include them.")
    return 0


def _verify(args):
    problems = check_littler(Path(args.file).read_text("ascii", "replace"))
    for p in problems[:20]:
        _say(f"  {p}")
    if len(problems) > 20:
        _say(f"  ... and {len(problems) - 20} more")
    _say(f"{args.file}: {len(problems)} problem(s) found." if problems else f"{args.file}: no problems found.")
    return 1 if problems else 0


def _template(args):
    output = Path(args.output)
    if output.exists():
        raise ConversionError(f"{output} already exists. Choose another name with -o.")
    output.write_bytes(template().encode())
    _say(f"Wrote {output}. Replace the two example rows with your data.\n")
    for name, _, _, need, text in COLUMNS:
        _say(f"  {name:24s}{need:13s}{text}")
    return 0


def main(argv=None):
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if not args.command:
            parser.print_help()
            return 2
        return {"check": _check, "convert": _convert, "verify": _verify, "template": _template}[args.command](args)
    except (ConversionError, NamelistError) as e:
        _say(f"Error: {e}")
    except OSError as e:
        _say(f"Error: {e.strerror}: {e.filename}")
    return 1
