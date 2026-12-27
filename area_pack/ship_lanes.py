"""Official shipping lanes (traffic separation schemes) from OpenStreetMap.

Plain English: the lanes ships must follow in busy seas, the zones that keep
them apart and the areas round them are drawn on paper charts. OpenStreetMap
has them too, as OpenSeaMap's seamark tags. This script collects the whole
world's into one small file an app can carry, so they show with no signal.
The Shipping lanes workflow runs it.

Steps:
  1. `filter`: osmium keeps the ways and relations with one of KINDS from an
     OpenStreetMap file (the planet, or a region) and writes a GeoJSON
     feature a line;
  2. `region`: those become short records;
  3. `us`: the US schemes from NOAA's charts (public domain), as the same
     records, for the ones OpenStreetMap lacks (New York and Boston);
  4. `merge`: the files become one, each object once. Records from `us` are
     left out where OpenStreetMap already has a scheme.

The file (gzip, JSON):
  {"format": 1, "built": "2026-12-27", "credit": "...",
   "shapes": [[kind, closed, direction, [lon, lat, lon, lat, ...]], ...]}
kind is a key of KINDS ("lane", "zone"...). closed is 1 for an area, 0 for a
line. direction is the way ships go in whole degrees from north, or -1 where
it isn't tagged; a lane that is a line is drawn the way ships go, as
OpenSeaMap asks. The numbers are in ten-thousandths of a degree (about 10 m),
each after the first pair the step from the pair before.

Usage:
  python3 area_pack/ship_lanes.py filter IN.osm.pbf OUT.geojsonseq
  python3 area_pack/ship_lanes.py region IN.geojsonseq OUT.json
  python3 area_pack/ship_lanes.py us-url
  python3 area_pack/ship_lanes.py us IN.geojson OUT.json
  python3 area_pack/ship_lanes.py merge OUT.json.gz IN.json...
"""

import collections
import datetime
import gzip
import json
import os
import subprocess
import sys

FORMAT = 1
CREDIT = "© OpenStreetMap contributors; NOAA (US)"
# seamark:type to the kind in the file. Fairways and recommended tracks are
# left out: most are small boats' ways into a harbour, not ships' lanes.
KINDS = {
    "separation_lane": "lane",
    "separation_zone": "zone",
    "separation_line": "line",
    "separation_boundary": "boundary",
    "separation_crossing": "crossing",
    "separation_roundabout": "roundabout",
    "inshore_traffic_zone": "inshore",
    "precautionary_area": "caution",
    "two-way_route_part": "twoway",
    "deep_water_route_part": "deep",
    "deep_water_route_centreline": "deepline",
    "recommended_traffic_lane": "recommended",
    "recommended_route_centreline": "recommendedline",
}
# NOAA's MarineTransportation chart service, layer by THEMELAYER.
NOAA_URL = ("https://gis.charttools.noaa.gov/arcgis/rest/services/"
            "NavigationChartData/MarineTransportation/FeatureServer/0/query"
            "?where=1%3D1&outFields=THEMELAYER&outSR=4326&f=geojson")
NOAA_KINDS = {
    "Traffic Separation Schemes/Traffic Lanes": "lane",
    "Traffic Separation Schemes": "zone",
    "Precautionary Areas": "caution",
}
# A US shape whose middle is this near (degrees) one of OpenStreetMap's is
# the same scheme.
SAME = 0.08
# Kinds that are always a line, whatever osmium makes of a closed one.
LINES = {"line", "boundary", "deepline", "recommendedline"}
# Corners nearer than this to a straight line are dropped (degrees, 20 m).
SIMPLER = 0.0002


def filter_pbf(src, out):
    kept = out + ".osm.pbf"
    subprocess.run(["osmium", "tags-filter", "--overwrite", "--no-progress",
                    "-o", kept, src,
                    *(f"wr/seamark:type={t}" for t in KINDS)], check=True)
    subprocess.run(["osmium", "export", "--overwrite", "--no-progress",
                    "-f", "geojsonseq",
                    "--format-option", "print_record_separator=false",
                    "--add-unique-id=type_id", "-o", out, kept], check=True)
    os.remove(kept)


