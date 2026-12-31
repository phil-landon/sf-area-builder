"""Build area packs: everything the app needs for one area, with no signal.

Plain English: an area pack is one file the phone downloads once (on WiFi,
or however the Download options allow) and keeps. It holds:

  * the chart pack: where the land is and how deep the water is, which the
    router uses (chart_pack/build_chart_pack.py);
  * the offline map you see under the route (build_basemap.py);
  * the places: marinas, harbours, anchorages, fuel, slipways, moorings
    and boating services, with their details (places.py), when the
    area's OpenStreetMap extract exists (osm_extract.py);
  * finer depths round the harbours, marinas and anchorages, where a survey
    source has them (harbour_depths.py);
  * the tide constants (heights and streams), so tides can be worked out
    on the phone for years ahead, when tide_pack/constants/KEY.sftide
    exists (made by tide_pack/build_tides.py), put right from tide gauges
    where we have them (tide_pack/gauge_fix.py) and by half an hour
    elsewhere (tide_pack/half_hour.py), with rivers' and harbours' own
    tides (tide_pack/harbour_tides.py) and finer streams for narrow
    channels and harbours added from this pack's chart and map
    (tide_pack/narrow_streams.py).

Which depth sources and tide model an area gets is worked out from where it
is (areas.py); areas with no tide data still get a pack, and the app says
"No tidal streams here" on routes there.

Output, in OUT_DIR:
  areas.json             the list: "areas", every square with its
                         version (a hash of the contents), size and the
                         pack it belongs to, so the app downloads a square
                         only when it has changed; and "packs", what
                         people download, each with its squares
  COUNTRY/KEY-VERSION.sfarea.gz
                         each pack, gzip-compressed, in a folder per
                         country (the country key in areas.py). The
                         version is in the name, so a published file never
                         changes: a phone half way through a download, or
                         a cached copy, always matches its fingerprint
  areas/KEY.json         that pack's entry for areas.json (so packs can be
                         built in separate jobs and listed together with
                         --index); not published

Area pack format (.sfarea version 1, little-endian, before compression):
  magic  "SFAREA01"
  uint32 n, then n bytes of UTF-8 JSON  {key, name, description, region,
         bounds, built, version, credits, licences, tides, tidesNote,
         sections: [{kind, format, bytes}]}
         tides is {source, name, resolutionMetres[, currentStations]}
         or null (currentStations: how many NOAA current stations); tidesNote says
         why an area has none.
  then each section's bytes, in the order listed. kind is "chart" (format
  SFCHART2), "map" (format SFMAP001), "places" (format SFPLACE1),
  "harbours" (format SFHARB01, only where there are finer depths) or
  "tides" (format SFTIDE01). The app skips kinds it doesn't know, so old
  apps can read newer packs. A pack built without an OpenStreetMap
  extract has no "places" section; one with no places mapped has an
  empty one.

Usage:
  python3 build_area_pack.py OUT_DIR [--areas solent,clyde] [--sources emodnet,gebco]
      [--chart-from PACK.sfchart] [--bundle DIR]
  python3 build_area_pack.py OUT_DIR --index [--live-objects FILE
      [--live-list FILE]]
--sources overrides the automatic depth sources. --chart-from reuses an
existing chart pack instead of downloading depths again (handy where
EMODnet can't be reached). --bundle also copies built-in packs (built_in
in areas.py) into DIR. --index writes areas.json from the areas/*.json
in OUT_DIR; --live-objects (the bucket's file list, from
`aws s3 ls --recursive`) and --live-list (the live areas.json) add any area
that wasn't built this time, so one failed area doesn't vanish from phones
(see publish.py).
Needs: pip install pyarrow shapely rasterio scipy numpy
"""

import argparse
import datetime
import gzip
import hashlib
import json
import os
import re
import shutil
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "chart_pack"))
sys.path.insert(0, os.path.join(HERE, "..", "tide_pack"))

import build_basemap  # noqa: E402
import build_chart_pack  # noqa: E402
import check_pack  # noqa: E402
import gauge_fix  # noqa: E402
import half_hour  # noqa: E402
import harbour_depths  # noqa: E402
import harbour_tides  # noqa: E402
import narrow_streams  # noqa: E402
import noaa_currents  # noqa: E402
import osm_extract  # noqa: E402
import places  # noqa: E402
from areas import (AREAS, PACKS, currents_source, depth_sources,  # noqa: E402
                   pack_place, place, tide_source)

