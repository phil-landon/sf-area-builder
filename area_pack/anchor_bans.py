"""Where anchoring is banned, or has rules of its own.

Plain English: many bays, wrecks, cables and nature reserves may not be
anchored in. This script collects what free lists say about the whole world
into one small file an app can carry, so it can say so with no signal. It
says where a ban is known, never that anchoring is allowed: no list is
complete.

Where they come from, best first:
  fr   France and its islands: Shom's areas with rules for ships (Licence
       Ouverte 2.0);
  us   the United States: the restricted areas in NOAA's chart files (public
       domain). Its map service leaves out what each area restricts, so the
       files themselves are read;
  gb   England: the one byelaw against anchoring (Open Government Licence),
       copied by hand below;
  osm  everywhere else: the sea marks volunteers draw in OpenStreetMap
       (ODbL). One that an official list has too is left out.

Steps:
  1. `filter` and `world`: OpenStreetMap's, from the whole planet;
  2. `france`: Shom's, from its service;
  3. `us`: NOAA's, from the folder its chart files were unpacked in. Needs
     GDAL's ogr2ogr;
  4. `merge`: one file.

The first three write {"areas": [record, ...], "covered": [polygon, ...]} as
JSON. A record is {"kind": "ban" or "rule", "from": "fr", "polygon":
[outline, hole, ...], "dates": ["0615", "0915"] or absent, "note": what the
list says in English, "note_local": and in its own language}. covered is the
water an official list is for.

The file (gzip, JSON):
  {"format": 1, "built": "2026-12-29", "credit": "...",
   "areas": [[kind, from, dates, note, note_local, [outline, hole, ...]], ...],
   "covered": [[outline, hole, ...], ...]}
dates is "" or "0615-0915" (month and day, first to last, each year). An
outline is [lon, lat, lon, lat, ...] in hundred-thousandths of a degree
(about 1 m), each after the first pair the step from the pair before; the
last corner joins the first.

Usage:
  python3 area_pack/anchor_bans.py filter IN.osm.pbf OUT.geojsonseq
  python3 area_pack/anchor_bans.py world IN.geojsonseq OUT.json
  python3 area_pack/anchor_bans.py france OUT.json
  python3 area_pack/anchor_bans.py us FOLDER OUT.json
  python3 area_pack/anchor_bans.py merge OUT.json.gz IN.json...
"""

import collections
import concurrent.futures
import datetime
import glob
import gzip
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

from shapely import STRtree, make_valid
from shapely.geometry import Polygon, box, mapping, shape
from shapely.ops import unary_union

FORMAT = 1
CREDIT = ("Shom, Licence Ouverte 2.0; NOAA (US); Marine Management "
          "Organisation, Open Government Licence v3.0; "
          "© OpenStreetMap contributors")
# Corners nearer than this to a straight line are dropped (degrees, 3 m), and
# areas smaller than this are left out (square degrees, about 100 m2).
SIMPLER, TINY = 0.00003, 1e-8
# The same for the water a list is for, about 1 km.
COVERED = 0.01
# A list with less than this share of what is published isn't published.
KEEP = 0.8
TAG = "seamark:restricted_area:restriction"
BANS = {"no_anchoring", "no_anchorage"}
RULES = {"restricted_anchoring", "restricted_anchorage"}
SHOM = "https://services.data.shom.fr/INSPIRE/wfs"
SHOM_AREAS = "REGLEMENTATION_NAVIGATION_BDD_WFS:resare_polygon"
SHOM_SEA = "ESPACES_MARITIMES_BDD_WFS:au_territorial_sea"
AGENT = {"User-Agent": "area-pack-builder/1"}
# The lines the territorial sea is measured from, and how far landward of them
# to take a bay, harbour or river mouth as French too (degrees, 25 to 40 km).
SHOM_BASE = "DELMAR_BDD_WFS:au_baseline"
INLAND = 0.35
# Bays, rivers and lagoons behind a coast that has no such line: Morbihan and
# the Vilaine, the Loire, La Rochelle, the Gironde, Arcachon and the lagoons of
# the Gulf of Lion, as west, south, east, north.
BEHIND = [(-3.2, 47.45, -2.2, 47.75), (-2.3, 47.1, -1.5, 47.4),
          (-1.6, 45.6, -0.7, 46.4), (-1.3, 44.8, -0.5, 45.7),
          (-1.3, 44.5, -0.9, 44.8), (2.9, 42.6, 3.2, 43.3),
          (3.2, 43.2, 5.1, 43.75)]
