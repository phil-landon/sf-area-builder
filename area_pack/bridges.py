"""Bridges and cables over the water, and how much room is under them.

Plain English: a route for a boat with a mast has to know how high the
bridges on the way are. This script collects the whole world's into one small
file an app can carry, so they show with no signal. Where the bridges are
comes from OpenStreetMap (its bridges, already sorted out by Overture Maps).
How high they are comes from NOAA's charts in US water (public domain), and
elsewhere from the heights sailors have mapped as OpenSeaMap's sea marks.
Most of the world's bridges have no height in either. They are in the file
with none: a height is never guessed.

Steps:
  1. `filter` and `marks`: the heights in OpenStreetMap. The Bridge heights
     workflow runs these two, as they read the whole planet;
  2. `lines`: every bridge in the world, from Overture Maps;
  3. `charts`: NOAA's bridges and overhead cables;
  4. `water`: which of those cross water the published packs show, and
     whether it is water a route can use. PACK_URL says where the packs are;
  5. `merge`: one file.

Between the steps each thing is a record: `from` (map, mark or chart),
`cable`, `line` ([[lon, lat], ...]), `area` (the line is an outline), `rail`,
`foot`, `name`, `opens`, `clear` and `open` (metres), `scale` (0 for the most
detailed charts), and after `water`, `wet` (the shares of the line where the
water begins and ends) and `near` (whether a route can come here).

The file (gzip, JSON):
  {"format": 1, "built": "2026-12-29", "credit": "...",
   "bridges": [[name, flags, [lon, lat, lon, lat, ...], [span, ...]], ...]}
flags: 1 a cable, 2 opens, 4 from an official chart. The line's numbers are
in hundred-thousandths of a degree (about a metre), each after the first pair
the step from the pair before. A span is a part whose height is known:
[lon, lat, half, clear, open, opens], its middle as the step from the line's
first point, half its width in metres (0: all of the bridge), the room under
it closed and open in tenths of a metre (0: not known), rounded down, and 1
if it opens. Heights are above high water.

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
# Heights outside these are mistakes.
LOWEST, HIGHEST = 0.5, 100.0
FOOT = {"footway", "path", "steps", "pedestrian", "cycleway", "service",
        "corridor", "bridleway", "platform"}
MOVABLE = {"bascule", "swing", "lift", "drawbridge", "retractable", "yes",
           "transporter", "submersible", "opening", "movable"}
# What osmium keeps: bridges and cables sailors have mapped as sea marks, and
# any other height given for boats.
FILTERS = ("nwr/seamark:type=bridge,cable_overhead,pipeline_overhead",
           "nwr/seamark:bridge:clearance_height",
           "nwr/seamark:bridge:clearance_height_closed",
           "nwr/seamark:cable_overhead:clearance_height",
           "nwr/maxheight:marine", "w/waterway=river,canal,fairway,tidal_channel")
# Of the rivers and canals, only those with a height limit are kept.
HEIGHTS = ("maxheight", "maxheight:marine", "maxheight:physical")


def filter_pbf(src, out):
    kept = out + ".osm.pbf"
    subprocess.run(["osmium", "tags-filter", "--overwrite", "--no-progress",
                    "-o", kept, src, *FILTERS], check=True)
    subprocess.run(["osmium", "export", "--overwrite", "--no-progress",
                    "-f", "geojsonseq",
                    "--format-option", "print_record_separator=false",
                    "--add-unique-id=type_id", "-o", out, kept], check=True)
    os.remove(kept)


def wanted(tags):
    if tags.get("seamark:type") in ("bridge", "cable_overhead",
                                    "pipeline_overhead"):
        return True
    return any("clearance_height" in k or k in HEIGHTS for k in tags)


def marks(src, out):
    """The features with their heights, as one JSON list."""
    found, seen = [], set()
    with open(src, encoding="utf-8") as f:
        for line in f:
            line = line.strip("\x1e\r\n ")
            if not line:
                continue
            d = json.loads(line)
            tags = d.get("properties") or {}
            if not wanted(tags):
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
                         if k.startswith(("seamark:", "bridge", "maxheight"))
                         or k in ("name", "highway", "railway", "power",
                                  "waterway")}})
    raw = json.dumps(found, ensure_ascii=False, separators=(",", ":"))
    with open(out, "wb") as f:
        f.write(gzip.compress(raw.encode(), 9, mtime=0))
    print(len(found), "features,", os.path.getsize(out), "bytes")



def metres(text, imperial=False):
    """A height as people type it ("17", "2,5 m", "8 ft"), or None."""
    if text is None or isinstance(text, bool):
        return None
    if isinstance(text, (int, float)):
        v = float(text)
    else:
        t = str(text).strip().lower().replace(",", ".")
        feet = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:'|ft|feet)"
                            r"\s*(?:(\d+(?:\.\d+)?)\s*(?:\"|in)?)?", t)
        plain = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:m|metres|meters)?", t)
        if feet:
            v = (float(feet[1]) + float(feet[2] or 0) / 12) * 0.3048
        elif plain:
            v = float(plain[1])
        else:
            return None
    return v if LOWEST <= v <= HIGHEST else None


def from_tags(tags):
    """What OpenStreetMap's tags say of a bridge or cable: `opens`, `clear`,
    `open` and `cable`."""
    kind = tags.get("seamark:type", "")
    cable = kind in ("cable_overhead", "pipeline_overhead")
    part = "seamark:%s:" % (kind if cable else "bridge")
    clear = [metres(tags.get(k)) for k in (
        part + "clearance_height", part + "clearance_height_closed",
        "maxheight:marine")]
    clear = [v for v in clear if v]
    sort = tags.get("seamark:bridge:category", "")
    movable = tags.get("bridge:movable", "no")
    return {
        "cable": cable,
        "opens": sort in ("opening", "swing", "lifting", "bascule", "draw",
                          "transporter") or movable != "no"
        or tags.get("bridge") == "movable",
        # Where two tags differ, the lower.
        "clear": min(clear) if clear else None,
        "open": metres(tags.get(part + "clearance_height_open")),
    }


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
    t = m["tags"]
    said = from_tags(t)
    if not (said["cable"] or t.get("seamark:type") == "bridge"
            or said["clear"] or said["open"]):
        return None  # The height limit of a road.
    at = m["at"]
    return {"from": "mark", "line": at,
            "area": len(at) > 3 and at[0] == at[-1],
            "name": named(t, t.get("name")), **said}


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
    said = from_tags(tags)
    if (g.length * METRES < 12 and not said["clear"] and not said["open"]
            and not said["opens"]):
        return None
    area = g.geom_type == "Polygon"
    way = tags.get("highway")
    return {"from": "map", "area": area,
            "line": [[round(p[0], 6), round(p[1], 6)] for p in
                     (g.exterior if area else g).coords],
            "rail": "railway" in tags and not way,
            "foot": way in FOOT or (not way and "railway" not in tags),
            "name": named(tags, name),
            **said, "opens": said["opens"] or kind == "movable"}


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
    sort = (p.get("CATBRG") or "").strip()
    closed = [metres(p.get(k)) for k in ("VERCLR", "VERCCL", "VERCSA")]
    closed = [v for v in closed if v]
    parts = {"LineString": [g["coordinates"]],
             "MultiLineString": g["coordinates"],
             "Polygon": g["coordinates"][:1],
             "MultiPolygon": [x[0] for x in g["coordinates"]]}[g["type"]]
    for line in parts:
        yield {"from": "chart", "scale": scale, "cable": cable, "line": line,
               "area": "Polygon" in g["type"],
               "name": (p.get("OBJNAM") or "").strip(),
               "foot": sort == "footbridge",
               "opens": any(w in sort for w in (
                   "opening", "swing", "lifting", "bascule", "draw")),
               # With the safe clearance under a live cable, the lower.
               "clear": min(closed) if closed else None,
               "open": metres(p.get("VERCOP"))}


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


def wet_part(line, area, tree, bounds, land):
    """Where a line crosses water: the shares of it where that begins and
    ends, and whether a route can come there. None when it crosses none."""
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
    if best < (1 if small else 2) or (
            not small and best * long / (count - 1) < NARROWEST):
        return None
    rows, cols = land.shape
    r = ((xy[wet, 1] - s) / (n - s) * rows).astype(int).clip(0, rows - 1)
    c = ((xy[wet, 0] - w) / (e - w) * cols).astype(int).clip(0, cols - 1)
    near = any((land[max(0, a - 2):a + 3, max(0, b - 2):b + 3] == 0).any()
               for a, b in zip(r, c))
    i = np.nonzero(wet)[0]
    return ([round(float(share[i[0]]), 3), round(float(share[i[-1]]), 3)],
            bool(near))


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
            out.append({**r, "wet": found[0], "near": found[1]})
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
# How far from a bridge's line its shape on a chart may be drawn, by scale.
CHART_OFF = (35.0, 35.0, 100.0, 200.0, 300.0)
MARK_OFF = 60.0
# Where the charts show bridges this near, they are gone by alone: in US
# water many of the map's heights are in feet.
CHARTED = 1000.0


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


def span_of(record, shape, along):
    """The part of the line [along] that [record]'s height is for."""
    import shapely
    at = [along.project(shapely.Point(p)) for p in shape.coords]
    a, b = min(at), max(at)
    return {"at": (a + b) / 2, "half": max(5.0, (b - a) / 2),
            "clear": record.get("clear"), "open": record.get("open"),
            "opens": bool(record.get("opens"))}


