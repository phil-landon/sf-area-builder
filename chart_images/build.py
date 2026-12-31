"""Chart images: ready-drawn nautical charts of US waters, for use with no
signal.

Plain English: NOAA, the US government's chart office, draws its charts on
demand as pictures (its Chart Display Service, renewed weekly). For each of
the area packs' squares on the US coast this asks for those pictures, checks
them, and puts them in one file that a phone downloads once.

Why not NOAA's own ready-made files: on 2026-12-26 its MBTiles and its tile
cache dated from 2024-05-28 and still showed a bridge that fell that March.

Safety: the service sometimes answers with part of a chart, or a blank one,
and says nothing is wrong (it does so while it is still loading the charts of
a place). A chart with a shoal missing is worse than none, so

  * every picture is fetched at least twice, in passes minutes apart, and
    kept only when two of them agree (agree());
  * a picture that never agrees with another fails the whole square, and a
    square with much less on it than the one published before is refused
    (thinner()). The published file stays as it was;
  * the file says when it was made, and the app shows that date.

How much detail: every zoom up to ALL_ZOOM for the whole square, NEAR_ZOOM
within NEAR_KM of a harbour, marina or anchorage, CLOSE_ZOOM within CLOSE_KM.
Where a zoom is missing the app enlarges the one before.

File format (.sfchartimg version 1, little-endian):
  magic  "SFCHIMG1"
  uint32 n, then n bytes of UTF-8 JSON {key, name, bounds, made, source,
         depths ("feet"), tileSize, tiles, minZoom, maxZoom}
  uint32 count, then count entries of 20 bytes, sorted by zoom, x, y:
         uint32 zoom, x, y (web map tile numbers), offset (from the start of
         the pictures), bytes
  then the pictures (WebP), tileSize pixels a side. A picture that repeats
  is stored once.

Usage:
  python3 chart_images/build.py OUT_DIR --areas n41w072 [--packs URL]
      [--live charts.json]
"""

import argparse
import concurrent.futures
import datetime
import gzip
import hashlib
import io
import json
import math
import os
import struct
import sys
import time
import urllib.parse
import urllib.request

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "area_pack"))

import places as places_section  # noqa: E402
from areas import AREAS  # noqa: E402

SERVICE = ("https://gis.charttools.noaa.gov/arcgis/rest/services/MCS/"
           "NOAAChartDisplay/MapServer/exts/MaritimeChartService/WMSServer")
SOURCE = "NOAA Office of Coast Survey, Chart Display Service"
# Everything a paper chart shows. Left out: data quality, low accuracy and
# the service's extra information layers.
LAYERS = "0,1,2,3,4,5,6,7"
MAGIC = b"SFCHIMG1"
SUFFIX = ".sfchartimg"

HALF = 20037508.342787      # half the web map's width, metres
TILE = 512                  # pixels a tile: twice a web map's 256, for phones
BLOCK = 8                   # tiles a side fetched in one picture: the service
                            # takes about as long for 4
GUTTER = 64                 # extra pixels round it, so symbols aren't cut
# The service picks what to draw from the scale, and the scale from this. At
# 120 harbour charts show from zoom 14, but there without their depth figures:
# those need 88 or less (tried from Puerto Rico to Alaska), so 84.
DPI = 120
NEAR_DPI = 84               # for NEAR_ZOOM
MIN_ZOOM = 8
ALL_ZOOM = 13
NEAR_ZOOM, NEAR_KM = 14, 5.0
CLOSE_ZOOM, CLOSE_KM = 15, 1.5
PLACE_KINDS = ("marina", "harbour", "anchorage")

WORKERS = 3                 # polite: the service is slow and shared
PASSES = 10                 # at most, for one picture
TIMEOUT = 180               # seconds: a busy service can take over 90
DIFFERS = 48                # a pixel differs when a colour is this far off
AGREE_PERCENT = 1.0         # its servers place a few labels differently
THINNER = 0.75              # refuse a square with less drawn than this share
COLOURS = 64


# ------------------------------------------------------------------ places

def tile_xy(lat, lon, zoom):
    """Web map tile numbers, with the part of a tile as a fraction."""
    n = 2 ** zoom
    return ((lon + 180) / 360 * n,
            (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)


def tile_centre(x, y, zoom):
    n = 2 ** zoom
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + .5) / n))))
    return lat, (x + .5) / n * 360 - 180


