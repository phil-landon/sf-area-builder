"""Firing ranges at sea: where armed forces shoot, fly missiles or drop bombs.

Plain English: many coasts have water that is closed, or best kept out of,
while firing goes on. Paper charts mark it. This script collects the world's
into one small file an app can carry, so it can say with no signal that a
route goes through one. It says where they are and what they are called, not
when they fire: those times are the range's own.

Where they are comes from:
  - OpenStreetMap, with OpenSeaMap's sea marks (the whole world, where mapped);
  - EMODnet Human Activities' military areas (16 countries in Europe);
  - NOAA's charts (US water, public domain).

Submarine and other exercise areas without firing are left out: they ask
nothing of a small boat. So are ranges wholly on land.

Steps:
  1. `filter` and `map`: OpenStreetMap's, from the whole planet. The Firing
     ranges workflow runs these, and `europe`;
  2. `europe`: EMODnet's;
  3. `us`: NOAA's;
  4. `merge`: one file. The same range from two sources becomes one.

Between the steps each is a record: `from`, `name`, `kind` (what the source
calls it) and `rings` ([[lon, lat], ...] each, outer edges only).

The file (gzip, JSON):
  {"format": 1, "built": "2026-12-29", "credit": "...",
   "ranges": [[name, [[lon, lat, lon, lat, ...], ...]], ...]}
The numbers are in ten-thousandths of a degree (about 10 m), each after the
first pair of a ring the step from the pair before.

Usage:
  python3 area_pack/firing_ranges.py filter IN.osm.pbf OUT.geojsonseq
  python3 area_pack/firing_ranges.py map IN.geojsonseq OUT.jsonl
  python3 area_pack/firing_ranges.py europe OUT.jsonl
  python3 area_pack/firing_ranges.py us OUT.jsonl
  python3 area_pack/firing_ranges.py merge OUT.json.gz LAND.geojson IN.jsonl...
"""

import collections
import datetime
import gzip
import json
import os
import re
import subprocess
import sys
import urllib.parse
import xml.etree.ElementTree as ET

if __package__:
    from .bridges import fetch
else:
    from bridges import fetch

FORMAT = 1
CREDIT = ("© OpenStreetMap contributors; EMODnet Human Activities (CETMAR); "
          "NOAA (US)")
SEAMARK = "seamark:military_practice_area:category"
FILTERS = ("wr/seamark:type=military_practice_area",
           "wr/military=danger_area,range")

# A range by what its source calls it.
FIRING = re.compile(r"fir(?:e|ing)\b|gun|shoot|missile|target|bomb|ordnance|"
                    r"small.arms|weapon|artiller|rocket|explosi", re.I)
# Exercises that shoot nothing, old dumping grounds and minefields, and old
# mines and wrecks to keep off, which the map also calls danger areas.
NOT_FIRING = re.compile(r"no firing|munitions? dump|dump(?:ing|ed)|disused|"
                        r"unstable|unexploded|mines?\b|minefield|"
                        r"exclusion zone|wreck", re.I)


def filter_pbf(src, out):
    kept = out + ".osm.pbf"
    subprocess.run(["osmium", "tags-filter", "--overwrite", "--no-progress",
                    "-o", kept, src, *FILTERS], check=True)
    subprocess.run(["osmium", "export", "--overwrite", "--no-progress",
                    "-f", "geojsonseq", "--geometry-types=polygon",
                    "--format-option", "print_record_separator=false",
                    "-o", out, kept], check=True)
    os.remove(kept)


def rings_of(geometry):
    """The outer edges of a shape; none for a point or a line."""
    kind, c = geometry["type"], geometry["coordinates"]
    polygons = {"Polygon": [c], "MultiPolygon": c}.get(kind, [])
    return [[[round(p[0], 5), round(p[1], 5)] for p in polygon[0]]
            for polygon in polygons if polygon and len(polygon[0]) > 3]


def record(source, name, kind, geometry):
    rings = rings_of(geometry) if geometry else []
    return {"from": source, "name": " ".join((name or "").split()),
            "kind": kind, "rings": rings} if rings else None