# Charts less detailed than this show too little near a coast.
SCALE = 400000
# Allonby Bay Highly Protected Marine Area Anchoring Byelaw 2025, schedule 1,
# in force since 30 July 2026: degrees and minutes north and west. The last
# side is the high water line, which COAST follows roughly from point 7 back
# to point 1.
ALLONBY = [(54, 43.8886, 3, 28.8481), (54, 44.2593, 3, 29.9114),
           (54, 44.3254, 3, 30.8564), (54, 45.2827, 3, 33.0106),
           (54, 46.4827, 3, 31.5016), (54, 47.2439, 3, 29.2921),
           (54, 46.0841, 3, 25.9840)]
COAST = [(-3.4339, 54.7645), (-3.4357, 54.7607), (-3.4390, 54.7563),
         (-3.4517, 54.7481), (-3.4589, 54.7420), (-3.4632, 54.7393),
         (-3.4718, 54.7362)]


# "See French sailing directions" and the like, which say nothing of the area.
ELSEWHERE = re.compile(
    r"\s*\(?\s*(for [^.()]*,\s*)?"
    r"(please )?(see|consult|refer to)( the)? french sailing directions?\s*\.?"
    r"\s*\)?|\s*\(?\s*(pour [^.()]*,\s*)?(voir|consulter|se reporter aux|cf\.?)( les| aux)? "
    r"instructions nautiques[^.()]*\.?\s*\)?", re.I)


def words_of(note):
    """What a list says of an area, without where else to look."""
    text = " ".join(ELSEWHERE.sub(" ", " ".join(str(note or "").split()))
                    .split())
    text = re.sub(r"\s+([.,])", r"\1", text).strip(" ,;")
    return text if len(text) > 2 else ""


def polygons(geometry):
    """The parts of a geometry that have an area, mended if they cross
    themselves."""
    g = geometry if geometry.is_valid else make_valid(geometry)
    if g.geom_type == "Polygon":
        return [g] if g.area > TINY else []
    return [p for part in getattr(g, "geoms", []) for p in polygons(part)]


def codes(value):
    """The list in a chart's restriction field, however it was written."""
    if isinstance(value, (list, tuple)):
        value = ",".join(str(v) for v in value)
    return set(re.findall(r"\d+", re.sub(r"^\(\d+:", "", str(value or ""))))


def kind_of(value):
    """Chart code 1 is anchoring prohibited, 2 anchoring restricted."""
    found = codes(value)
    return "ban" if "1" in found else "rule" if "2" in found else None


def dates_of(start, end):
    """Charts write a yearly date as --MMDD."""
    got = [re.fullmatch(r"--(\d\d)(\d\d)", str(d or "")) for d in (start, end)]
    if not all(got) or not all(1 <= int(m[1]) <= 12 and 1 <= int(m[2]) <= 31
                               for m in got):
        return None
    return [m[1] + m[2] for m in got]


def record(kind, source, polygon, dates=None, note="", local=""):
    out = {"kind": kind, "from": source,
           "polygon": [list(map(list, r)) for r in
                       mapping(polygon)["coordinates"]]}
    if dates:
        out["dates"] = dates
    note, local = words_of(note), words_of(local)
    if note:
        out["note"] = note
    if local and local != note:
        out["note_local"] = local
    return out


# OpenStreetMap

def filter_pbf(src, out):
    kept = out + ".osm.pbf"
    subprocess.run(["osmium", "tags-filter", "--overwrite", "--no-progress",
                    "-o", kept, src, f"wr/{TAG}"], check=True)
    subprocess.run(["osmium", "export", "--overwrite", "--no-progress",
                    "--geometry-types=polygon", "-f", "geojsonseq",
                    "--format-option", "print_record_separator=false",
                    "--add-unique-id=type_id", "-o", out, kept], check=True)
    os.remove(kept)


def world(features):
    out = []
    for f in features:
        tags = f.get("properties") or {}
        words = {w.strip() for w in re.split("[;,]", tags.get(TAG) or "")}
        kind = "ban" if words & BANS else "rule" if words & RULES else None
        if kind is None:
            continue
        dates = dates_of(tags.get("seamark:restricted_area:period_start"),
                         tags.get("seamark:restricted_area:period_end"))
        out += [record(kind, "osm", p, dates)
                for p in polygons(shape(f["geometry"]))]
    return {"areas": out, "covered": []}


# France

def shom(layer):
    query = urllib.parse.urlencode({
        "service": "WFS", "version": "2.0.0", "request": "GetFeature",
        "typeNames": layer, "outputFormat": "application/json",
        "srsName": "EPSG:4326"})
    for wait in (10, 60, 0):
        try:
            with urllib.request.urlopen(urllib.request.Request(
                    f"{SHOM}?{query}", headers=AGENT), timeout=300) as r:
                got = json.load(r)
            break
        except OSError:
            if not wait:
                raise
            time.sleep(wait)
    if len(got["features"]) != got["numberMatched"]:
        raise ValueError(f"{layer}: {len(got['features'])} of "
                         f"{got['numberMatched']}")
    return got["features"]