def object_id(feature_id):
    """osmium names an area made from way N a(2N) and from relation N
    a(2N+1): give back w or r, so an area and its outline are one object."""
    kind, n = feature_id[0], int(feature_id[1:])
    return feature_id if kind != "a" else ("r" if n % 2 else "w") + str(n // 2)


def direction_of(tags):
    for key, value in tags.items():
        if key.startswith("seamark:") and key.endswith(":orientation"):
            try:
                return round(float(value)) % 360
            except ValueError:
                pass
    return -1


def simpler(points, tolerance=SIMPLER):
    """Douglas-Peucker, without recursion."""
    if len(points) < 3:
        return points
    keep = {0, len(points) - 1}
    todo = [(0, len(points) - 1)]
    while todo:
        a, b = todo.pop()
        (ax, ay), (bx, by) = points[a], points[b]
        dx, dy = bx - ax, by - ay
        length2 = dx * dx + dy * dy
        far, at = tolerance * tolerance, None
        for i in range(a + 1, b):
            px, py = points[i][0] - ax, points[i][1] - ay
            t = (max(0.0, min(1.0, (px * dx + py * dy) / length2))
                 if length2 else 0.0)
            d = (px - t * dx) ** 2 + (py - t * dy) ** 2
            if d > far:
                far, at = d, i
        if at is not None:
            keep.add(at)
            todo += [(a, at), (at, b)]
    return [points[i] for i in sorted(keep)]


def packed(points):
    out, x, y = [], 0, 0
    for lon, lat in points:
        a, b = round(lon * 10000), round(lat * 10000)
        out += [a - x, b - y]
        x, y = a, b
    return out


def lines_of(geometry):
    """(closed, points) of each line or outline. Holes are kept as outlines
    of their own: a roundabout's middle is drawn as an edge too."""
    kind, c = geometry["type"], geometry["coordinates"]
    if kind == "LineString":
        yield 0, c
    elif kind == "MultiLineString":
        yield from ((0, line) for line in c)
    elif kind == "Polygon":
        yield from ((1, ring) for ring in c)
    elif kind == "MultiPolygon":
        yield from ((1, ring) for polygon in c for ring in polygon)


def records(features):
    """{object id: [record, ...]} of a region's features."""
    areas, lines = {}, {}
    for f in features:
        tags = f.get("properties") or {}
        kind = KINDS.get(tags.get("seamark:type"))
        if kind is None:
            continue
        found = [[kind, closed, direction_of(tags), packed(simpler(points))]
                 for closed, points in lines_of(f["geometry"])
                 if len(points) >= (4 if closed else 2)]
        if found:
            (areas if found[0][1] else lines)[object_id(str(f["id"]))] = found
    out = {}
    for key in sorted(set(areas) | set(lines)):
        # A closed way comes twice, as a line and as an area.
        as_line = key in lines and (
            key not in areas or lines[key][0][0] in LINES)
        out[key] = lines[key] if as_line else areas[key]
    return out


def us_records(features):
    out = {}
    for i, f in enumerate(features):
        kind = NOAA_KINDS.get((f.get("properties") or {}).get("THEMELAYER"))
        if kind and f.get("geometry"):
            found = [[kind, closed, -1, packed(simpler(points))]
                     for closed, points in lines_of(f["geometry"])
                     if len(points) >= 4]
            if found:
                out[f"us{i}"] = found
    return out


def unpacked(c):
    x = y = 0
    for i in range(0, len(c), 2):
        x, y = x + c[i], y + c[i + 1]
        yield x / 10000, y / 10000


def middle(c):
    """The middle of an outline by its area; a long thin one's too."""
    p = list(unpacked(c))
    area = cx = cy = 0.0
    x0, y0 = p[0]
    for (ax, ay), (bx, by) in zip(p, p[1:] + p[:1]):
        k = (ax - x0) * (by - y0) - (bx - x0) * (ay - y0)
        area += k
        cx += k * (ax + bx - 2 * x0)
        cy += k * (ay + by - 2 * y0)
    if not area:
        return x0, y0
    return x0 + cx / (3 * area), y0 + cy / (3 * area)


def near(point, c, closed, within):
    """Whether [point] is inside the shape or within that of its edge."""
    x, y = point
    p = list(unpacked(c))
    inside = False
    for (ax, ay), (bx, by) in zip(p, p[1:] + (p[:1] if closed else [])):
        dx, dy = bx - ax, by - ay
        d = dx * dx + dy * dy
        t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / d)) if d else 0
        if (ax + t * dx - x) ** 2 + (ay + t * dy - y) ** 2 < within * within:
            return True
        if closed and (ay > y) != (by > y) and x < ax + (y - ay) * dx / dy:
            inside = not inside
    return inside