def from_map(tags, geometry):
    """One of OpenStreetMap's, or None for one that isn't a range in use."""
    if tags.get("disused") == "yes" or tags.get("abandoned") == "yes":
        return None
    name = tags.get("seamark:name") or tags.get("name")
    if tags.get("seamark:type") == "military_practice_area":
        kind = tags.get(SEAMARK, "")
        if not FIRING.search(kind.replace("_", " ") + " " + (name or "")):
            return None
    elif tags.get("military") in ("danger_area", "range"):
        kind = tags["military"]
        if NOT_FIRING.search(name or ""):
            return None
    else:
        return None
    return record("map", name, kind, geometry)


def read_map(src, out):
    def found():
        with open(src, encoding="utf-8") as f:
            for line in f:
                line = line.strip("\x1e\r\n ")
                if line:
                    d = json.loads(line)
                    yield from_map(d.get("properties") or {}, d["geometry"])
    write(out, found())


def write(path, records):
    kinds = collections.Counter()
    with open(path, "w", encoding="utf-8") as f:
        for r in records:
            if r:
                kinds[r["kind"]] += 1
                f.write(json.dumps(r, ensure_ascii=False,
                                   separators=(",", ":")) + "\n")
    print(sum(kinds.values()), "records", dict(kinds.most_common(30)))


# ---- Europe

EMODNET = "https://ows.emodnet-humanactivities.eu/wfs?"


def europe(out):
    ask = {"SERVICE": "WFS", "VERSION": "2.0.0"}
    caps = ET.fromstring(fetch(EMODNET + urllib.parse.urlencode(
        {**ask, "REQUEST": "GetCapabilities"})))
    layers = [e.text for e in caps.iter()
              if e.tag.endswith("}Name") and e.text
              and "milit" in e.text.lower()]
    print("LAYERS", layers)
    if not layers:
        sys.exit("No layer of military areas")

    def found():
        for layer in layers:
            d = json.loads(fetch(EMODNET + urllib.parse.urlencode(
                {**ask, "REQUEST": "GetFeature", "TYPENAMES": layer,
                 "SRSNAME": "EPSG:4326", "OUTPUTFORMAT": "application/json"})))
            print(layer, len(d["features"]), "features; the first:",
                  (d["features"] or [{}])[0].get("properties"))
            for key in ("status", "type_1", "type_2", "country"):
                print(key, collections.Counter(
                    str((f["properties"] or {}).get(key))
                    for f in d["features"]).most_common(60))
            for f in d["features"]:
                yield from_europe(f["properties"] or {}, f["geometry"])
    write(out, found())


def from_europe(p, geometry):
    kind = " ".join(str(v) for k, v in sorted(p.items())
                    if k.startswith("type") and v)
    said = f"{kind} {p.get('name') or ''} {p.get('notes') or ''}"
    if (str(p.get("status") or "").lower() in ("deactivated", "planned")
            or not FIRING.search(said) or NOT_FIRING.search(said)):
        return None
    return record("europe", p.get("name"), kind, geometry)


# ---- the US

NOAA = ("https://gis.charttools.noaa.gov/arcgis/rest/services/encdirect/"
        "enc_%s/MapServer/%d/query?")
# Its practice areas at each scale, the most detailed first.
NOAA_LAYERS = [("harbour", 162), ("approach", 167), ("coastal", 124),
               ("general", 86), ("overview", 71)]


def us(out):
    def found():
        for chart, layer in NOAA_LAYERS:
            first = 0
            while True:
                d = json.loads(fetch(NOAA % (chart, layer) +
                                     urllib.parse.urlencode({
                    "where": "1=1", "outFields": "*", "outSR": 4326,
                    "f": "geojson", "geometryPrecision": 5,
                    "resultOffset": first, "resultRecordCount": 1000})))
                for f in d["features"]:
                    yield from_us(f["properties"], f["geometry"])
                if len(d["features"]) < 1000:
                    break
                first += 1000
    write(out, found())


