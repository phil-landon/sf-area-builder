"""Build a chart pack: where the land is, and how deep the water is.

Plain English: we lay a grid of small squares (about 55 m) over the area and
mark every square that touches land. Then, for each depth source (EMODnet,
GEBCO, ...), we store that source's depths on its OWN grid as a separate
layer. The app combines the layers when it loads the pack, using a rule
(by default: the finest data wins where it has data, coarser data fills the
gaps), so new sources and new rules don't need a new pack format.

Sources live in depth_sources.py. Coastline (free, credit required):
  OpenStreetMap, via the Overture Maps "base/land" data (land, islets,
  rocks, sand, beaches and tidal flats). (c) OpenStreetMap contributors, ODbL.

Depth layers measured from mean sea level (GEBCO, NOAA BlueTopo) have the
area's low-water drop taken off (how far the lowest tide falls below mean
sea level there; see build(low_water_m=...)), so every layer is below LAT.
In a sea whose surface is not at mean sea level (the Caspian, ~29 m below
the ocean; areas.py SEA_LEVELS) those layers are measured from the sea's
own surface first (build(water_level_m=...)): GEBCO gives the sea floor's
height above the ocean's level, so without this the Caspian's 2 m shallows
read 31 m deep and the land around it reads as deep water.

Safety choices (all conservative):
  * A square counts as land if land touches any part of it, and land is then
    grown by one more square, so routes keep at least ~55 m off the shore.
  * Depths are stored as metres at the lowest astronomical tide (LAT), in
    tenths of a metre, rounded to the nearest tenth. When the app works out
    a square's depth from a layer it takes the SHALLOWEST of the four layer
    points around it.

Output format (.sfchart version 2, little-endian):
  magic   "SFCHART2"
  float64 west, south, east, north     the land grid (and the router's grid)
  int32   cols, rows
  uint32  n, then n bytes of UTF-8 JSON  {area, built, coastlineCredit}
  uint32  n, then n bytes: land grid, south row first, run-length encoded
          as (uint8 value, uint16 count) pairs; 1 = land, 0 = not land
  uint8   number of depth layers, then for each layer:
    uint32  n, then n bytes of UTF-8 JSON  (DepthSource.info())
    float64 west, south, east, north     outer edges of the layer's grid
    int32   cols, rows
    uint32  n, then n bytes: depths, south row first, run-length encoded
            like the land grid. 0 = no data, 1 = dries or under 0.1 m,
            2..254 = depth in 0.1 m, 255 = 25.5 m or deeper.

Usage: python3 build_chart_pack.py OUT.sfchart [--area n50w002] [--sources emodnet,gebco]
       [--low-water 3.0]
(Areas are listed in ../area_pack/areas.py. Normally the area pack builder,
../area_pack/build_area_pack.py, calls build() and puts the chart pack inside
an area pack with the offline map.)
Needs: pip install pyarrow shapely rasterio scipy numpy
"""

import argparse
import datetime
import json
import struct
import time

import numpy as np
import pyarrow.compute as pc
import pyarrow.dataset as ds
import pyarrow.fs as fs
from rasterio.features import rasterize
from rasterio.transform import from_bounds
from scipy.ndimage import binary_dilation
from shapely import wkb
from shapely.geometry import box

import os
import sys

from depth_sources import SOURCES

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "area_pack"))
from areas import AREAS, depth_sources  # noqa: E402

CELL_LAT = 0.0005  # ~55 m
# Low-water drop for "msl" depth sources when nothing better is known.
DEFAULT_LOW_WATER_M = 3.0


def cell_lon(bounds):
    """Width of a square in degrees of longitude, so squares are about 55 m
    across at the area's latitude (0.0008 in the Solent)."""
    import math
    mid = math.radians((bounds[1] + bounds[3]) / 2)
    return round(CELL_LAT * 110540 / (111320 * math.cos(mid)), 4)

