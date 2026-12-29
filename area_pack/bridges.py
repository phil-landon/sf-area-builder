"""Bridges and overhead cables over the water boats use.

Plain English: a boat with a mast has to know which bridges are on her way.
This script collects the whole world's into one small file an app can carry,
so it can name them with no signal. It says where they are and what they are
called, and never how high: few heights are known, and a wrong one is worse
than none.

Where they are comes from OpenStreetMap (its bridges, already sorted out by
Overture Maps, and the sea marks OpenSeaMap adds), and in US water from
NOAA's charts too (public domain).

Steps:
  1. `filter` and `marks`: the sea marks in OpenStreetMap. The Bridges
     workflow runs these two, as they read the whole planet;
  2. `lines`: every bridge in the world, from Overture Maps;
  3. `charts`: NOAA's bridges and overhead cables;
  4. `water`: which of those cross water the published packs show and a route
     can use. PACK_URL says where the packs are;
  5. `merge`: one file.

Between the steps each thing is a record: `from` (map, mark or chart),
`cable`, `line` ([[lon, lat], ...]), `area` (the line is an outline), `rail`,
`foot`, `name`, `scale` (0 for the most detailed charts), and after `water`,
`wet` (the shares of the line where the water begins and ends).

The file (gzip, JSON):
  {"format": 1, "built": "2026-12-29", "credit": "...",
   "bridges": [[name, cable, [lon, lat, lon, lat, ...]], ...]}
cable is 1 for a cable or pipe, 0 for a bridge. The numbers are in
ten-thousandths of a degree (about 10 m), each after the first pair the step
from the pair before.

Usage:
  python3 area_pack/bridges.py filter IN.osm.pbf OUT.geojsonseq
  python3 area_pack/bridges.py marks IN.geojsonseq OUT.json.gz
  python3 area_pack/bridges.py lines OUT.jsonl
  python3 area_pack/bridges.py charts OUT.jsonl
  python3 area_pack/bridges.py water OUT.jsonl IN...
  python3 area_pack/bridges.py merge OUT.json.gz IN.jsonl...
"""

import collections
import datetime
import gzip
import json
import math
import os
import re

import struct
import subprocess
import sys
import time
import urllib.parse
import urllib.request

FORMAT = 1
CREDIT = "© OpenStreetMap contributors, Overture Maps Foundation; NOAA (US)"
METRES = 111195.0
FOOT = {"footway", "path", "steps", "pedestrian", "cycleway", "service",
        "corridor", "bridleway", "platform"}
# What osmium keeps: bridges and cables sailors have mapped as sea marks.
MARKS = ("bridge", "cable_overhead", "pipeline_overhead")
FILTERS = ("nwr/seamark:type=" + ",".join(MARKS),)


def filter_pbf(src, out):
    kept = out + ".osm.pbf"
    subprocess.run(["osmium", "tags-filter", "--overwrite", "--no-progress",
                    "-o", kept, src, *FILTERS], check=True)
    subprocess.run(["osmium", "export", "--overwrite", "--no-progress",
                    "-f", "geojsonseq",
                    "--format-option", "print_record_separator=false",
                    "--add-unique-id=type_id", "-o", out, kept], check=True)
    os.remove(kept)


def marks(src, out):
    """The sea marks as one JSON list."""
    found, seen = [], set()
    with open(src, encoding="utf-8") as f:
        for line in f:
            line = line.strip("\x1e\r\n ")
            if not line:
                continue
            d = json.loads(line)
            tags = d.get("properties") or {}
            if tags.get("seamark:type") not in MARKS:
                continue
            g = d["geometry"]
            c = g["coordinates"]
            while c and isinstance(c[0], list) and isinstance(c[0][0], list):
                c = c[0]
            if g["type"] == "Point":
                c = [c]
            key = json.dumps([tags, c[0]], sort_keys=True)
            if key in seen:
                continue
            seen.add(key)
            found.append({
                "id": d.get("id"), "type": g["type"],
                "at": [[round(x, 6), round(y, 6)] for x, y in c],
                "tags": {k: v for k, v in tags.items()
                         if k.startswith("seamark:") or k in (
                             "name", "bridge:name")}})
    raw = json.dumps(found, ensure_ascii=False, separators=(",", ":"))
    with open(out, "wb") as f:
        f.write(gzip.compress(raw.encode(), 9, mtime=0))
    print(len(found), "features,", os.path.getsize(out), "bytes")