def from_us(p, geometry):
    kind = (p.get("CATMPA") or "").strip()
    name = (p.get("OBJNAM") or "").strip()
    if not FIRING.search(f"{kind} {name} {p.get('INFORM') or ''}"):
        return None
    return record("us", name, kind, geometry)


# ---- one file

# Corners nearer than this to a straight line are dropped (degrees, 50 m).
SIMPLER = 0.0005
# How far (degrees) from land drawn at 1:10 million counts as ashore still.
ASHORE = 0.01
# This much of the smaller one inside the other, and they are the same range.
SAME = 0.8


def merge(out, land_file, paths):
    import shapely
    with open(land_file, encoding="utf-8") as f:
        land = [shapely.make_valid(shapely.geometry.shape(x["geometry"]))
                for x in json.load(f)["features"]]
    land = [g for x in land for g in getattr(x, "geoms", [x])]
    tree = shapely.STRtree(land)
    for x in land:
        shapely.prepare(x)
    ranges = []
    for path in paths:
        with open(path, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                shape = shapely.union_all([shapely.make_valid(
                    shapely.Polygon(x)) for x in r["rings"]])
                over = tree.query(shape)
                if any(land[i].contains(shape) for i in over):
                    continue
                near = [shapely.make_valid(
                            shapely.clip_by_rect(land[i], *shape.bounds))
                        for i in over]
                sea = shape.difference(shapely.union_all(near).buffer(ASHORE))
                if sea.area > 0:
                    ranges.append([r["name"], shape])
    done = one_of_each(ranges)
    found = []
    for name, shape in done:
        rings = [packed(g.exterior.coords) for g in
                 getattr(shape.simplify(SIMPLER), "geoms",
                         [shape.simplify(SIMPLER)])
                 if g.geom_type == "Polygon"]
        rings = [r for r in rings if len(r) >= 6]
        if rings:
            found.append([name, rings])
    found.sort(key=lambda r: (r[1][0][1], r[1][0][0], r[0]))
    raw = json.dumps({"format": FORMAT,
                      "built": datetime.date.today().isoformat(),
                      "credit": CREDIT, "ranges": found},
                     ensure_ascii=False, separators=(",", ":"))
    with open(out, "wb") as f:
        f.write(gzip.compress(raw.encode(), 9, mtime=0))
    print(len(found), "ranges,", sum(bool(r[0]) for r in found), "named,",
          os.path.getsize(out), "bytes")


def one_of_each(ranges):
    """[name, shape] of each, the largest first, with one drawn again by
    another source or at another scale left out. A name is kept: two that
    have different names are two ranges."""
    import shapely
    kept = []
    ranges = sorted(ranges, key=lambda r: -r[1].area)
    tree = shapely.STRtree([r[1] for r in ranges])
    place = {}
    for i, (name, shape) in enumerate(ranges):
        for j in sorted(tree.query(shape)):
            if j >= i or j not in place:
                continue
            k = place[j]
            if name and k[0] and name.casefold() != k[0].casefold():
                continue
            both = shape.intersection(k[1]).area
            # Nearly the same outline, or the very same name inside it.
            if both > SAME * k[1].area or name and name == k[0] \
                    and both > SAME * shape.area:
                k[0] = k[0] or name
                break
        else:
            place[i] = [name, shape]
            kept.append(place[i])
    return kept


def packed(points):
    out, x, y = [], 0, 0
    points = list(points)
    for lon, lat, *_ in points[:-1] if points[0] == points[-1] else points:
        a, b = round(lon * 10000), round(lat * 10000)
        if out and a == x and b == y:
            continue
        out += [a - x, b - y]
        x, y = a, b
    return out


def main(args):
    if args[:1] == ["filter"] and len(args) == 3:
        filter_pbf(args[1], args[2])
    elif args[:1] == ["map"] and len(args) == 3:
        read_map(args[1], args[2])
    elif args[:1] == ["europe"] and len(args) == 2:
        europe(args[1])
    elif args[:1] == ["us"] and len(args) == 2:
        us(args[1])
    elif args[:1] == ["merge"] and len(args) > 3:
        merge(args[1], args[2], args[3:])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