OVERTURE = "overturemaps-us-west-2/release/2026-11-18.0/theme=base/type=land/"
NO_GO_SUBTYPES = {"land", "rock", "sand", "wetland"}
# Shapes Overture lists as land that are not land. An archipelago outline
# (OpenStreetMap place=archipelago) only gathers a group of islands and
# takes in all the sea between them: "The Bahamas" covers 26 square
# degrees, so whole squares of open sea came out as land and their builds
# were refused as upside down. The coastline and each island are shapes
# of their own, so nothing is lost by skipping the outline.
NOT_LAND_CLASSES = {"archipelago"}
COASTLINE_CREDIT = ("Coastline: (c) OpenStreetMap contributors, available "
                    "under the Open Database Licence (ODbL), via Overture Maps.")


def is_no_go(subtype, cls):
    """True when a shape from Overture's land layer is somewhere a boat
    can't go (land, rock, sand, wetland), and not a grouping outline."""
    return subtype in NO_GO_SUBTYPES and cls not in NOT_LAND_CLASSES


def warn_whole_square(cls, names, geom, bounds):
    """Print a warning when one named shape (an island, a peninsula...)
    covers the whole square. A square of the grid always has some coast,
    so that shape is probably another outline that takes in sea, and the
    build may be refused as upside down. Returns True when it warned. The
    unnamed coastline-made land shapes are cut into squares of their own
    and can cover a square honestly, so they are left alone."""
    if cls in (None, "land") or not geom.covers(box(*bounds)):
        return False
    name = (names or {}).get("primary") or "no name"
    print(f"::warning::a land shape ({cls}: {name}) covers the whole square: "
          "if this square is mostly sea, add its class to NOT_LAND_CLASSES")
    return True


def land_shapes(bounds):
    WEST, SOUTH, EAST, NORTH = bounds
    s3 = fs.S3FileSystem(anonymous=True, region="us-west-2")
    d = ds.dataset(OVERTURE, filesystem=s3, format="parquet")
    f = ((pc.field("bbox", "xmin") < EAST) & (pc.field("bbox", "xmax") > WEST)
         & (pc.field("bbox", "ymin") < NORTH) & (pc.field("bbox", "ymax") > SOUTH))
    t = d.to_table(columns=["subtype", "class", "names", "geometry"],
                   filter=f).to_pydict()
    yield from pick_land(zip(t["subtype"], t["class"], t["names"],
                             t["geometry"]), bounds)


def pick_land(rows, bounds):
    """The no-go polygons among (subtype, class, names, WKB) rows."""
    for sub, cls, names, g in rows:
        if is_no_go(sub, cls):
            geom = wkb.loads(g)
            if geom.geom_type in ("Polygon", "MultiPolygon"):
                warn_whole_square(cls, names, geom, bounds)
                yield geom


def rle(values):
    flat = values.ravel()
    runs = bytearray()
    n = flat.size
    # Find where the value changes, then write runs of at most 65535.
    edges = np.flatnonzero(np.diff(flat)) + 1
    starts = np.concatenate(([0], edges))
    ends = np.concatenate((edges, [n]))
    for s, e in zip(starts, ends):
        v = int(flat[s])
        while s < e:
            k = min(e - s, 65535)
            runs += struct.pack("<BH", v, k)
            s += k
    return bytes(runs)


def chunk(b):
    return struct.pack("<I", len(b)) + b


def land_grid(bounds, cols, rows):
    WEST, SOUTH, EAST, NORTH = bounds
    transform = from_bounds(WEST, SOUTH, EAST, NORTH, cols, rows)
    land = rasterize(((g, 1) for g in land_shapes(bounds)), out_shape=(rows, cols),
                     transform=transform, all_touched=True, dtype="uint8")
    land = binary_dilation(land.astype(bool), iterations=1)
    print("land squares:", int(land.sum()), "of", rows * cols)
    return land.astype("uint8")[::-1]  # south row first


class UpsideDown(Exception):
    """A depth layer that reads deep where the land is: its heights and
    depths are the wrong way round. Never retried or left out quietly."""