def tiles_of(bounds, zoom):
    """The tiles whose middle is in [bounds] (west, south, east, north), so
    neighbouring squares never hold the same one; at low zooms, where a
    square may hold no middle, the tile the square's own middle is in."""
    w, s, e, n = bounds
    x0, y0 = tile_xy(n, w, zoom)
    x1, y1 = tile_xy(s, e, zoom)
    out = []
    for y in range(int(y0), int(y1) + 1):
        for x in range(int(x0), int(x1) + 1):
            lat, lon = tile_centre(x, y, zoom)
            if w <= lon < e and s <= lat < n:
                out.append((x, y))
    if not out:
        x, y = tile_xy((s + n) / 2, (w + e) / 2, zoom)
        out.append((int(x), int(y)))
    return out


def near(tiles, zoom, spots, km):
    """The [tiles] with any part within [km] of a spot (lat, lon)."""
    out = set()
    wanted = set(tiles)
    for lat, lon in spots:
        x, y = tile_xy(lat, lon, zoom)
        r = km * 1000 / (2 * HALF * math.cos(math.radians(lat)) / 2 ** zoom)
        for ty in range(math.floor(y - r), math.floor(y + r) + 1):
            for tx in range(math.floor(x - r), math.floor(x + r) + 1):
                dx = max(tx - x, 0, x - tx - 1)
                dy = max(ty - y, 0, y - ty - 1)
                if (tx, ty) in wanted and math.hypot(dx, dy) <= r:
                    out.add((tx, ty))
    return sorted(out)


def plan(bounds, spots):
    """{zoom: tiles} to fetch for a square."""
    out = {z: tiles_of(bounds, z) for z in range(MIN_ZOOM, ALL_ZOOM + 1)}
    out[NEAR_ZOOM] = near(tiles_of(bounds, NEAR_ZOOM), NEAR_ZOOM, spots,
                          NEAR_KM)
    out[CLOSE_ZOOM] = near(tiles_of(bounds, CLOSE_ZOOM), CLOSE_ZOOM, spots,
                           CLOSE_KM)
    return out