def named(tags, name=None):
    return (tags.get("bridge:name") or tags.get("seamark:name")
            or tags.get("seamark:bridge:name") or name or "").strip()


def write(path, records):
    with open(path, "w", encoding="utf-8") as f:
        n = 0
        for r in records:
            f.write(json.dumps({k: v for k, v in r.items()
                                if v is not None and v is not False
                                and v != ""},
                               ensure_ascii=False, separators=(",", ":")))
            f.write("\n")
            n += 1
    print(n, "records")


def read(paths):
    """The records of several files; a file of `marks` as well."""
    for p in paths:
        if p.endswith(".gz"):
            with gzip.open(p, "rt", encoding="utf-8") as f:
                for m in json.load(f):
                    r = from_mark(m)
                    if r:
                        yield r
            continue
        with open(p, encoding="utf-8") as f:
            for line in f:
                yield json.loads(line)


def from_mark(m):
    t, at = m["tags"], m["at"]
    if t.get("seamark:type") not in MARKS:
        return None
    return {"from": "mark", "line": at,
            "cable": t["seamark:type"] != "bridge",
            "area": len(at) > 3 and at[0] == at[-1],
            "name": named(t, t.get("name"))}


# ---- every bridge, from Overture Maps

OVERTURE = "overturemaps-us-west-2/release/"


def from_overture(out):
    import pyarrow.compute as pc
    import pyarrow.dataset as ds
    import pyarrow.fs as fs
    import shapely

    s3 = fs.S3FileSystem(anonymous=True, region="us-west-2")
    last = max(x.path for x in s3.get_file_info(fs.FileSelector(OVERTURE)))
    print(last)
    data = ds.dataset(last + "/theme=base/type=infrastructure/",
                      filesystem=s3, format="parquet")

    def records():
        for b in data.scanner(
                columns=["class", "names", "source_tags", "geometry"],
                filter=pc.field("subtype") == "bridge",
                batch_size=65536).to_batches():
            shapes = shapely.from_wkb(
                b["geometry"].to_numpy(zero_copy_only=False))
            for i, g in enumerate(shapes):
                kind = b["class"][i].as_py()
                tags = dict(b["source_tags"][i].as_py() or [])
                name = (b["names"][i].as_py() or {}).get("primary")
                r = overture_record(g, kind, tags, name)
                if r:
                    yield r

    write(out, records())


def overture_record(g, kind, tags, name):
    """One of Overture's bridges, or None for one that can't matter."""
    if kind == "bridge_support" or g.geom_type not in ("LineString",
                                                       "Polygon"):
        return None
    if g.length * METRES < 12:
        return None
    area = g.geom_type == "Polygon"
    way = tags.get("highway")
    return {"from": "map", "area": area,
            "line": [[round(p[0], 6), round(p[1], 6)] for p in
                     (g.exterior if area else g).coords],
            "rail": "railway" in tags and not way,
            "foot": way in FOOT or (not way and "railway" not in tags),
            "name": named(tags, name)}


# ---- NOAA's charts

NOAA = ("https://gis.charttools.noaa.gov/arcgis/rest/services/encdirect/"
        "enc_%s/MapServer/%d/query?")
# The bridges and the overhead cables and pipes at each scale, the most
# detailed first.
NOAA_LAYERS = [("berthing", (40, 64), (41, 43)),
               ("harbour", (87, 141), (88, 92)),
               ("approach", (91, 146), (92, 96)),
               ("coastal", (73, 108), (74, 75)),
               ("general", (61, 77), ())]