# Where the packs are published, and what the ODbL asks of us: the parts
# made from OpenStreetMap (the land grid in the chart, and the map) are a
# "derived database", which we offer to anyone under the same licence.
# The packs themselves are that offer: public, free, in a documented
# format, at this address (see site/odbl.html). The address comes from the
# PACK_URL repository variable (the bucket's public address), so it is
# written into every pack; changing it changes every pack's version.
PACK_SITE = (os.environ.get("PACK_URL", "").strip()
             or "https://example.org/packs/").rstrip("/") + "/"
ODBL_NOTICE = (
    "The land, map and places layers of this pack are made from "
    "OpenStreetMap data "
    "and are available under the Open Database Licence (ODbL 1.0), free, "
    f"from {PACK_SITE} (formats described at {PACK_SITE}odbl.html).")
# Packs over 25 MiB are too much for a phone on a marina's WiFi (and were
# Cloudflare Pages' limit before the packs moved to R2): keep areas small.
MAX_FILE_BYTES = 25 * 1024 * 1024


def low_water_drop(tides):
    """How far the lowest tide falls below mean sea level, at most, over
    the area, from tide constants: their z0 is mean sea level above LAT.
    Rounded up to 0.1 m."""
    import numpy as np
    _, _, z0, _ = narrow_streams.read_tides(tides)
    if np.isnan(z0).all():
        return None
    return float(np.ceil(np.nanmax(z0) * 10) / 10)


def _read_chart(b):
    tmp = os.path.join(os.environ.get("TMPDIR", "/tmp"), "sf_chart.tmp")
    with open(tmp, "wb") as f:
        f.write(b)
    return check_pack.read(tmp)


# A build date as the sections write it in their JSON: when a part was made
# ("built"), or when NOAA's stations were read ("fetched"). Other dates (a
# harbour survey's, the months the tides were worked out from) are data.
BUILD_DATE = re.compile(rb'("(?:built|fetched)": ?")\d{4}-\d\d-\d\d"')


# What the manifest says of its own that is not in any section, and a change
# in which should reach phones. Not the area's name or description: the list
# carries those, so renaming an area needs no new download.
VERSIONED = ("credits", "licences", "tides", "tidesNote")


def content_version(sections, manifest):
    """The pack's version: a hash of what's inside [sections] (kind, format,
    bytes) and of the VERSIONED parts of the manifest, leaving out every
    build date. So a rebuild from the same data keeps its version, and
    phones don't download it again. The parts carry different dates: tide
    constants and a reused chart are older than the pack they go into."""
    h = hashlib.sha256()
    for _, _, b in sections:
        h.update(BUILD_DATE.sub(rb'\1"', b))
    h.update(json.dumps({k: manifest[k] for k in VERSIONED},
                        sort_keys=True).encode())
    return h.hexdigest()[:16]