def read(path):
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip("\x1e\r\n ")
            if line:
                yield json.loads(line)


def merge(regions, built):
    everything = {}
    for region in regions:
        for key, found in region.items():
            # Regions overlap at their edges; one may hold only part of it.
            if len(json.dumps(found)) > len(json.dumps(everything.get(key, ""))):
                everything[key] = found
    ours = [r for key, found in everything.items()
            if not key.startswith("us") for r in found]
    for key in [k for k in everything if k.startswith("us")]:
        at = middle(everything[key][0][3])
        if any(near(at, r[3], r[1], SAME) for r in ours):
            del everything[key]
    return {"format": FORMAT, "built": built, "credit": CREDIT,
            "shapes": [r for key in sorted(everything)
                       for r in everything[key]]}


def summary(shapes):
    """How many of each kind, and the lanes in each ten-degree box."""
    kinds, boxes, told = (collections.Counter() for _ in range(3))
    for kind, closed, direction, c in shapes:
        kinds[f"{kind} {'area' if closed else 'line'}"] += 1
        told[kind] += direction >= 0
        if kind == "lane":
            boxes[f"{c[1] // 100000 * 10},{c[0] // 100000 * 10}"] += 1
    return (f"KINDS {dict(sorted(kinds.items()))}\n"
            f"WITH DIRECTION {dict(told)}\nLANES (lat,lon) {dict(boxes)}")


def main(args):
    if args[:1] == ["filter"] and len(args) == 3:
        filter_pbf(args[1], args[2])
    elif args[:1] == ["region"] and len(args) == 3:
        found = records(read(args[1]))
        with open(args[2], "w", encoding="utf-8") as f:
            json.dump(found, f, separators=(",", ":"))
        print(summary([r for v in found.values() for r in v]))
    elif args == ["us-url"]:
        print(NOAA_URL)
    elif args[:1] == ["us"] and len(args) == 3:
        with open(args[1], encoding="utf-8") as f:
            data = json.load(f)
        # The service answers a broken question with a page of its own.
        found = us_records(data["features"])
        if len(found) < 100 or data.get("exceededTransferLimit"):
            sys.exit(f"Only {len(found)} US shapes: not the whole list")
        with open(args[2], "w", encoding="utf-8") as f:
            json.dump(found, f, separators=(",", ":"))
        print(len(found), "US shapes")
    elif args[:1] == ["merge"] and len(args) > 2:
        regions = []
        for path in args[2:]:
            with open(path, encoding="utf-8") as f:
                regions.append(json.load(f))
        result = merge(regions, datetime.date.today().isoformat())
        raw = json.dumps(result, separators=(",", ":"), ensure_ascii=False)
        with open(args[1], "wb") as f:
            f.write(gzip.compress(raw.encode(), 9, mtime=0))
        print(summary(result["shapes"]))
        print(len(result["shapes"]), "shapes,", os.path.getsize(args[1]),
              "bytes")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