# A layer is upside down when at least this share of the land squares it
# has data for read 3 m deep or more (on land they should all "dry"), and,
# where it has data for enough sea squares, at least this share of those
# read as drying. The sea half stops a false alarm in a square that is
# nearly all sea, where the few land readings can disagree with the land
# outline (lagoons, harbours, a shifted coast) while the sea is plainly
# the right way up. Each half is only judged with at least
# UPSIDE_DOWN_MIN squares with data.
UPSIDE_DOWN_SHARE = 0.5
UPSIDE_DOWN_MIN = 1000


def check_not_upside_down(key, value, layer_bounds, land, bounds):
    """Raises UpsideDown if [value] (a layer's grid, south row first,
    over [layer_bounds]) reads deep on most of the land in [land] (the
    chart's land grid, south row first, over [bounds])."""
    if land is None:
        return
    rows, cols = value.shape
    lw, ls, le, ln = layer_bounds
    W, S, E, N = bounds
    lr, lc = land.shape
    # Each layer square's centre, as a row and column of the land grid.
    lat = ls + (np.arange(rows) + 0.5) * (ln - ls) / rows
    lon = lw + (np.arange(cols) + 0.5) * (le - lw) / cols
    r = np.floor((lat - S) / (N - S) * lr).astype(int)
    c = np.floor((lon - W) / (E - W) * lc).astype(int)
    rin, cin = (r >= 0) & (r < lr), (c >= 0) & (c < lc)
    if not rin.any() or not cin.any():
        return
    on_land = land[np.ix_(r[rin], c[cin])] != 0
    v = value[np.ix_(rin, cin)]
    land_with_data = on_land & (v > 0)
    n = int(land_with_data.sum())
    if n < UPSIDE_DOWN_MIN:
        return
    deep = int((land_with_data & (v >= 30)).sum())
    print(f"{key}: {100 * deep / n:.0f}% of {n} land squares read 3 m deep "
          "or more")
    if deep < UPSIDE_DOWN_SHARE * n:
        return
    sea_with_data = ~on_land & (v > 0)
    m = int(sea_with_data.sum())
    if m >= UPSIDE_DOWN_MIN:
        dry = int((sea_with_data & (v == 1)).sum())
        print(f"{key}: {100 * dry / m:.0f}% of {m} sea squares read as "
              "drying")
        if dry < UPSIDE_DOWN_SHARE * m:
            print(f"{key}: the sea reads deep, so the layer is the right way "
                  "up; its land readings disagree with the land outline")
            return
    if deep >= UPSIDE_DOWN_SHARE * n:
        raise UpsideDown(
            f"{key}: {deep} of {n} land squares read 3 m deep or more: "
            "heights and depths are the wrong way round")


def depth_layer(source, bounds, low_water_m, land=None, water_level_m=0.0):
    """One depth layer, or None when the source has no data here. With
    [land] (the chart's land grid, south row first), refuses a layer that
    is upside down (check_not_upside_down). [water_level_m] is the height
    of the sea's surface above mean sea level (-30 in the Caspian): depths
    from a "msl" source are measured from that surface."""
    WEST, SOUTH, EAST, NORTH = bounds
    pad = 0.02
    g = source.fetch(WEST - pad, SOUTH - pad, EAST + pad, NORTH + pad)
    if g is None:
        print(f"{source.key}: no data in this area, layer left out")
        return None
    d = g.depth
    info = source.info()
    if source.datum_kind == "msl":
        d = d + water_level_m - low_water_m
        info["datum"] = (f"{info['datum']} ({low_water_m:.1f} m here)"
                         if "low-tide drop" in info["datum"] else info["datum"])
        if water_level_m:
            info["datum"] = (f"{info['datum']}; measured from the sea's own "
                             f"surface, {-water_level_m:.1f} m below mean "
                             "sea level")
    value = np.clip(np.round(d * 10), 1, 255)
    value = np.where(np.isnan(d), 0, value).astype("uint8")[::-1]
    rows, cols = value.shape
    check_not_upside_down(source.key, value, (g.west, g.south, g.east, g.north),
                          land, bounds)
    have = value > 0
    print(f"{source.key}: {cols} x {rows} squares, data in "
          f"{100 * have.mean():.0f}%, deeper than 3 m in "
          f"{100 * (value >= 30).sum() / max(1, have.sum()):.0f}% of those")
    payload = rle(value)
    return (chunk(json.dumps(info).encode())
            + struct.pack("<ddddii", g.west, g.south, g.east, g.north, cols, rows)
            + chunk(payload))


