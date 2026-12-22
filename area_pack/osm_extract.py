"""Boating features from an OpenStreetMap extract, split by square.

Plain English: instead of asking a public OpenStreetMap server (Overpass)
once a square, which is busy and often says no, the Area packs workflow
downloads OpenStreetMap a continent at a time, once a month, from
Geofabrik (download.geofabrik.de, which offers free daily copies of
OpenStreetMap). This script keeps only the features the packs need, the
buoys, beacons and lights (OpenSeaMap's seamark tags) and the places
(places.py: marinas, anchorages, fuel, slipways and so on), and splits
them into a small file per square. The files are kept in the bucket's
build/osm/ folder, so each square's build reads its own file in a second.

Steps (the "osm" job in .github/workflows/area-packs.yml runs them for
each region in REGIONS):

  1. download REGION-latest.osm.pbf from Geofabrik (europe is about 30 GB,
     so it goes on the runner's biggest disk and is deleted after step 2);
  2. `filter`: osmium tags-filter keeps the objects with the tags in
     FILTERS (and the nodes their outlines need); osmium export turns them
     into one GeoJSON feature a line;
  3. `split`: each feature becomes a point (its own position, or a point
     inside its outline) with the tags the packs use (keep_tag); the ones
     neither places.py nor the seamark reader wants are dropped; each is
     written to the square (areas.py) it falls in, as
     OUT_DIR/KEY.json.gz, plus OUT_DIR/_built.json saying when;
  4. the job puts OUT_DIR in the bucket as build/osm/vFORMAT/REGION/.

Square files (gzip, one JSON object a line):
  {"id": "n123", "lon": -1.29512, "lat": 50.76123, "tags": {...}}
id is the OpenStreetMap object (n node, w way, r relation).

A square near a region's edge can have features in two regions' files;
load() reads them all and keeps one copy of each object.

FORMAT is part of the bucket folder: change it whenever FILTERS,
keep_tag() or what split() keeps changes, so builds never read an extract
made the old way (the next run makes new ones).

Usage:
  python3 area_pack/osm_extract.py filter IN.osm.pbf OUT.geojsonseq
  python3 area_pack/osm_extract.py split IN.geojsonseq OUT_DIR --region R
  python3 area_pack/osm_extract.py fresh _built.json --days 25
  python3 area_pack/osm_extract.py format
Needs osmium-tool (apt install osmium-tool) for filter, shapely for split.
"""

import argparse
import datetime
import glob
import gzip
import json
import math
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import places  # noqa: E402

FORMAT = 1
# Geofabrik's top-level regions; together they cover every coast.
REGIONS = ("africa", "antarctica", "asia", "australia-oceania",
           "central-america", "europe", "north-america", "russia",
           "south-america")
# The grid's continents (grid_packs.csv) whose squares each one reaches.
CONTINENTS_OF = {
    "africa": {"africa"}, "antarctica": {"antarctica"},
    "asia": {"asia"}, "australia-oceania": {"oceania"},
    "central-america": {"north_america"}, "europe": {"europe"},
    "north-america": {"north_america"}, "russia": {"europe", "asia"},
    "south-america": {"south_america"},
}
GEOFABRIK = "https://download.geofabrik.de/{region}-latest.osm.pbf"
# Where builds look for the square files: CACHE_DIR/REGION/KEY.json.gz
CACHE_DIR = os.path.join(HERE, "osm")
# What osmium keeps (any object, "nwr"). Wider than what is used: split()
# drops what places.classify() and the seamark reader don't want.
FILTERS = (
    "nwr/seamark:type",
    "nwr/leisure=marina,slipway",
    "nwr/harbour",
    "nwr/waterway=fuel,water_point,sanitary_dump_station,boatyard",
    "nwr/amenity=fuel,sanitary_dump_station",
    "nwr/mooring",
    "nwr/shop=ship_chandler",
)
# Tags kept for the places (places.KEEP) and for deciding kinds.
KIND_KEYS = {"leisure", "harbour", "waterway", "amenity", "shop",
             "boat", "mooring", "seamark:type", "seamark:name", "name"}