def france(areas, sea, base=()):
    out = []
    for f in areas:
        p = f["properties"]
        kind = kind_of(p.get("restrn"))
        if kind:
            out += [record(kind, "fr", g,
                           dates_of(p.get("persta"), p.get("perend")),
                           p.get("inform"), p.get("ninfom"))
                    for g in polygons(shape(f["geometry"]))]
    sea = [g for f in sea for g in polygons(shape(f["geometry"]))]
    return {"areas": out, "covered": covered(
        sea + inland(sea, [shape(f["geometry"]) for f in base])
        + [box(*b) for b in BEHIND if base])}


def inland(sea, base):
    """The water behind the territorial sea: bays, harbours and the straits
    between islands, which it stops short of."""
    whole = unary_union(sea)
    lines = unary_union(base)
    # Square ends stop at a border; what lies beyond the far side of the
    # territorial sea is another country's.
    strip = lines.buffer(INLAND, cap_style="flat").difference(
        whole.buffer(COVERED / 2))
    near = [p for p in polygons(strip) if p.distance(lines) < COVERED]
    # An island with the sea all round it.
    return near + [Polygon(r) for p in polygons(whole) for r in p.interiors]


def covered(parts):
    whole = unary_union([p.buffer(COVERED) for p in parts])
    return [[list(map(list, r)) for r in mapping(p)["coordinates"]]
            for p in polygons(whole.simplify(COVERED))]


# The United States

def chart(path):
    """(scale, areas, water) of one chart file, its updates applied."""
    with tempfile.TemporaryDirectory() as d:
        def layer(name):
            out = os.path.join(d, name + ".json")
            done = subprocess.run(
                ["ogr2ogr", "-f", "GeoJSON", out, path, name],
                env={**os.environ, "OGR_S57_OPTIONS":
                     "RETURN_PRIMITIVES=OFF,UPDATES=APPLY,LIST_AS_STRING=ON"},
                capture_output=True, text=True)
            # Newer versions leave an empty file behind.
            if not os.path.exists(out) or not os.path.getsize(out):
                # A chart with none of them has no such layer.
                if "Couldn't fetch requested layer" in done.stderr:
                    return []
                raise ValueError(f"{path} {name}: {done.stderr[-300:]}")
            with open(out, encoding="utf-8") as f:
                return json.load(f)["features"]
        about = layer("DSID")
        scale = int(about[0]["properties"]["DSPM_CSCL"])
        if scale > SCALE:
            return scale, [], []
        water = [f["geometry"] for f in layer("M_COVR")
                 if f["geometry"] and f["properties"].get("CATCOV") == 1]
        areas = [(f["geometry"], f["properties"]) for f in layer("RESARE")
                 if f["geometry"] and kind_of(f["properties"].get("RESTRN"))]
    return scale, areas, water


def united_states(charts):
    """Each place from its most detailed chart only, and an area cut by the
    edge of a chart joined up again."""
    same, seen = collections.defaultdict(list), []
    by_scale = collections.defaultdict(list)
    for scale, areas, water in charts:
        by_scale[scale].append((areas, water))
    for scale in sorted(by_scale):
        tree = STRtree(seen)
        for areas, _ in by_scale[scale]:
            for geometry, p in areas:
                key = (kind_of(p.get("RESTRN")),
                       tuple(dates_of(p.get("PERSTA"), p.get("PEREND")) or ()),
                       p.get("INFORM") or "")
                for g in polygons(shape(geometry)):
                    finer = [seen[i] for i in tree.query(g, "intersects")]
                    if finer:
                        g = g.difference(unary_union(finer))
                    same[key] += polygons(g)
        seen += [g for _, water in by_scale[scale] for w in water
                 for g in polygons(shape(w))]
    out = []
    for (kind, dates, note), parts in sorted(same.items()):
        # Two charts' edges may miss each other by a metre.
        whole = unary_union([p.buffer(1e-5) for p in parts])
        out += [record(kind, "us", p, list(dates), note)
                for p in polygons(whole)]
    return {"areas": out, "covered": covered(seen)}


def read_charts(folder):
    paths = sorted(glob.glob(os.path.join(folder, "**", "*.000"),
                             recursive=True))
    with concurrent.futures.ThreadPoolExecutor(os.cpu_count()) as pool:
        return list(pool.map(chart, paths))


# One file

def england():
    ring = [(-(c + d / 60), a + b / 60) for a, b, c, d in ALLONBY] + COAST
    return [record("ban", "gb", p) for p in
            polygons(shape({"type": "Polygon", "coordinates": [ring]}))]


def packed(points):
    points = [tuple(p[:2]) for p in points]
    if points[0] == points[-1]:
        points.pop()
    out, x, y = [], 0, 0
    for lon, lat in points:
        a, b = round(lon * 100000), round(lat * 100000)
        if out and (a, b) == (x, y):
            continue
        out += [a - x, b - y]
        x, y = a, b
    return out