# Seconds to wait before each new try of a depth source that failed (its
# server answers 502 at busy times).
RETRY_WAITS = (30, 90)


def fetch_layer(key, bounds, low_water_m, others, land=None,
                water_level_m=0.0):
    """depth_layer for source [key], tried again after a failure. When it
    still fails and [others] other sources are wanted, the layer is left
    out so the area builds from those; with no other source it raises. A
    layer that is upside down always stops the build."""
    for wait in (*RETRY_WAITS, None):
        try:
            return depth_layer(SOURCES[key], bounds, low_water_m, land=land,
                               water_level_m=water_level_m)
        except UpsideDown:
            raise
        except Exception as e:  # noqa: BLE001 - network errors of all kinds
            if wait is None:
                if others:
                    print(f"{key}: failed ({e}), layer left out")
                    return None
                raise
            print(f"{key}: failed ({e}), trying again in {wait} s")
            time.sleep(wait)


def build(area, keys, low_water_m=None):
    """The chart pack for [area] (from areas.py) as bytes. [low_water_m] is
    how far the lowest tide falls below mean sea level here (taken off
    depths measured from mean sea level); None uses the area's low_water_m
    or 3 m. Depths from mean sea level are measured from the area's
    water_level_m (areas.py SEA_LEVELS) when it has one."""
    bounds = area["bounds"]
    water_level_m = area.get("water_level_m", 0.0)
    if low_water_m is None:
        low_water_m = area.get("low_water_m", DEFAULT_LOW_WATER_M)
    WEST, SOUTH, EAST, NORTH = bounds
    cols = round((EAST - WEST) / cell_lon(bounds))
    rows = round((NORTH - SOUTH) / CELL_LAT)
    meta = {
        "area": area["name"],
        "built": datetime.date.today().isoformat(),
        "coastlineCredit": COASTLINE_CREDIT,
    }
    out = bytearray(b"SFCHART2")
    out += struct.pack("<ddddii", WEST, SOUTH, EAST, NORTH, cols, rows)
    out += chunk(json.dumps(meta).encode())
    land = land_grid(bounds, cols, rows)
    out += chunk(rle(land))
    layers = [(k, fetch_layer(k, bounds, low_water_m, len(keys) - 1,
                              land=land, water_level_m=water_level_m))
              for k in keys]
    layers = [(k, l) for k, l in layers if l is not None]
    out += struct.pack("<B", len(layers))
    for _, layer in layers:
        out += layer
    print("chart pack", len(out), "bytes; land grid", cols, "x", rows,
          "; layers:", ", ".join(k for k, _ in layers),
          f"; low-water drop {low_water_m:.1f} m"
          + (f"; sea surface {water_level_m:.1f} m" if water_level_m else ""))
    return bytes(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--area", default="n50w002", help="a key from areas.py")
    ap.add_argument("--sources", default="",
                    help="comma-separated keys from depth_sources.SOURCES "
                         "(default: every source covering the area)")
    ap.add_argument("--low-water", type=float)
    a = ap.parse_args()
    keys = [k.strip() for k in a.sources.split(",") if k.strip()] \
        or depth_sources(a.area)
    out = build(AREAS[a.area], keys, a.low_water)
    with open(a.out, "wb") as f:
        f.write(out)
    print("wrote", a.out)


if __name__ == "__main__":
    main()
