"""Finer depths round harbours, marinas and anchorages (the pack's
"harbours" section).

Plain English: the chart's depth layers are squares of about 115 m, too
coarse to show a dredged channel or the way into a marina. Where a survey
source has finer data (NOAA BlueTopo in the US; the files listed in
harbour_grids.json elsewhere, read by harbour_grids.py), this keeps it as
squares of about 10 m for RADIUS_M round every marina, harbour and anchorage
in the pack's places.

Safety choices:
  * each square holds the SHALLOWEST value the source has in it, at the
    lowest astronomical tide (LAT). BlueTopo is measured from a land datum
    near mean sea level, so the low-water drop is taken off: the largest
    drop the tide constants give within DROP_NEAR degrees, plus
    DROP_MARGIN_M (a tide model's nearest square can read too small a drop
    inside a bay);
  * each square says whether a survey measured the whole of it or the source
    worked it out between soundings, and the year. A square only partly
    measured counts as worked out;
  * a source carries worked-out water across piers and quays, and surveys
    from the air measure the ground of towns. So on the mapped land only
    measured water is kept, and only where it joins the water off it: the
    outline crosses some rivers and harbours that boats do use, while a
    hollow in the ground (or a town below sea level) is not water. A few
    sources need not join it (harbour_grids.WATER_ANYWHERE): canals, and
    harbours the outline has as land;
  * only data under licences we know (LICENCES) is used. Surveys that ask
    for credit carry their owner's name ("by"), and the pack's credits
    name them.

Section format (SFHARB01, little-endian):
  magic  "SFHARB01"
  uint32 n, then n bytes of UTF-8 JSON {format, built, origin: [west,
         south], step: [degrees of longitude, of latitude], tile, sources:
         [DepthSource.info()], surveys: [{source, measured[, year]
         [, by]}],
         tiles: [[column, row, bytes], ...], credits: [text, ...]}
  then each tile's bytes, in the order listed: a zlib stream of tile x tile
  depth bytes, south row first, then tile x tile survey numbers (uint16).
Tile (column, row) starts at origin + (column, row) x tile x step. Depth
bytes are as in the chart's depth layers: 0 = no data, 1 = dries or under
0.1 m, 2..254 = depth in 0.1 m, 255 = 25.5 m or deeper. A survey number is 0
where there is no data, else 1 + the place in surveys.
"""

import concurrent.futures
import datetime
import html
import json
import math
import os
import re
import struct
import sys
import time
import urllib.request
import zlib

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "chart_pack"))
sys.path.insert(0, os.path.join(HERE, "..", "tide_pack"))

import build_chart_pack  # noqa: E402
import harbour_grids  # noqa: E402
import narrow_streams  # noqa: E402
from depth_sources import SOURCES, _horizontal  # noqa: E402

MAGIC = b"SFHARB01"
KINDS = ("marina", "harbour", "anchorage")
HARBOUR_SOURCES = ("bluetopo",)
STEP_LAT = 1 / 10800    # a third of a second of arc, about 10 m
TILE = 128              # squares along each side of a tile
RADIUS_M = 1000
DROP_NEAR = 0.27        # degrees
DROP_MARGIN_M = 0.3
METRES_PER_DEGREE = 111195.0
# The largest squares worth having: a source tile coarser than this says no
# more than the chart's own layers.
COARSEST_M = 16
# How sure a square is measured: all of it, bar rounding.
MEASURED_SHARE = 0.999
DRY_M = 0.15     # depths that round to 1 (dries) are not water
# Licences the source's own surveys may come under, and whether each asks
# for its owner to be named.
LICENCES = {"cc0-1.0": False, "cc-by-4.0": True}
# The date NOAA gives depths it smoothed from many surveys: its own founding,
# not a survey's.
NO_DATE = "1807-02-10"


def steps(bounds):
    """(degrees of longitude, of latitude) a square, about 10 m each way."""
    mid = math.radians((bounds[1] + bounds[3]) / 2)
    return STEP_LAT / max(0.05, math.cos(mid)), STEP_LAT