def rings(polygon):
    return [r for r in (packed(p) for p in mapping(polygon)["coordinates"])
            if len(r) >= 6]


def as_polygon(coordinates):
    return shape({"type": "Polygon", "coordinates": coordinates})


def merge(lists, built):
    records = [r for found in lists for r in found["areas"]] + england()
    official = [r for r in records if r["from"] != "osm"]
    shapes = [as_polygon(r["polygon"]) for r in official]
    tree = STRtree(shapes)
    out = []
    for r in records:
        g = as_polygon(r["polygon"])
        if r["from"] == "osm":
            on_it = [shapes[i] for i in tree.query(g, "intersects")]
            if on_it and (unary_union(on_it).intersection(g).area
                          > 0.5 * g.area):
                continue
        for p in polygons(g.simplify(SIMPLER)):
            if found := rings(p):
                out.append([r["kind"], r["from"], "-".join(r.get("dates", [])),
                            r.get("note", ""), r.get("note_local", ""), found])
    out.sort(key=lambda a: json.dumps(a))
    # The same area twice in a list is one.
    out = [a for i, a in enumerate(out) if not i or a != out[i - 1]]
    water = [rings(as_polygon(c)) for found in lists for c in found["covered"]]
    return {"format": FORMAT, "built": built, "credit": CREDIT, "areas": out,
            "covered": [w for w in water if w]}


def read(path):
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip("\x1e\r\n ")
            if line:
                yield json.loads(line)


def summary(areas):
    """How many of each, where the volunteers' are, and the biggest."""
    count = collections.Counter((r["from"], r["kind"]) for r in areas)
    boxes, big = collections.Counter(), []
    for r in areas:
        g = as_polygon(r["polygon"])
        c = g.representative_point()
        big.append((round(g.area, 3), round(c.y, 2), round(c.x, 2), r["kind"],
                    r.get("note", "")[:50]))
        boxes[f"{int(c.y // 10 * 10)},{int(c.x // 10 * 10)}"] += 1
    return (f"KINDS {dict(count)}\nWITH DATES "
            f"{sum('dates' in r for r in areas)}\nWHERE (lat,lon) "
            f"{dict(boxes.most_common())}\nBIGGEST {sorted(big)[:-16:-1]}")


def save(path, found, least):
    print(summary(found["areas"]))
    if len(found["areas"]) < least:
        sys.exit(f"Only {len(found['areas'])} areas: not the whole list")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(found, f, separators=(",", ":"))


def shrunk(new, live):
    """What the new file has much less of than the one published, in words: a
    list that came back half empty must not take the place of a whole one."""
    def counts(found):
        c = collections.Counter(f"{a[1]} {a[0]}" for a in found["areas"])
        c["stretches of water"] = len(found["covered"])
        return c
    now, before = counts(new), counts(live)
    return [f"{what}: {now[what]}, was {n}" for what, n in sorted(before.items())
            if now[what] < KEEP * n - 3]


def main(args):
    if args[:1] == ["filter"] and len(args) == 3:
        filter_pbf(args[1], args[2])
    elif args[:1] == ["world"] and len(args) == 3:
        features = list(read(args[1]))
        words = collections.Counter(
            w.strip() for f in features
            for w in re.split("[;,]", f["properties"].get(TAG) or ""))
        print("WORDS", dict(words.most_common(40)))
        save(args[2], world(features), 100)
    elif args[:1] == ["france"] and len(args) == 2:
        save(args[1], france(shom(SHOM_AREAS), shom(SHOM_SEA),
                             shom(SHOM_BASE)), 400)
    elif args[:1] == ["us"] and len(args) == 3:
        charts = read_charts(args[1])
        print(len(charts), "charts")
        save(args[2], united_states(charts), 100)
    elif args[:1] == ["check"] and len(args) == 3:
        found = []
        for path in args[1:]:
            with gzip.open(path) as f:
                found.append(json.load(f))
        if lost := shrunk(*found):
            sys.exit("::error::Not published, too much is missing. "
                     + "; ".join(lost))
    elif args[:1] == ["merge"] and len(args) > 2:
        lists = []
        for path in args[2:]:
            with open(path, encoding="utf-8") as f:
                lists.append(json.load(f))
        result = merge(lists, datetime.date.today().isoformat())
        raw = json.dumps(result, separators=(",", ":"), ensure_ascii=False)
        with open(args[1], "wb") as f:
            f.write(gzip.compress(raw.encode(), 9, mtime=0))
        print(dict(collections.Counter((a[1], a[0]) for a in result["areas"])))
        print(len(result["areas"]), "areas,", len(result["covered"]),
              "stretches of water,", os.path.getsize(args[1]), "bytes")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