def keep_tag(key):
    """Whether a feature keeps this tag in the square files."""
    return (key in KIND_KEYS or key in places.KEEP
            or key.startswith(places.KEEP_PREFIXES)
            or (key.startswith("seamark:") and key.endswith(":category"))
            or key == "seamark:light:character")


def is_seamark(tags):
    """Whether the map's seamark layer wants it (build_basemap's rule)."""
    t = tags.get("seamark:type", "")
    return (t.endswith(("_lateral", "_cardinal", "isolated_danger",
                        "safe_water", "special_purpose"))
            or t in ("light_major", "light_minor", "landmark")
            or t.startswith(("buoy_", "beacon_")))


def wanted(tags):
    return places.classify(tags) is not None or is_seamark(tags)


# ---------------------------------------------------------------- filter

def filter_pbf(src, out):
    """osmium tags-filter then export: one GeoJSON feature a line."""
    filtered = out + ".filtered.osm.pbf"
    subprocess.run(["osmium", "tags-filter", "--overwrite", "-o", filtered,
                    src, *FILTERS], check=True)
    print("filtered:", os.path.getsize(filtered) // 1024, "KB")
    subprocess.run(["osmium", "export", "--overwrite", "-f", "geojsonseq",
                    "--format-option", "print_record_separator=false",
                    "--add-unique-id=type_id", "-o", out, filtered],
                   check=True)
    os.remove(filtered)
    print("exported:", os.path.getsize(out) // 1024, "KB")


# ---------------------------------------------------------------- split

class SquareIndex:
    """Which squares (areas.py) a point falls in, quickly: squares are
    looked up by the whole degree of latitude they cover."""

    def __init__(self, areas):
        self.rows = {}
        for key, a in areas.items():
            w, s, e, n = a["bounds"]
            for row in range(math.floor(s), math.ceil(n)):
                self.rows.setdefault(row, []).append((w, s, e, n, key))

    def find(self, lon, lat):
        hits = []
        for row in {math.floor(lat), math.ceil(lat) - 1}:
            for w, s, e, n, key in self.rows.get(row, ()):
                if w <= lon <= e and s <= lat <= n and key not in hits:
                    hits.append(key)
        return hits


def point_of(geometry):
    """A point for a feature: a node's position, or a point on a line or
    inside an outline (never outside it, as a centroid can be)."""
    if geometry["type"] == "Point":
        lon, lat = geometry["coordinates"][:2]
        return lon, lat
    from shapely.geometry import shape
    p = shape(geometry).representative_point()
    return p.x, p.y


def object_id(export_id):
    """The OpenStreetMap object of an osmium export id: areas are "a" and
    twice the way's id, or twice the relation's id plus one."""
    if export_id[:1] == "a" and export_id[1:].isdigit():
        n = int(export_id[1:])
        return f"w{n // 2}" if n % 2 == 0 else f"r{n // 2}"
    return export_id


def records(lines):
    """(id, is_area, lon, lat, tags) for each wanted feature in GeoJSON
    lines."""
    for line in lines:
        line = line.strip().lstrip("\x1e")
        if not line:
            continue
        f = json.loads(line)
        tags = f.get("properties") or {}
        if not wanted(tags):
            continue
        try:
            lon, lat = point_of(f["geometry"])
        except Exception:  # noqa: BLE001 - a broken outline is skipped
            continue
        export_id = str(f.get("id", ""))
        yield (object_id(export_id), export_id.startswith("a"), lon, lat,
               {k: v for k, v in tags.items() if keep_tag(k)})


def split(src, out_dir, region, areas=None):
    """Writes OUT_DIR/KEY.json.gz for each square with features, and
    OUT_DIR/_built.json. Returns {key: count}."""
    if areas is None:
        from areas import AREAS as areas
    index = SquareIndex(areas)
    found = {}
    with open(src, encoding="utf-8") as f:
        for oid, is_area, lon, lat, tags in records(f):
            # A closed way comes out both as a line and as an area: keep
            # the area, whose point is inside the outline.
            if oid in found and not is_area:
                continue
            # Kept as text: a continent has a million or more of them.
            found[oid] = (json.dumps(
                {"id": oid, "lon": round(lon, 6), "lat": round(lat, 6),
                 "tags": tags}, ensure_ascii=False, separators=(",", ":"),
                sort_keys=True), index.find(lon, lat))
    by_square = {}
    for row, keys in found.values():
        for key in keys:
            by_square.setdefault(key, []).append(row)
    os.makedirs(out_dir, exist_ok=True)
    for key, rows in by_square.items():
        with open(os.path.join(out_dir, f"{key}.json.gz"), "wb") as f:
            f.write(gzip.compress("\n".join(rows).encode() + b"\n",
                                  compresslevel=9, mtime=0))
    counts = {k: len(v) for k, v in sorted(by_square.items())}
    with open(os.path.join(out_dir, "_built.json"), "w") as f:
        json.dump({"format": FORMAT, "region": region,
                   "built": datetime.date.today().isoformat(),
                   "features": sum(counts.values()),
                   "squares": len(counts),
                   "inland": inland_squares(region)}, f)
    print(f"{region}: {sum(counts.values())} features in {len(counts)} "
          "squares")
    return counts


def inland_squares(region):
    """The grid's inland squares (add_inland.py) this region reaches. They
    are added a country at a time, so an extract may be older than they are."""
    from areas import AREAS, place
    return sorted(k for k, a in AREAS.items() if a.get("inland")
                  and place(k)["continent"] in CONTINENTS_OF[region])


def fresh(stamp, days, today=None, inland=()):
    """Whether a region's _built.json is of this FORMAT, under [days] old
    and made when the squares [inland] were already in the grid."""
    try:
        with open(stamp) as f:
            info = json.load(f)
        built = datetime.date.fromisoformat(info["built"])
    except (OSError, ValueError, KeyError, TypeError):
        return False
    today = today or datetime.date.today()
    return (info.get("format") == FORMAT and (today - built).days < days
            and set(inland) <= set(info.get("inland") or ()))


# ---------------------------------------------------------------- reading

def available(cache_dir=CACHE_DIR):
    """The regions whose extract is in the cache (their _built.json)."""
    out = {}
    for stamp in glob.glob(os.path.join(cache_dir, "*", "_built.json")):
        try:
            with open(stamp) as f:
                info = json.load(f)
        except (OSError, ValueError):
            continue
        if info.get("format") == FORMAT:
            out[os.path.basename(os.path.dirname(stamp))] = info
    return out


def load(key, cache_dir=CACHE_DIR):
    """The features of square [key] from every region's extract, one copy
    of each object; [] if the extracts have none there; None if there is
    no extract at all (then the build falls back to Overpass for buoys
    and has no places)."""
    regions = available(cache_dir)
    if not regions:
        return None
    out, seen = [], set()
    for region in sorted(regions):
        path = os.path.join(cache_dir, region, f"{key}.json.gz")
        if not os.path.exists(path):
            continue
        with open(path, "rb") as fh:
            data = gzip.decompress(fh.read())
        for line in data.splitlines():
            if not line.strip():
                continue
            f = json.loads(line)
            if f["id"] in seen:
                continue
            seen.add(f["id"])
            out.append(f)
    built = sorted(i["built"] for i in regions.values())
    print(f"osm extract: {len(out)} features for {key} from "
          f"{', '.join(sorted(regions))} (built {built[0]} to {built[-1]})")
    return out


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("filter")
    p.add_argument("src")
    p.add_argument("out")
    p = sub.add_parser("split")
    p.add_argument("src")
    p.add_argument("out_dir")
    p.add_argument("--region", required=True, choices=REGIONS)
    p = sub.add_parser("fresh")
    p.add_argument("stamp")
    p.add_argument("--days", type=int, default=25)
    p.add_argument("--region", choices=REGIONS, help="also stale when it "
                   "was made before one of the region's inland squares")
    sub.add_parser("format")
    a = ap.parse_args()
    if a.cmd == "filter":
        filter_pbf(a.src, a.out)
    elif a.cmd == "split":
        split(a.src, a.out_dir, a.region)
    elif a.cmd == "fresh":
        inland = inland_squares(a.region) if a.region else ()
        sys.exit(0 if fresh(a.stamp, a.days, inland=inland) else 1)
    elif a.cmd == "format":
        print(FORMAT)


if __name__ == "__main__":
    main()
