"""Bridges and cables over the water, and how much room is under them.

Usage:
  python3 area_pack/bridges.py filter IN.osm.pbf OUT.geojsonseq
  python3 area_pack/bridges.py marks IN.geojsonseq OUT.json.gz
"""

import gzip
import json
import os
import subprocess
import sys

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


def main(args):
    if args[:1] == ["filter"] and len(args) == 3:
        filter_pbf(args[1], args[2])
    elif args[:1] == ["marks"] and len(args) == 3:
        marks(args[1], args[2])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
