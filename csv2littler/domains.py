"""Which stations fall inside each WRF domain, worked out from namelist.wps.

Uses the same spherical projections as WPS and WRFDA (Earth radius 6370 km).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

RADIUS = 6370000.0
RAD = math.pi / 180


class NamelistError(ValueError):
    pass


def _parse(text):
    """Read `key = v1, v2` entries from a Fortran namelist."""
    text = re.sub(r"!.*", "", text)
    out = {}
    for m in re.finditer(r"(\w+)\s*=\s*(.*?)(?=\n\s*\w+\s*=|\n\s*/|\n\s*&|\Z)", text, re.S):
        out[m[1].lower()] = [v.strip().strip("'\"") for v in re.split(r"[,\n]+", m[2]) if v.strip()]
    return out


def _wrap(lon):
    return (lon + 180) % 360 - 180


def _projection(kind, truelat1, truelat2, stand_lon):
    """Return f(lat, lon) -> x, y in metres."""
    if kind == "mercator":
        scale = RADIUS * math.cos(truelat1 * RAD)
        return lambda lat, lon: (scale * lon * RAD,
                                 scale * math.log(math.tan(math.pi / 4 + lat * RAD / 2)))
    hemi = -1 if truelat1 < 0 else 1
    a, b = abs(truelat1) * RAD, abs(truelat2) * RAD
    if kind == "polar":
        def polar(lat, lon):
            r = RADIUS * (1 + math.sin(a)) * math.tan(math.pi / 4 - hemi * lat * RAD / 2)
            t = _wrap(lon - stand_lon) * RAD
            return r * math.sin(t), -hemi * r * math.cos(t)
        return polar
    half = lambda phi: math.tan(math.pi / 4 - phi / 2)
    cone = math.sin(a) if abs(a - b) < 1e-3 else (
        (math.log(math.cos(a)) - math.log(math.cos(b))) / (math.log(half(a)) - math.log(half(b))))

    def lambert(lat, lon):
        r = RADIUS * math.cos(a) / cone * (half(hemi * lat * RAD) / half(a)) ** cone
        t = cone * _wrap(lon - stand_lon) * RAD
        return r * math.sin(t), -hemi * r * math.cos(t)
    return lambert


@dataclass
class Domains:
    sizes: list      # (e_we, e_sn) per domain
    parents: list
    ratios: list
    starts: list     # (i_parent_start, j_parent_start)
    _to_d01: object  # f(lat, lon) -> x, y on the d01 mass grid

    def position(self, lat, lon, domain=1):
        """x, y on the mass grid of a domain (1 = first grid point)."""
        if domain == 1:
            return self._to_d01(lat, lon)
        x, y = self.position(lat, lon, self.parents[domain - 1])
        ratio, (i, j) = self.ratios[domain - 1], self.starts[domain - 1]
        return (x - i + 0.5) * ratio + 0.5, (y - j + 0.5) * ratio + 0.5

    def inside(self, lat, lon, domain):
        x, y = self.position(lat, lon, domain)
        e_we, e_sn = self.sizes[domain - 1]
        return 1 <= x <= e_we - 1 and 1 <= y <= e_sn - 1

    def names(self):
        return [f"d{n:02d}" for n in range(1, len(self.sizes) + 1)]


def read_wps(text) -> Domains:
    nl = _parse(text)

    def values(key, default=None, kind=float):
        if key not in nl:
            if default is None:
                raise NamelistError(f"{key!r} is not in the namelist. Give the namelist.wps you used for geogrid.")
            return [default]
        try:
            return [kind(float(v.lower().replace("d", "e"))) for v in nl[key]]
        except ValueError:
            raise NamelistError(f"Cannot read {key!r} in the namelist.") from None

    e_we, e_sn = values("e_we", kind=int), values("e_sn", kind=int)
    n = values("max_dom", len(e_we), int)[0]
    lists = [e_we, e_sn, values("parent_id", 1, int), values("parent_grid_ratio", 1, int),
             values("i_parent_start", 1, int), values("j_parent_start", 1, int)]
    if any(len(v) < n for v in lists):
        raise NamelistError(f"max_dom is {n}, but some domain settings have fewer values.")
    e_we, e_sn, parents, ratios, i0, j0 = (v[:n] for v in lists)
    if any(not 1 <= p <= k for k, p in enumerate(parents[1:], 1)):
        raise NamelistError("parent_id must point to an earlier domain.")

    dx, dy = values("dx")[0], values("dy")[0]
    ref_lat, ref_lon = values("ref_lat")[0], values("ref_lon")[0]
    x0, y0 = values("ref_x", e_we[0] / 2)[0], values("ref_y", e_sn[0] / 2)[0]
    kind = nl.get("map_proj", ["lambert"])[0].lower()
    if kind in ("lambert", "polar", "mercator"):
        t1 = values("truelat1")[0]
        t2 = values("truelat2", t1)[0]
        project = _projection(kind, t1, t2, values("stand_lon", ref_lon)[0])
    elif kind in ("lat-lon", "latlon"):
        if values("pole_lat", 90.0)[0] != 90:
            raise NamelistError("Rotated lat-lon domains are not supported.")
        project = lambda lat, lon: (lon, lat)
    else:
        raise NamelistError(f"Unknown map_proj {kind!r}.")
    cx, cy = project(ref_lat, ref_lon)

    def to_d01(lat, lon):
        if abs(lat) >= 90:
            return math.inf, math.inf
        if kind in ("mercator", "lat-lon", "latlon"):
            lon = ref_lon + _wrap(lon - ref_lon)
        x, y = project(lat, lon)
        return x0 + (x - cx) / dx, y0 + (y - cy) / dy

    return Domains(list(zip(e_we, e_sn)), parents, ratios, list(zip(i0, j0)), to_d01)