def from_noaa(out):
    def records():
        for scale, (chart, bridges, cables) in enumerate(NOAA_LAYERS):
            for layer in bridges + cables:
                for f in noaa_layer(chart, layer):
                    yield from noaa_records(f, scale, layer in cables)

    write(out, records())


def fetch(url):
    ask = urllib.request.Request(url, headers={
        "User-Agent": "area-pack-builder/1"})
    for wait in (5, 20, 60, None):
        try:
            with urllib.request.urlopen(ask, timeout=120) as f:
                return f.read()
        except OSError:
            if wait is None:
                raise
            time.sleep(wait)


def noaa_layer(chart, layer):
    first = 0
    while True:
        q = urllib.parse.urlencode({
            "where": "1=1", "outFields": "*", "outSR": 4326, "f": "geojson",
            "resultOffset": first, "resultRecordCount": 1000,
            "geometryPrecision": 6})
        d = json.loads(fetch(NOAA % (chart, layer) + q))
        if "features" not in d:
            raise ValueError(str(d)[:200])
        yield from d["features"]
        if len(d["features"]) < 1000:
            return
        first += 1000


def noaa_records(feature, scale, cable):
    p, g = feature["properties"], feature.get("geometry")
    if not g:
        return
    parts = {"LineString": [g["coordinates"]],
             "MultiLineString": g["coordinates"],
             "Polygon": g["coordinates"][:1],
             "MultiPolygon": [x[0] for x in g["coordinates"]]}[g["type"]]
    for line in parts:
        yield {"from": "chart", "scale": scale, "cable": cable, "line": line,
               "area": "Polygon" in g["type"],
               "name": (p.get("OBJNAM") or "").strip(),
               "foot": (p.get("CATBRG") or "") == "footbridge"}


# ---- which of them cross water

def sections(raw):
    b = gzip.decompress(raw)
    n, = struct.unpack_from("<I", b, 8)
    p, out = 12 + n, {}
    for s in json.loads(b[12:12 + n])["sections"]:
        out[s["kind"]] = b[p:p + s["bytes"]]
        p += s["bytes"]
    return out


def drawn_land(b):
    """The outlines of the most detailed land layer in a pack's map."""
    n, = struct.unpack_from("<I", b, 8)
    m = json.loads(b[12:12 + n])
    p = 12 + n
    best = max((x for x in m["layers"] if x["name"] == "land"),
               key=lambda x: x["maxZoom"])
    west, south = m["bounds"][:2]

    def number():
        nonlocal p
        r = s = 0
        while True:
            x = b[p]
            p += 1
            r |= (x & 127) << s
            if x < 128:
                return r
            s += 7

    out = []
    for layer in m["layers"]:
        for _ in range(layer["count"]):
            p += 1
            name = number()
            p += name
            rings, x, y = [], 0, 0
            for _ in range(number()):
                ring = []
                for _ in range(number()):
                    a, c = number(), number()
                    x += (a >> 1) ^ -(a & 1)
                    y += (c >> 1) ^ -(c & 1)
                    ring.append((west + x * 1e-5, south + y * 1e-5))
                rings.append(ring)
            if layer is best:
                out.append(rings)
        if layer is best:
            return out
    return out


def chart_land(b):
    """The pack's depth squares: its bounds, and which squares are land."""
    import numpy as np
    w, s, e, n, cols, rows = struct.unpack_from("<ddddii", b, 8)
    p = 48
    k, = struct.unpack_from("<I", b, p)
    p += 4 + k
    k, = struct.unpack_from("<I", b, p)
    a = np.frombuffer(b[p + 4:p + 4 + k], np.uint8).reshape(-1, 3)
    runs = a[:, 1].astype(int) | (a[:, 2].astype(int) << 8)
    return (w, s, e, n), np.repeat(a[:, 0], runs).reshape(rows, cols)