def near_places(places, bounds, tile=TILE):
    """{(column, row): mask}, the tiles within RADIUS_M of a place. The
    mask is tile x tile, south row first, True inside the circle. Tiles
    never go outside [bounds]' own grid."""
    w, s, e, n = bounds
    dlon, dlat = steps(bounds)
    cols, rows = math.ceil((e - w) / dlon), math.ceil((n - s) / dlat)
    out = {}
    for p in places:
        if p["kind"] not in KINDS:
            continue
        x, y = (p["lon"] - w) / dlon, (p["lat"] - s) / dlat
        kx = METRES_PER_DEGREE * math.cos(math.radians(p["lat"])) * dlon
        ky = METRES_PER_DEGREE * dlat
        rx, ry = RADIUS_M / kx, RADIUS_M / ky
        c0, c1 = max(0, math.floor(x - rx)), min(cols - 1, math.floor(x + rx))
        r0, r1 = max(0, math.floor(y - ry)), min(rows - 1, math.floor(y + ry))
        for tr in range(r0 // tile, r1 // tile + 1):
            yy = (tr * tile + np.arange(tile) + 0.5 - y) * ky
            for tc in range(c0 // tile, c1 // tile + 1):
                xx = (tc * tile + np.arange(tile) + 0.5 - x) * kx
                near = yy[:, None] ** 2 + xx[None, :] ** 2 <= RADIUS_M ** 2
                near[max(0, rows - tr * tile):] = False
                near[:, max(0, cols - tc * tile):] = False
                if near.any():
                    old = out.get((tc, tr))
                    out[tc, tr] = near if old is None else old | near
    return out


def land_mask(shapes, west, south, dlon, dlat, size):
    """True where a square's middle is on the land of [shapes]; south row
    first."""
    from rasterio.features import rasterize
    from rasterio.transform import from_bounds
    from shapely.geometry import box
    east, north = west + size * dlon, south + size * dlat
    here = box(west, south, east, north)
    near = [(g, 1) for g in shapes if g.intersects(here)]
    if not near:
        return np.zeros((size, size), bool)
    return rasterize(near, out_shape=(size, size), dtype="uint8",
                     transform=from_bounds(west, south, east, north, size,
                                           size))[::-1] == 1


def joined_water(wet, ashore):
    """{key: mask} of the wet squares on land that join, square to square
    (corners too), a wet square off it. [wet] and [ashore] are masks by
    tile (column, row), south row first."""
    from scipy.ndimage import label
    size = next(iter(wet.values())).shape[0]
    c0, r0 = min(k[0] for k in wet), min(k[1] for k in wet)
    c1, r1 = max(k[0] for k in wet) + 1, max(k[1] for k in wet) + 1
    whole = np.zeros(((r1 - r0) * size, (c1 - c0) * size), bool)

    def part(a, key):
        y, x = (key[1] - r0) * size, (key[0] - c0) * size
        return a[y:y + size, x:x + size]
    for key, w in wet.items():
        part(whole, key)[:] = w
    pools, n = label(whole, np.ones((3, 3), bool))
    del whole
    sea = np.zeros(n + 1, bool)
    for key, w in wet.items():
        sea[part(pools, key)[w & ~ashore[key]]] = True
    return {key: sea[part(pools, key)] & w & ashore[key]
            for key, w in wet.items()}


def drop_finder(tides, fallback_m):
    """A function (lon, lat) -> metres to take off depths measured from
    about mean sea level, from tide constants ([tides], or None)."""
    if not tides:
        return lambda lon, lat: fallback_m
    meta, _, z0, _ = narrow_streams.read_tides(tides)
    rows, cols = z0.shape
    lons = meta["west"] + (np.arange(cols) + 0.5) * (
        meta["east"] - meta["west"]) / cols
    lats = meta["south"] + (np.arange(rows) + 0.5) * (
        meta["north"] - meta["south"]) / rows
    whole = np.nanmax(z0) if np.isfinite(z0).any() else None

    def drop(lon, lat):
        near = z0[np.ix_(abs(lats - lat) <= DROP_NEAR,
                         abs(lons - lon) <= DROP_NEAR
                         / max(0.05, math.cos(math.radians(lat))))]
        most = np.nanmax(near) if np.isfinite(near).any() else whole
        if most is None:
            return fallback_m
        return math.ceil((float(most) + DROP_MARGIN_M) * 10 - 1e-6) / 10
    return drop


def contributors(xml):
    """{contributor number: (measured, year or None, owner or None)} from a
    BlueTopo tile's table (its .aux.xml): whether each survey covers the
    whole seabed, when it ended, and who to name where its licence asks.
    Surveys under a licence not in LICENCES are left out."""
    names = re.findall(r"<Name>(.*?)</Name>", xml)
    out = {}
    for row in re.findall(r"<Row.*?</Row>", xml, re.S):
        r = dict(zip(names, re.findall(r"<F>(.*?)</F>", row)))
        if "value" not in r:
            continue
        named = LICENCES.get(r.get("license_name", "").strip().lower())
        if named is None:
            continue
        ended = r.get("survey_date_end", "").strip()
        year = None if ended == NO_DATE else re.match(r"(1[6-9]|20)\d\d",
                                                      ended)
        owner = html.unescape(r.get("source_institution", "")).strip()
        out[int(float(r["value"]))] = (
            r.get("bathy_coverage", "").strip().lower() in ("1", "true"),
            int(year.group()) if year else None,
            (owner or "unnamed survey") if named else None)
    return out


def fetch(url, tries=4):
    """A small file's text, trying again when the server stumbles."""
    for n in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                return r.read().decode()
        except OSError:
            if n == tries - 1:
                raise
            time.sleep(2 ** n)


def merge(depth, survey, d, s):
    """Lays a source tile's depths [d] and surveys [s] over what is there,
    keeping the shallowest where both have a depth. Changes both in place."""
    take = np.isfinite(d) & (s > 0) & ~(depth <= d)
    depth[take] = d[take]
    survey[take] = s[take]


class BlueTopoReader:
    """Reads NOAA BlueTopo's own tiles onto a section's tiles."""

    def __init__(self, source, bounds):
        self.source = source
        self.tiles = [
            (url, float(str(res or "4m").rstrip("m") or 4), box)
            for url, res, box in source.tiles_with_boxes(*bounds)]
        self.tiles = [t for t in self.tiles if t[1] <= COARSEST_M]

    def read(self, wanted, surveys, west, south, dlon, dlat, tile):
        """{(column, row): (depth below the source's datum, survey)} for
        the [wanted] tiles it has data in. [surveys] is a function from
        (measured, year, owner) to a survey number."""
        jobs = []
        for url, _, box in self.tiles:
            mine = [k for k in wanted if
                    west + k[0] * tile * dlon < box[2]
                    and west + (k[0] + 1) * tile * dlon > box[0]
                    and south + k[1] * tile * dlat < box[3]
                    and south + (k[1] + 1) * tile * dlat > box[1]]
            if mine:
                jobs.append((url, mine))
        out = {}

        def one(job):
            url, mine = job
            return self._one(url, mine, west, south, dlon, dlat, tile)
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            for table, got in pool.map(one, jobs):
                for key, (d, measured, number) in got.items():
                    s = np.zeros(d.shape, "uint16")
                    for v in np.unique(number[np.isfinite(d)]):
                        full, year, by = table.get(int(v),
                                                   (False, None, None))
                        here = (number == v) & np.isfinite(d)
                        sure = here & measured & full
                        if sure.any():
                            s[sure] = surveys(True, year, by)
                        if (here & ~sure).any():
                            s[here & ~sure] = surveys(False, year, by)
                    if key not in out:
                        out[key] = (np.full(d.shape, np.nan, "float32"),
                                    np.zeros(d.shape, "uint16"))
                    merge(*out[key], d, s)
        return out

    def _one(self, url, mine, west, south, dlon, dlat, tile):
        import rasterio
        from rasterio.enums import Resampling
        from rasterio.transform import from_bounds
        from rasterio.warp import reproject, transform_bounds
        from rasterio.windows import Window
        from rasterio.windows import from_bounds as window
        table = contributors(fetch(url + ".aux.xml"))
        full = [v for v, row in table.items() if row[0]]
        got = {}
        with rasterio.Env(GDAL_HTTP_MAX_RETRY=4, GDAL_HTTP_RETRY_DELAY=2,
                          GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"), \
                rasterio.open("/vsicurl/" + url) as src:
            crs = _horizontal(src.crs)
            # Everything wanted of this file in one read.
            c0, c1 = min(k[0] for k in mine), max(k[0] for k in mine) + 1
            r0, r1 = min(k[1] for k in mine), max(k[1] for k in mine) + 1
            box = transform_bounds(
                "EPSG:4269", crs, west + c0 * tile * dlon,
                south + r0 * tile * dlat, west + c1 * tile * dlon,
                south + r1 * tile * dlat)
            win = window(*box, src.transform)
            x0 = max(0, math.floor(win.col_off) - 1)
            y0 = max(0, math.floor(win.row_off) - 1)
            x1 = min(src.width, math.ceil(win.col_off + win.width) + 1)
            y1 = min(src.height, math.ceil(win.row_off + win.height) + 1)
            if x0 >= x1 or y0 >= y1:
                return table, got
            win = Window(x0, y0, x1 - x0, y1 - y0)
            a = src.read(1, window=win).astype("float32")
            if src.nodata is not None and not np.isnan(src.nodata):
                a[a == src.nodata] = np.nan
            who = np.nan_to_num(src.read(3, window=win)).astype("int32")
            a[~np.isin(who, list(table))] = np.nan
            # Numbered from 1, so 0 can mean nothing there.
            named = np.where(np.isfinite(a), who + 1, 0)
            t = src.window_transform(win)
            m = np.where(np.isfinite(a), np.isin(who, full), np.nan) \
                .astype("float32")
            for key in mine:
                w = west + key[0] * tile * dlon
                s = south + key[1] * tile * dlat
                dst = from_bounds(w, s, w + tile * dlon, s + tile * dlat,
                                  tile, tile)

                def onto(values, how, fill, kind):
                    o = np.full((tile, tile), fill, kind)
                    reproject(values, o, src_transform=t, src_crs=crs,
                              src_nodata=fill, dst_transform=dst,
                              dst_crs="EPSG:4269", dst_nodata=fill,
                              resampling=how)
                    return o[::-1]      # south row first
                height = onto(a, Resampling.max, np.nan, "float32")
                if np.isnan(height).all():
                    continue
                share = onto(m, Resampling.average, np.nan, "float32")
                number = onto(named, Resampling.mode, 0, "int32") - 1
                got[key] = (-height, np.nan_to_num(share) >= MEASURED_SHARE,
                            number)
        return table, got


OWNERS_CREDIT = ("Harbour depths include surveys under CC BY 4.0, resampled "
                 "to squares of about 10 m keeping the shallowest value, by: ")
READERS = {"bluetopo": BlueTopoReader}


def build(area, places, depth_keys, tides=None,
          land=None, grids=None):
    """The section for [area], or None when there is nothing to put in it.
    [places] is the pack's list of places; [depth_keys] the depth sources
    the area uses; [tides] its tide constants, or None; [land] a function
    from bounds to the land's polygons and [grids] the listed files to use
    (both for tests)."""
    bounds = area["bounds"]
    keys = [k for k in HARBOUR_SOURCES if k in depth_keys]
    listed = {}
    for item in harbour_grids.touching(bounds) if grids is None else grids:
        listed.setdefault(item["source"], []).append(item)
    wanted = near_places(places, bounds) if keys or listed else {}
    if not wanted:
        return None
    west, south = bounds[0], bounds[1]
    dlon, dlat = steps(bounds)
    drop = drop_finder(tides, area.get(
        "low_water_m", build_chart_pack.DEFAULT_LOW_WATER_M))
    level = area.get("water_level_m", 0.0)
    surveys, depths, infos = [], {}, []
    for key in keys + sorted(listed):
        source = SOURCES[key] if key in SOURCES \
            else harbour_grids.SOURCES[key]

        def survey(measured, year, by=None, key=key):
            s = {"source": key, "measured": measured}
            if year:
                s["year"] = year
            if by:
                s["by"] = by
            if s not in surveys:
                surveys.append(s)
            return surveys.index(s) + 1
        if key in listed:
            # Their low water is taken off as they are read.
            got = harbour_grids.GridReader(listed[key], drop).read(
                wanted, survey, west, south, dlon, dlat, TILE)
            laid = [(k, ds) for k, many in got.items() for ds in many]
        else:
            got = READERS[key](source, bounds).read(
                wanted, survey, west, south, dlon, dlat, TILE)
            laid = got.items()
        for (c, r), (d, s) in laid:
            if key not in listed and source.datum_kind == "msl":
                d = d + level - drop(west + (c + 0.5) * TILE * dlon,
                             south + (r + 0.5) * TILE * dlat)
            if (c, r) not in depths:
                depths[c, r] = (np.full(d.shape, np.nan, "float32"),
                                np.zeros(d.shape, "uint16"))
            merge(*depths[c, r], d, s)
        if got:
            infos.append({**source.info(), "resolutionMetres": 10})
    if not depths:
        return None
    full = [i + 1 for i, s in enumerate(surveys) if s["measured"]]
    shapes = list((land or build_chart_pack.land_shapes)(bounds))
    # On land, only measured water that joins the sea.
    ashore, wet = {}, {}
    for (c, r), (d, s) in depths.items():
        ashore[c, r] = land_mask(shapes, west + c * TILE * dlon,
                                 south + r * TILE * dlat, dlon, dlat, TILE)
        wet[c, r] = (d > DRY_M) & wanted[c, r] & (
            ~ashore[c, r] | np.isin(s, full))
    joined = joined_water(wet, ashore)
    # Some sources' water is sure wherever it is: canals, rivers and harbours
    # too, which the land's outline may have as land.
    afloat = [i + 1 for i, s in enumerate(surveys)
              if s["source"] in harbour_grids.WATER_ANYWHERE]
    for key, (d, s) in depths.items():
        joined[key] = joined[key] | (wet[key] & np.isin(s, afloat))
    index, body = [], []
    squares = measured = 0
    used = set()
    for (c, r) in sorted(depths, key=lambda k: (k[1], k[0])):
        d, s = depths[c, r]
        v = np.where(np.isnan(d), 0, np.clip(np.round(d * 10), 1, 255))
        sure = np.isin(s, full)
        v = np.where(wanted[c, r] & (~ashore[c, r] | joined[c, r]), v, 0) \
            .astype("uint8")
        s = np.where(v > 0, s, 0).astype("<u2")
        if not v.any():
            continue
        z = zlib.compress(v.tobytes() + s.tobytes(), 9)
        index.append([c, r, len(z)])
        body.append(z)
        squares += int((v > 0).sum())
        measured += int((sure & (v > 0)).sum())
        used |= set(np.unique(s[v > 0]).tolist())
    if not index:
        return None
    # Owners to name, only for surveys that made it into the pack.
    owners = sorted({surveys[i - 1]["by"] for i in used
                     if "by" in surveys[i - 1]})
    meta = json.dumps({
        "format": 1, "built": datetime.date.today().isoformat(),
        "origin": [west, south], "step": [dlon, dlat], "tile": TILE,
        "sources": infos, "surveys": surveys, "tiles": index,
        "credits": [OWNERS_CREDIT + "; ".join(owners) + "."] if owners
        else [],
    }, ensure_ascii=False, separators=(",", ":")).encode()
    out = MAGIC + struct.pack("<I", len(meta)) + meta + b"".join(body)
    print(f"harbours: {len(index)} tiles, {squares / 1e4:.0f} km2, "
          f"{100 * measured / squares:.0f}% measured, {len(out) // 1024} KB")
    return out


def read(section):
    """(meta, {(column, row): (depth, survey)}) of a section, for checks
    and tests."""
    if section[:8] != MAGIC:
        raise ValueError("not a harbours section")
    n, = struct.unpack_from("<I", section, 8)
    meta = json.loads(section[12:12 + n])
    p, size, out = 12 + n, meta["tile"], {}
    for c, r, k in meta["tiles"]:
        raw = zlib.decompress(section[p:p + k])
        p += k
        out[c, r] = (
            np.frombuffer(raw, "uint8", size * size).reshape(size, size),
            np.frombuffer(raw, "<u2", size * size, size * size)
            .reshape(size, size))
    if p != len(section):
        raise ValueError("the harbours section is the wrong length")
    return meta, out