def blocks(tiles):
    """{(block x, block y): tiles}, the tiles fetched in one picture."""
    out = {}
    for x, y in tiles:
        out.setdefault((x // BLOCK, y // BLOCK), []).append((x, y))
    return out


# --------------------------------------------------------------- fetching

def picture_url(zoom, bx, by):
    side = 2 * HALF / 2 ** zoom
    gutter = side * GUTTER / TILE
    size = BLOCK * TILE + 2 * GUTTER
    box = (bx * BLOCK * side - HALF - gutter,
           HALF - (by + 1) * BLOCK * side - gutter,
           (bx + 1) * BLOCK * side - HALF + gutter,
           HALF - by * BLOCK * side + gutter)
    return SERVICE + "?" + urllib.parse.urlencode({
        "SERVICE": "WMS", "VERSION": "1.3.0", "REQUEST": "GetMap",
        "LAYERS": LAYERS, "STYLES": "", "CRS": "EPSG:3857",
        "BBOX": ",".join(f"{v:.4f}" for v in box),
        "WIDTH": size, "HEIGHT": size, "FORMAT": "image/png",
        "TRANSPARENT": "TRUE",
        "DPI": NEAR_DPI if zoom == NEAR_ZOOM else DPI})


def fetch(url):
    """The picture as an array (red, green, blue, solid), or None when the
    service didn't send one."""
    req = urllib.request.Request(url, headers={"User-Agent":
                                               "area-pack-builder/1"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            data = r.read()
        im = Image.open(io.BytesIO(data)).convert("RGBA")
    except (OSError, ValueError) as ex:
        print(f"  not fetched: {ex}")
        return None
    size = BLOCK * TILE + 2 * GUTTER
    if im.size != (size, size):
        print(f"  a picture of {im.size}, not {size}")
        return None
    return np.asarray(im.crop((GUTTER, GUTTER, size - GUTTER, size - GUTTER)))


def agree(a, b):
    """Whether two pictures show the same chart."""
    d = np.abs(a.astype(np.int16) - b.astype(np.int16)).max(axis=2)
    return float((d > DIFFERS).mean()) * 100 <= AGREE_PERCENT


def drawn(a):
    """The share of a picture that isn't blank or one flat colour."""
    solid = a[..., 3] > 0
    if not solid.any():
        return 0.0
    v = a[..., :3].astype(np.int16)
    edge = np.zeros(a.shape[:2], bool)
    edge[:, 1:] |= np.abs(v[:, 1:] - v[:, :-1]).max(axis=2) > 8
    edge[1:] |= np.abs(v[1:] - v[:-1]).max(axis=2) > 8
    return float((edge & solid).mean())


def pack(a):
    b = io.BytesIO()
    Image.fromarray(a).save(b, "PNG", compress_level=1)
    return b.getvalue()


def unpack(b):
    return np.asarray(Image.open(io.BytesIO(b)))


def choose(seen):
    """Of the pictures [seen], the one to keep: of those another agrees
    with, the one with most drawn. None when no two agree, or when a
    picture that agrees with none has more drawn than they do: it may be
    the whole chart, and they a part of it."""
    kept, alone = [], []
    for i, a in enumerate(seen):
        twin = any(agree(a, b) for j, b in enumerate(seen) if j != i)
        (kept if twin else alone).append((drawn(a), i))
    if not kept:
        return None
    best = max(kept)
    if alone and max(alone)[0] > best[0] * 1.02:
        return None
    return seen[best[1]]


def fetch_all(jobs, get=fetch, wait=time.sleep):
    """{job: picture, packed} for each (zoom, block x, block y), fetched in passes.
    Raises Unsettled when one never settles."""
    seen, done = {j: [] for j in jobs}, {}
    for number in range(1, PASSES + 1):
        todo = [j for j in jobs if j not in done]
        if not todo:
            break
        if number > 2:
            wait(20 if number < 6 else 120)  # a busy spell passes
        with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
            for j, a in zip(todo, pool.map(lambda j: get(picture_url(*j)),
                                           todo)):
                if a is not None:
                    seen[j].append(pack(a))
        for j in todo:
            # A blank answer is what a cold server sends: ask again more.
            some = [unpack(b) for b in seen[j]]
            blank = bool(some) and all(drawn(a) == 0 for a in some)
            if len(some) < (3 if blank else 2):
                continue
            a = choose(some)
            if a is not None:
                done[j] = pack(a)
                seen[j] = []
        print(f"  pass {number}: {len(done)} of {len(jobs)} settled",
              flush=True)
    left = [j for j in jobs if j not in done]
    if left:
        raise Unsettled(f"{len(left)} pictures never agreed: {left[:5]}")
    return done


class Unsettled(Exception):
    pass


# ---------------------------------------------------------------- the file

def encode(a):
    """One tile as WebP, or None when it shows nothing."""
    solid = a[..., 3] > 0
    if not solid.any():
        return None
    im = Image.fromarray(a[..., :3]).quantize(
        COLOURS, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE)
    im = im.convert("RGB")
    if not solid.all():
        im.putalpha(Image.fromarray(np.where(solid, 255, 0).astype(np.uint8)))
    b = io.BytesIO()
    im.save(b, "WEBP", lossless=True, quality=60, method=4)
    return b.getvalue()


def write(header, tiles):
    """The file's bytes for {(zoom, x, y): picture}."""
    body, entries, at = [], [], {}
    size = 0
    for key in sorted(tiles):
        data = tiles[key]
        if data not in at:
            at[data] = size
            body.append(data)
            size += len(data)
        entries.append(struct.pack("<5I", *key, at[data], len(data)))
    head = json.dumps(header, ensure_ascii=False,
                      separators=(",", ":")).encode()
    return b"".join([MAGIC, struct.pack("<I", len(head)), head,
                     struct.pack("<I", len(entries)), *entries, *body])


def read(data):
    """(header, {(zoom, x, y): picture}), for checks and tests."""
    if data[:8] != MAGIC:
        raise ValueError("not a chart image file")
    n, = struct.unpack_from("<I", data, 8)
    header = json.loads(data[12:12 + n])
    at = 12 + n
    count, = struct.unpack_from("<I", data, at)
    at += 4
    start = at + 20 * count
    tiles = {}
    for i in range(count):
        z, x, y, o, b = struct.unpack_from("<5I", data, at + 20 * i)
        tiles[z, x, y] = data[start + o:start + o + b]
    return header, tiles


def thinner(now, before):
    """Whether a square has much less drawn than when last published."""
    return before is not None and now < before * THINNER


# --------------------------------------------------------------- a square

def spots_of(key, packs_url):
    """(lat, lon) of the harbours, marinas and anchorages in the square's
    published area pack."""
    def get(url):
        req = urllib.request.Request(
            url, headers={"User-Agent": "area-pack-builder/1"})
        with urllib.request.urlopen(req, timeout=120) as r:
            data = r.read()
        return gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data

    listing = json.loads(get(packs_url + "areas.json"))
    entry = next(a for a in listing["areas"] if a["key"] == key)
    data = get(packs_url + entry["url"])
    n, = struct.unpack_from("<I", data, 8)
    at = 12 + n
    for s in json.loads(data[12:at])["sections"]:
        if s["kind"] == "places":
            section = data[at:at + s["bytes"]]
            return [(p["lat"], p["lon"])
                    for p in places_section.read(section)["places"]
                    if p["kind"] in PLACE_KINDS]
        at += s["bytes"]
    return []


def build(key, spots, before=None, get=fetch, wait=time.sleep):
    """(list entry, file bytes) for a square; None where NOAA has no chart.
    [before] is its entry in the published list."""
    a = AREAS[key]
    wanted = plan(a["bounds"], spots)
    jobs, tiles_in = [], {}
    for z, tiles in wanted.items():
        for (bx, by), ts in blocks(tiles).items():
            jobs.append((z, bx, by))
            tiles_in[z, bx, by] = ts
    print(f"{key} {a['name']}: {len(jobs)} pictures, {len(spots)} places",
          flush=True)
    pictures = fetch_all(jobs, get, wait)
    out, ink = {}, 0.0
    for (z, bx, by), packed in pictures.items():
        whole = unpack(packed)
        for x, y in tiles_in[z, bx, by]:
            left, top = (x - bx * BLOCK) * TILE, (y - by * BLOCK) * TILE
            tile = whole[top:top + TILE, left:left + TILE]
            data = encode(tile)
            if data:
                out[z, x, y] = data
                if z == ALL_ZOOM:
                    ink += drawn(tile)
    if not out and not (before or {}).get("drawn"):
        return None
    if thinner(ink, (before or {}).get("drawn")):
        raise Unsettled(f"{key}: {ink:.2f} drawn, {before['drawn']} before")
    made = datetime.date.today().isoformat()
    data = write({"key": key, "name": a["name"], "bounds": a["bounds"],
                  "made": made, "source": SOURCE, "depths": "feet",
                  "tileSize": TILE, "tiles": len(out),
                  "minZoom": min(k[0] for k in out),
                  "maxZoom": max(k[0] for k in out)}, out)
    sha = hashlib.sha256(data).hexdigest()
    entry = {"key": key, "name": a["name"], "country": a["country"],
             "bounds": a["bounds"], "made": made, "version": sha[:16],
             "url": f"charts/{a['country']}/{key}-{sha[:16]}{SUFFIX}",
             "bytes": len(data), "sha256": sha, "drawn": round(ink, 3)}
    return entry, data


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--areas", required=True)
    ap.add_argument("--packs", default=os.environ.get("PACK_URL", ""))
    ap.add_argument("--live", help="the published charts.json")
    a = ap.parse_args()
    live = {}
    if a.live and os.path.exists(a.live):
        with open(a.live) as f:
            live = {e["key"]: e for e in json.load(f)["charts"]}
    failed = []
    os.makedirs(os.path.join(a.out, "entries"), exist_ok=True)
    for key in a.areas.split(","):
        started = time.time()
        try:
            made = build(key, spots_of(key, a.packs), live.get(key))
        except (Unsettled, OSError, StopIteration) as ex:
            print(f"::warning::{key} not built: {ex!r}")
            failed.append(key)
            continue
        if made is None:
            print(f"{key}: no charts here")
            entry = {"key": key, "empty": True,
                     "made": datetime.date.today().isoformat()}
        else:
            entry, data = made
            path = os.path.join(a.out, entry["url"])
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(data)
            print(f"{key}: {len(data) / 1e6:.1f} MB in "
                  f"{(time.time() - started) / 60:.0f} min")
        with open(os.path.join(a.out, "entries", key + ".json"), "w") as f:
            json.dump(entry, f)
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