# Water narrower than this under a bridge is a ditch.
NARROWEST = 14.0
# Up rivers and in harbours the packs' depth squares are all land, though a
# boat gets there: bridges this wide count too, within this of water a route
# can use.
WIDE = 40.0
UPRIVER = 5 * 1852.0


def wet_part(line, area, tree, bounds, land):
    """Where a line crosses water: the shares of it where that begins and
    ends. None when it crosses none that a route can use."""
    import numpy as np
    import shapely
    g = shapely.LineString(line) if len(line) > 1 else shapely.Point(line[0])
    w, s, e, n = bounds
    k = math.cos(math.radians(g.centroid.y))
    long = shapely.transform(g, lambda a: a * [METRES * k, METRES]).length
    count = max(2, int(long / 8) + 1)
    share = np.linspace(0, 1, count)
    pts = (shapely.line_interpolate_point(g, share, normalized=True)
           if len(line) > 1 else np.array([g, g]))
    xy = shapely.get_coordinates(pts)
    wet = ((xy[:, 0] >= w) & (xy[:, 0] <= e)
           & (xy[:, 1] >= s) & (xy[:, 1] <= n))
    wet[tree.query(pts, predicate="intersects")[0]] = False
    best = run = 0
    for q in wet:
        run = run + 1 if q else 0
        best = max(best, run)
    small = area or len(line) == 1
    across = best * long / (count - 1)
    if best < (1 if small else 2) or not small and across < NARROWEST:
        return None
    rows, cols = land.shape
    r = ((xy[wet, 1] - s) / (n - s) * rows).astype(int).clip(0, rows - 1)
    c = ((xy[wet, 0] - w) / (e - w) * cols).astype(int).clip(0, cols - 1)
    near = any((land[max(0, a - 2):a + 3, max(0, b - 2):b + 3] == 0).any()
               for a, b in zip(r, c))
    if not near:
        if across < WIDE:
            return None
        a, b = r[len(r) // 2], c[len(c) // 2]
        up = int(UPRIVER / ((n - s) * METRES / rows)) + 1
        side = int(UPRIVER / ((e - w) * METRES * k / cols)) + 1
        if not (land[max(0, a - up):a + up + 1,
                     max(0, b - side):b + side + 1] == 0).any():
            return None
    i = np.nonzero(wet)[0]
    return [round(float(share[i[0]]), 3), round(float(share[i[-1]]), 3)]


def wet_square(job):
    import shapely
    url, records = job
    got = sections(fetch(url))
    shapes = [shapely.Polygon(r[0], [h for h in r[1:] if len(h) > 2])
              for r in drawn_land(got["map"]) if len(r[0]) > 2]
    tree = shapely.STRtree(shapes)
    bounds, land = chart_land(got["chart"])
    out = []
    for r in records:
        found = wet_part(r["line"], r.get("area"), tree, bounds, land)
        if found:
            out.append({**r, "wet": found})
    return out


def over_water(out, paths):
    import multiprocessing
    base = os.environ["PACK_URL"].rstrip("/") + "/"
    areas = [a for a in json.loads(fetch(base + "areas.json"))["areas"]
             if not a.get("inland")]
    rows = collections.defaultdict(list)
    for a in areas:
        w, s, e, n = a["bounds"]
        for y in range(math.floor(s), math.ceil(n)):
            rows[y].append((w, s, e, n, base + a["url"]))
    jobs = collections.defaultdict(list)
    for r in read(paths):
        x, y = r["line"][len(r["line"]) // 2]
        for w, s, e, n, url in rows[math.floor(y)]:
            if w <= x <= e and s <= y <= n:
                jobs[url].append(r)
                break
    print(len(jobs), "packs")
    with multiprocessing.Pool() as pool:
        write(out, (r for some in pool.imap_unordered(wet_square,
                                                      jobs.items())
                    for r in some))


# ---- one file

# Two lines this near each other, the same sort, are one bridge: the two
# carriageways of a motorway.
BESIDE = 45.0
# How far from the map's a chart may draw the same bridge, by scale.
CHART_OFF = (35.0, 35.0, 100.0, 200.0, 300.0)
MARK_OFF = 60.0


class Plane:
    """Metres on flat ground round a place."""

    def __init__(self, lon, lat):
        self.lon, self.lat = lon, lat
        self.k = math.cos(math.radians(lat)) * METRES

    def to(self, line):
        import shapely
        p = [((x - self.lon) * self.k, (y - self.lat) * METRES)
             for x, y in line]
        if len(p) == 1 or all(q == p[0] for q in p):
            return shapely.Point(p[0])
        return shapely.LineString(p)

    def back(self, x, y):
        return self.lon + x / self.k, self.lat + y / METRES


def join(records):
    """The records of one square of the world, as (name, cable, line)."""
    import shapely
    from shapely.ops import linemerge
    plane = Plane(*records[0]["line"][0])
    shapes = [plane.to(r["line"]) for r in records]
    areas = [(shapely.Polygon(shapes[i].coords), r["name"])
             for i, r in enumerate(records)
             if r["from"] == "map" and r.get("area") and r.get("name")
             and len(r["line"]) > 3]
    done = []
    for rail in (False, True):
        mine = [i for i, r in enumerate(records)
                if r["from"] == "map" and not r.get("area")
                and bool(r.get("rail")) == rail
                and shapes[i].geom_type == "LineString"]
        if not mine:
            continue
        merged = linemerge([shapes[i] for i in mine])
        lines = sorted(getattr(merged, "geoms", [merged]),
                       key=lambda g: -g.length)
        # Which pieces are in each line.
        tree = shapely.STRtree(lines)
        pieces = collections.defaultdict(list)
        for i in mine:
            mid = shapes[i].interpolate(0.5, normalized=True)
            pieces[int(tree.nearest(mid))].append(i)
        ends = shapely.STRtree([shapes[i] for i in mine])
        found = []
        for n, g in enumerate(lines):
            parts = pieces.get(n)
            if not parts or jetty(g, parts, records, shapes, ends):
                continue
            mid = g.interpolate(0.5, normalized=True)
            name = best_name([records[i].get("name") for i in parts], rail)
            name = next((n for a, n in areas if a.contains(mid)), name)
            found.append((name, False, wet_of(g, parts, records, shapes)))
        done += one_of(found, lambda _: BESIDE)
    # Those only the charts or the sea marks have.
    for cable in (False, True):
        more = sorted(
            (i for i, r in enumerate(records) if r["from"] != "map"
             and bool(r.get("cable")) == cable
             and not (cable and shapes[i].geom_type == "Point")),
            key=lambda i: (records[i].get("scale", 9), -shapes[i].length))
        has = [[k, n, g, BESIDE] for n, k, g in done if k == cable]
        for i in more:
            r, g = records[i], shapes[i]
            off = CHART_OFF[r["scale"]] if "scale" in r else MARK_OFF
            same = next((h for h in has if g.distance(h[2]) < off
                         and (not cable or beside(g, h[2], off))), None)
            if same:
                same[1] = same[1] or r.get("name", "")
                continue
            if g.geom_type == "Point":
                g = g.buffer(20, quad_segs=2).exterior
            has.append([cable, r.get("name", ""), g, off])
        done = [d for d in done if d[1] != cable] + [
            (n, k, g) for k, n, g, _ in has]
    return [(name, cable, [plane.back(x, y) for x, y in g.simplify(8).coords])
            for name, cable, g in done]


# "Bridge" and "viaduct" in the languages with the most of them.
BRIDGE_WORDS = re.compile(
    r"bridge|viadu|causeway|br[uü](?:ck|gg|g\b)|br(?:u|o|ø)(?:en|a|n)?\b|pont"
    r"|puente|k[oö]pr[uü]|\bmost\b|silta|jembatan|γέφυρα|мост|міст|橋|大桥|桥|대교|교$"
    r"|جسر|גשר|สะพาน|cầu", re.IGNORECASE)


def best_name(names, rail):
    """A bridge's name from those of the roads or tracks on it: one that says
    it is a bridge, or else the road's. A railway's own ("East Coast Line") is
    no help at the bridge."""
    names = [n for n in names if n]
    sure = [n for n in names if BRIDGE_WORDS.search(n)]
    return (sure or ([] if rail else names) or [""])[0]


def beside(g, other, off):
    return g.intersection(other.buffer(off)).length > 0.6 * g.length


def one_of(lines, off):
    """The longest of those that run beside each other."""
    kept = []
    for name, cable, g in sorted(lines, key=lambda x: -x[2].length):
        for k in kept:
            if g.intersection(k[3]).length > 0.8 * g.length:
                k[0] = best_name([k[0], name], False)
                break
        else:
            kept.append([name, cable, g, g.buffer(off(g))])
    return [tuple(k[:3]) for k in kept]


def jetty(g, parts, records, shapes, ends):
    """Whether a footbridge ends in the water: a jetty, not a bridge."""
    import shapely
    if not all(records[i].get("foot") for i in parts):
        return False
    for f in (0, -1):
        end = shapely.Point(g.coords[f])
        if len(ends.query(end, predicate="dwithin", distance=15)) > 1:
            continue
        for i in parts:
            first, last = (shapely.Point(shapes[i].coords[k])
                           for k in (0, -1))
            wet = records[i]["wet"]
            if (first.distance(end) < 1 and wet[0] == 0
                    or last.distance(end) < 1 and wet[1] == 1):
                return True
    return False


def wet_of(g, parts, records, shapes):
    """The part of the line [g] over the water, and a little to each side."""
    from shapely.ops import substring
    at = [g.project(shapes[i].interpolate(f, normalized=True))
          for i in parts for f in records[i]["wet"]]
    a, b = max(0, min(at) - 60), min(g.length, max(at) + 60)
    return substring(g, a, b) if b - a > 1 else g


def pack(name, cable, coords):
    line, x, y = [], 0, 0
    for lon, lat in coords:
        a, c = round(lon * 10000), round(lat * 10000)
        if line and a == x and c == y:
            continue
        line += [a - x, c - y]
        x, y = a, c
    return [name, int(cable), line]


def merge(out, paths):
    import multiprocessing
    squares = collections.defaultdict(list)
    for r in read(paths):
        x, y = r["line"][len(r["line"]) // 2]
        squares[math.floor(x), math.floor(y)].append(r)
    with multiprocessing.Pool() as pool:
        found = [pack(*b) for some in pool.imap_unordered(
            join, squares.values(), chunksize=8) for b in some]
    # One too short to have two ends can't be gone under. In order by place,
    # so that the file is the same from the same input.
    found = sorted((b for b in found if len(b[2]) > 3),
                   key=lambda b: (b[2][1], b[2][0], b))
    raw = json.dumps({
        "format": FORMAT, "built": datetime.date.today().isoformat(),
        "credit": CREDIT, "bridges": found},
        ensure_ascii=False, separators=(",", ":"))
    with open(out, "wb") as f:
        f.write(gzip.compress(raw.encode(), 9, mtime=0))
    print(sum(not b[1] for b in found), "bridges,",
          sum(b[1] for b in found), "cables,", os.path.getsize(out), "bytes")


STEPS = {"filter": filter_pbf, "marks": marks, "lines": from_overture,
         "charts": from_noaa}


def main(args):
    if args[:1] == ["water"] and len(args) > 2:
        over_water(args[1], args[2:])
    elif args[:1] == ["merge"] and len(args) > 2:
        merge(args[1], args[2:])
    elif args and args[0] in STEPS and len(args) == (
            3 if args[0] in ("filter", "marks") else 2):
        STEPS[args[0]](*args[1:])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