def one_of(spans):
    """Spans over the same water as one, with the least room of any."""
    out = []
    for s in sorted(spans, key=lambda s: s["at"]):
        for o in out:
            if abs(o["at"] - s["at"]) < max(o["half"], s["half"]):
                for k in ("clear", "open"):
                    both = [v for v in (o[k], s[k]) if v]
                    o[k] = min(both) if both else None
                o["opens"] = o["opens"] and s["opens"]
                o["half"] = max(o["half"], s["half"])
                break
        else:
            out.append(dict(s))
    return out


def join(records):
    """The records of one square of the world, as bridges: `line`, `spans`,
    `name`, `opens`, `cable`, `official`."""
    import shapely
    from shapely.ops import linemerge
    records = [r for r in records if r["line"]]
    if not records:
        return []
    plane = Plane(*records[0]["line"][0])
    shapes = [plane.to(r["line"]) for r in records]
    charts = [i for i, r in enumerate(records) if r["from"] == "chart"]
    near_chart = shapely.STRtree([shapes[i] for i in charts])

    def charted(g):
        return len(near_chart.query(g, predicate="dwithin",
                                    distance=CHARTED)) > 0

    names = [(shapely.Polygon(shapes[i].coords), r["name"])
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
        kept = []
        for n, g in enumerate(lines):
            parts = pieces.get(n)
            if not parts or jetty(g, parts, records, shapes, ends):
                continue
            wet = wet_of(g, parts, records, shapes)
            for b in kept:
                if wet.intersection(b["buffer"]).length > 0.8 * wet.length:
                    b["parts"] += parts
                    break
            else:
                kept.append({"g": wet, "buffer": wet.buffer(BESIDE),
                             "parts": list(parts), "spans": [],
                             "cable": False, "official": False})
        done += kept
    for b in done:
        rs = [records[i] for i in b["parts"]]
        b["near"] = any(r.get("near") for r in rs)
        b["name"] = next((r["name"] for r in rs if r.get("name")), "")
        b["opens"] = any(r.get("opens") for r in rs)
        mid = b["g"].interpolate(0.5, normalized=True)
        for area, name in names:
            if area.contains(mid):
                b["name"] = name
        b["map"] = [] if charted(b["g"]) else [
            (records[i], shapes[i]) for i in b["parts"]
            if records[i].get("clear") or records[i].get("open")
            or records[i].get("opens")]
    # The heights: the charts' most detailed first, then the sea marks.
    lines = shapely.STRtree([b["g"] for b in done])
    left = []
    taken = []
    for i in sorted(charts, key=lambda i: records[i]["scale"]):
        r, g = records[i], shapes[i]
        if r.get("cable"):
            continue
        off = CHART_OFF[r["scale"]]
        mid = g.centroid
        near = [int(k) for k in lines.query(g, predicate="dwithin",
                                            distance=off)]
        if near:
            b = done[min(near, key=lambda k: done[k]["g"].distance(mid))]
            detailed = b.setdefault("scale", r["scale"])
            if detailed < r["scale"] and b["spans"]:
                continue
            b["official"] = True
            b["name"] = r.get("name") or b["name"]
            if r.get("clear") or r.get("open") or r.get("opens"):
                b["spans"].append(span_of(r, g, b["g"]))
        elif not any(t.distance(g) < off for t in taken):
            left.append((r, g))
        taken.append(g)
    for i, r in enumerate(records):
        if r["from"] != "mark" or r.get("cable") or charted(shapes[i]):
            continue
        g = shapes[i]
        near = [int(k) for k in lines.query(g, predicate="dwithin",
                                            distance=MARK_OFF)]
        if near:
            b = done[min(near, key=lambda k: done[k]["g"].distance(
                g.centroid))]
            b["name"] = r.get("name") or b["name"]
            if r.get("clear") or r.get("open") or r.get("opens"):
                b["map"].append((r, g))
        else:
            left.append((r, g))
    for b in done:
        for r, g in b.pop("map"):
            s = span_of(r, g, b["g"])
            if g.geom_type == "Point":
                s["half"] = 20.0
            b["spans"].append(s)
        b["spans"] = one_of(b["spans"])
        # A bridge the map says opens somewhere, with no word of where.
        if b["opens"] and b["spans"] and not any(s["opens"]
                                                 for s in b["spans"]):
            b["opens"] = False
    done += alone(left)
    done += cables([(r, g) for r, g in zip(records, shapes)
                    if r.get("cable")], charted)
    out = []
    for b in done:
        if not b["near"] and not any(s["clear"] for s in b["spans"]):
            continue
        out.append(finish(b, plane))
    return out


def jetty(g, parts, records, shapes, ends):
    """Whether a footbridge ends in the water: a jetty, not a bridge."""
    import shapely
    if not all(records[i].get("foot") for i in parts) or any(
            records[i].get("clear") or records[i].get("opens")
            for i in parts):
        return False
    for f in (0, -1):
        end = shapely.Point(g.coords[f])
        for i in parts:
            wet = records[i]["wet"]
            if (shapes[i].distance(end) < 1
                    and ((shapely.Point(shapes[i].coords[0]).distance(end) < 1
                          and wet[0] == 0)
                         or (shapely.Point(shapes[i].coords[-1]).distance(end)
                             < 1 and wet[1] == 1))
                    and len(ends.query(end, predicate="dwithin",
                                       distance=15)) < 2):
                return True
    return False


def wet_of(g, parts, records, shapes):
    """The part of the line [g] over the water, and a little to each side."""
    import shapely
    from shapely.ops import substring
    at = []
    for i in parts:
        for f in records[i]["wet"]:
            at.append(g.project(
                shapes[i].interpolate(f, normalized=True)))
    a, b = max(0, min(at) - 60), min(g.length, max(at) + 60)
    return substring(g, a, b) if b - a > 1 else g


def alone(left):
    """Bridges on a chart, or sea marks, that the map has no line for: as
    their own outlines."""
    import shapely
    out = []
    shapes = [g.buffer(8) for _, g in left]
    if not shapes:
        return out
    whole = shapely.unary_union(shapes)
    tree = shapely.STRtree(shapes)
    for part in getattr(whole, "geoms", [whole]):
        inside = [left[int(i)] for i in tree.query(part, "intersects")]
        rs = [r for r, _ in inside]
        g = (inside[0][1] if len(inside) == 1
             and not rs[0].get("area")
             and inside[0][1].geom_type == "LineString" else part.exterior)
        spans = []
        for r, s in inside:
            if r.get("clear") or r.get("open") or r.get("opens"):
                span = span_of(r, s, g)
                span["half"] = 0 if len(inside) == 1 else s.length / 2
                span["place"] = s.centroid
                spans.append(span)
        out.append({"g": g, "spans": spans, "cable": False,
                    "official": rs[0]["from"] == "chart",
                    "opens": any(r.get("opens") for r in rs),
                    "near": any(r.get("near") for r in rs),
                    "name": next((r["name"] for r in rs if r.get("name")),
                                 "")})
    return out


def cables(found, charted):
    """Overhead cables; those side by side as one, with the least room."""
    out = []
    order = sorted(found, key=lambda x: (x[0].get("scale", 9),
                                         -x[1].length))
    for r, g in order:
        chart = r["from"] == "chart"
        if g.geom_type != "LineString" or (not chart and charted(g)):
            continue
        span = [{"at": g.length / 2, "half": 0, "clear": r.get("clear"),
                 "open": None, "opens": False}] if r.get("clear") else []
        for b in out:
            if g.intersection(b["buffer"]).length > 0.6 * g.length:
                if b["scale"] == r.get("scale", 9) and span:
                    b["spans"] = [min(b["spans"] + span,
                                      key=lambda s: s["clear"])]
                    b["spans"][0]["at"] = b["g"].length / 2
                b["near"] = b["near"] or r.get("near")
                break
        else:
            out.append({"g": g, "spans": span, "cable": True, "opens": False,
                        "official": chart, "near": r.get("near"),
                        "scale": r.get("scale", 9),
                        "buffer": g.buffer(CHART_OFF[r["scale"]] if chart
                                           else BESIDE),
                        "name": r.get("name", "")})
    return out


def finish(b, plane):
    g = b["g"].simplify(4)
    spans = []
    for s in b["spans"]:
        p = s.get("place") or b["g"].interpolate(s["at"])
        spans.append({**s, "place": plane.back(p.x, p.y)})
    return {"name": b["name"], "cable": b["cable"],
            "opens": bool(b["opens"]) or any(s["opens"] for s in spans),
            "official": b["official"],
            "line": [plane.back(x, y) for x, y in g.coords],
            "spans": spans}


def pack(b):
    def hundred(v):
        return round(v * 100000)

    def tenth(v):
        return int(v * 10 + 1e-6) if v else 0

    line, x, y = [], 0, 0
    for lon, lat in b["line"]:
        a, c = hundred(lon), hundred(lat)
        if line and a == x and c == y:
            continue
        line += [a - x, c - y]
        x, y = a, c
    x, y = line[:2]
    spans = [[hundred(s["place"][0]) - x, hundred(s["place"][1]) - y,
              round(s["half"]), tenth(s["clear"]), tenth(s["open"]),
              1 if s["opens"] else 0] for s in b["spans"]]
    flags = b["cable"] | b["opens"] << 1 | b["official"] << 2
    return [b["name"], int(flags), line] + ([spans] if spans else [])


def merge(out, paths):
    import multiprocessing
    squares = collections.defaultdict(list)
    for r in read(paths):
        x, y = r["line"][len(r["line"]) // 2]
        squares[math.floor(x), math.floor(y)].append(r)
    with multiprocessing.Pool() as pool:
        found = [b for some in pool.imap_unordered(
            join, squares.values(), chunksize=8) for b in some]
    # In order by place, so that the file is the same from the same input.
    found.sort(key=lambda b: (b["line"][0][1], b["line"][0][0], b["name"]))
    raw = json.dumps({
        "format": FORMAT, "built": datetime.date.today().isoformat(),
        "credit": CREDIT, "bridges": [pack(b) for b in found]},
        ensure_ascii=False, separators=(",", ":"))
    with open(out, "wb") as f:
        f.write(gzip.compress(raw.encode(), 9, mtime=0))
    known = sum(any(s["clear"] for s in b["spans"]) for b in found)
    print(len(found), "bridges and cables,", known, "with a height,",
          sum(b["official"] for b in found), "from charts,",
          os.path.getsize(out), "bytes")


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