def build(key, sources=None, chart_from=None):
    area = AREAS[key]
    sources = sources or depth_sources(key)
    tide_key = tide_source(key)
    tide_path = os.path.join(HERE, "..", "tide_pack", "constants",
                             f"{key}.sftide")
    tides = None
    if tide_key and os.path.exists(tide_path):
        # Put right before anything here uses the heights: from tide gauges
        # round the UK, Ireland and the North Sea, and by half an hour
        # everywhere else.
        tides = gauge_fix.apply(open(tide_path, "rb").read())
        tides = half_hour.apply(tides)
    low_water = low_water_drop(tides) if tides else None
    if chart_from:
        chart = open(chart_from, "rb").read()
        print("chart pack: reusing", chart_from)
    else:
        chart = build_chart_pack.build(area, sources, low_water)
    parsed = _read_chart(chart)
    meta_chart = parsed[0]
    # Buoys, lights and places from the month's OpenStreetMap extract
    # (osm_extract.py); without one, buoys come from Overpass and the pack
    # has no places.
    features = osm_extract.load(key)
    if features is None:
        print(f"::warning::{key}: no OpenStreetMap extract in "
              f"{osm_extract.CACHE_DIR}; buoys from Overpass, no places")
    basemap = build_basemap.build(area, parsed, features)
    map_meta = json.loads(basemap[12:12 + struct.unpack_from("<I", basemap, 8)[0]])
    credits = [meta_chart.get("coastlineCredit", "")]
    credits += [l.get("credit", "") for l, _, _ in parsed[3]]
    credits += map_meta["credits"]
    credits = [c for i, c in enumerate(credits) if c and c not in credits[:i]]
    sections = [("chart", "SFCHART2", chart), ("map", "SFMAP001", basemap)]
    if features is not None:
        place_bytes, found = places.build(area, features)
        sections.append(("places", "SFPLACE1", place_bytes))
        credits.append(places.CREDIT)
        # Finer depths round this pack's harbours, where there are any. The
        # tide constants are read before the finer streams are added.
        harbours = harbour_depths.build(area, found, sources, tides)
        if harbours:
            sections.append(("harbours", "SFHARB01", harbours))
            hmeta, _ = harbour_depths.read(harbours)
            credits += [c for c in [i["credit"] for i in hmeta["sources"]]
                        + hmeta["credits"] if c not in credits]
    tide_info = None
    tides_note = None
    if tides:
        # Finer streams for narrow channels and harbours, worked out from
        # this pack's own chart and map so they always agree.
        tides = narrow_streams.add_detail(tides, parsed, basemap)
        # NOAA's tidal current stations on top, in US areas (fetched once
        # by the Area packs job into tide_pack/currents/).
        stations = noaa_currents.load(key) if currents_source(key) else None
        if currents_source(key) and stations is None:
            print(f"::warning::currents: no NOAA stations file for {key} "
                  "yet; pack built with the model's streams only")
        if stations:
            tides = noaa_currents.add_stations(tides, parsed, stations)
        # A few harbours up a river have their own tide.
        tides = harbour_tides.apply(tides)
        sections.append(("tides", "SFTIDE01", tides))
        n, = struct.unpack_from("<I", tides, 8)
        tmeta = json.loads(tides[12:12 + n])
        credits.append(tmeta["credit"])
        tide_info = {
            "source": tmeta.get("tideSource", "nws"),
            "name": tmeta.get("source", ""),
            "resolutionMetres": tmeta.get("resolutionMetres", 1500),
        }
        if tmeta.get("stations"):
            credits.append(tmeta["stations"]["credit"])
            tide_info["currentStations"] = tmeta["stations"]["count"]
        print("tides:", len(tides) // 1024, "KB from", tide_info["source"])
    elif tide_key is None:
        tides_note = area.get("tides_note") or (
            "There is no free tidal stream data for this area yet, so "
            "routes here leave out tidal streams and tide heights.")
        print("tides: none for this area (" + tides_note + ")")
    else:
        tides_note = ("The tide data for this area hasn't been worked out "
                      "yet, so routes here leave out tidal streams and tide "
                      "heights for now.")
        print(f"::warning::tides: no constants for {key} yet "
              f"({tide_path}); pack built without tides")
    manifest = {
        "key": key,
        "name": area["name"],
        "description": area["description"],
        "region": area.get("region", ""),
        "bounds": list(area["bounds"]),
        "built": datetime.date.today().isoformat(),
        "version": "",       # worked out below, in its place in the file
        "credits": credits,
        "licences": [ODBL_NOTICE],
        "tides": tide_info,
        "tidesNote": tides_note,
        "sections": [{"kind": k, "format": f, "bytes": len(b)}
                     for k, f, b in sections],
    }
    if area.get("inland"):      # no sea: of no use to a route planner
        manifest["inland"] = True
    manifest["version"] = content_version(sections, manifest)
    m = json.dumps(manifest).encode()
    out = b"SFAREA01" + struct.pack("<I", len(m)) + m
    for _, _, b in sections:
        out += b
    return manifest, out


# The words the list takes from areas.py rather than the built pack.
WORDS = ("name", "description", "region")
LISTED = ("key", "name", "description", "region", "bounds", "built",
          "version", "tides", "tidesNote")


def write_pack(out_dir, key, sources, chart_from, bundle):
    manifest, pack = build(key, sources, chart_from)
    name = pack_name(key, manifest["version"])
    path = os.path.join(out_dir, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        # mtime=0 so the same pack always gives the same file.
        f.write(gzip.compress(pack, compresslevel=9, mtime=0))
    size = os.path.getsize(path)
    print(f"{key}: {len(pack) // 1024} KB, {size // 1024} KB to download,"
          f" version {manifest['version']}")
    if size > MAX_FILE_BYTES:
        raise SystemExit(f"{key}: {size // 1048576} MB is over the 25 MB "
                         "limit for one pack; make the area smaller")
    entry = {k: manifest[k] for k in LISTED}
    if manifest.get("inland"):
        entry["inland"] = True
    with open(path, "rb") as f:
        # The app checks the download against this before using it.
        sha256 = hashlib.sha256(f.read()).hexdigest()
    entry.update({"url": name, "downloadBytes": size, "bytes": len(pack),
                  "sha256": sha256})
    with open(os.path.join(out_dir, "areas", f"{key}.json"), "w") as f:
        json.dump(entry, f, indent=1)
    if bundle and AREAS[key].get("built_in"):
        os.makedirs(bundle, exist_ok=True)
        shutil.copy(path, os.path.join(bundle, f"{key}.sfarea.gz"))


def pack_name(key, version):
    """Where a pack is published: a folder per country, the version in
    the file name (so a published file never changes)."""
    return f"{AREAS[key]['country']}/{key}-{version}.sfarea.gz"


def write_index(out_dir, live_objects=None, live_list=None):
    """areas.json from areas/*.json, in the order of areas.py. With
    live_objects (the bucket's file list), areas not built this time are
    kept from the live list (publish.keep_live)."""
    folder = os.path.join(out_dir, "areas")
    entries = {}
    for f in os.listdir(folder):
        if f.endswith(".json"):
            e = json.load(open(os.path.join(folder, f)))
            entries[e["key"]] = e
    missing = [k for k in AREAS if k not in entries]
    if live_objects is not None and missing:
        import publish
        entries.update(publish.keep_live(missing, live_objects, live_list))
    # Where each area is grouped in the app, and its name, come from
    # areas.py, not the pack, so moving or renaming an area needs no pack
    # rebuild (a pack built before keeps its old name inside until its
    # next build).
    listing = [{**entries[k], **place(k), **{f: AREAS[k][f] for f in WORDS},
                "pack": AREAS[k]["pack"]}
               for k in AREAS if k in entries]
    if live_objects is not None:
        left = [k for k in AREAS if k not in entries]
        if left:
            print(f"{len(left)} squares not built yet are left off the list"
                  f" (first: {', '.join(left[:5])})")
    with open(os.path.join(out_dir, "areas.json"), "w") as f:
        json.dump({"format": 1, "areas": listing,
                   "packs": pack_listing(listing)}, f,
                  separators=(",", ":"), ensure_ascii=False)
    print(f"areas.json: {len(listing)} squares in "
          f"{len({e['pack'] for e in listing})} packs")


def pack_listing(listing):
    """The packs people download, each with the squares of it that are
    listed (a pack whose squares aren't built yet is left out), in the
    order of grid_packs.csv."""
    squares = {}
    for e in listing:
        squares.setdefault(e["pack"], []).append(e)
    out = []
    for key, info in PACKS.items():
        got = squares.get(key)
        if not got:
            continue
        out.append({
            "key": key, "name": info["name"],
            "description": info["description"], "region": info["region"],
            "bounds": list(info["bounds"]),
            "areas": [e["key"] for e in got],
            "downloadBytes": sum(e.get("downloadBytes", 0) for e in got),
            "complete": len(got) == len(info["squares"]),
            # "country", "countries" (small neighbours in one pack) or
            # "area" (part of a big country), and its countries.
            "kind": info["kind"], "countries": info["countries"],
            **pack_place(key)})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out_dir")
    ap.add_argument("--areas", default="all")
    ap.add_argument("--sources", default="",
                    help="depth sources (default: every one covering the "
                         "area)")
    ap.add_argument("--chart-from")
    ap.add_argument("--bundle")
    ap.add_argument("--index", action="store_true")
    ap.add_argument("--live-objects")
    ap.add_argument("--live-list")
    ap.add_argument("--no-index", action="store_true",
                    help="build the packs only (the list is made later)")
    a = ap.parse_args()
    os.makedirs(os.path.join(a.out_dir, "areas"), exist_ok=True)
    if a.index:
        write_index(a.out_dir, a.live_objects, a.live_list)
        return
    sources = [s.strip() for s in a.sources.split(",") if s.strip()]
    from areas import expand
    keys = expand([k.strip() for k in a.areas.split(",") if k.strip()])
    for key in keys:
        write_pack(a.out_dir, key, sources, a.chart_from, a.bundle)
    if not a.no_index:
        write_index(a.out_dir)


if __name__ == "__main__":
    main()
