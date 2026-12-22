"""Build the offline map for an area pack: what you see under the route.

Plain English: instead of fetching map pictures from the internet while you
sail, the app draws the map itself from shapes stored on the phone. This
script makes those shapes for one area:

  * land, built-up areas and marinas, from OpenStreetMap via Overture Maps;
  * rivers, harbours and lakes inside the coastline (OpenStreetMap often
    maps a harbour or river as water inside the land);
  * the coastline, piers, breakwaters and quays;
  * drying areas (sand, mud, salt marsh, shingle) from OpenStreetMap;
  * depth shading for water under 2, 5 and 10 m at low tide, worked out
    from the depth layers in the area's chart pack (the same data the
    router uses, so the map and the routes agree);
  * town and village names, and names of bays and channels;
  * buoys, beacons and lights from OpenSeaMap (the seamarks in
    OpenStreetMap), from the area's OpenStreetMap extract
    (osm_extract.py), or from a public OpenStreetMap server (Overpass)
    when there is no extract yet.

Every shape is stored twice: a simplified copy for when you are zoomed out
(fast to draw) and a detailed copy cut into small squares for when you are
zoomed in (so the app only draws the squares on screen).

Output format (.sfmap version 1, little-endian):
  magic  "SFMAP001"
  uint32 n, then n bytes of UTF-8 JSON  {bounds, built, credits, layers}
         layers is a list of {name, kind, minZoom, maxZoom, count}; kind is
         "area" (filled shape), "line" or "point"
  then for each layer, [count] features, each:
    uint8  subtype (what kind of seamark, place etc.; 0 if not used)
    varint label length, then that many bytes of UTF-8 (often empty)
    varint number of parts (rings of an area, pieces of a line, 1 for a
           point; the first ring of an area is its outline, any others
           are holes, and a part count of 0 never happens)
    for each part: varint point count, then for each point the change in
           longitude and latitude from the previous point (from the
           area's south-west corner for the first point of the feature),
           in units of 0.00001 degree (about 1 m), zig-zag varints.
"""

import datetime
import json
import math
import struct
import sys
import time
import urllib.parse
import urllib.request

import numpy as np
import shapely
import pyarrow.compute as pc
import pyarrow.dataset as ds
import pyarrow.fs as fs
from rasterio.features import shapes
from rasterio.transform import from_bounds
from scipy.ndimage import zoom as resample
from shapely import wkb
from shapely.geometry import (LineString, MultiLineString, MultiPolygon,
                              Point, Polygon, box, shape)
from shapely.ops import unary_union

OVERTURE = "overturemaps-us-west-2/release/2026-11-18.0/"
UNIT = 1e-5  # degrees per stored unit

# Zoom 11 is where the detailed copies take over (about 1:250,000).
DETAIL_ZOOM = 11
OVERVIEW_TOLERANCE = 0.0004  # ~40 m, for zoomed-out views
DETAIL_TOLERANCE = 0.00003  # ~3 m
TILE = 0.1  # degrees: the detailed copies are cut into squares this big

LAND_SUBTYPES = {"land"}  # the coastline-derived land and islands
# Not land, though listed as land: an archipelago outline takes in all the
# sea between its islands (the same list as the chart builder's).
NOT_LAND_CLASSES = {"archipelago"}
DRYING = {("sand", "beach"), ("sand", "sand"), ("wetland", "wetland"),
          ("rock", "shingle"), ("rock", "bare_rock"), ("reef", "reef")}
BUILT_UP = {"residential", "developed"}
INLAND_WATER = {"water", "river", "lake", "reservoir", "canal"}
PIER_CLASSES = {"pier", "breakwater", "quay", "groyne"}

# Seamark kinds (the subtype of a seamark point). The app draws each in its
# usual colours: red can and green cone for lateral marks, black and yellow
# for cardinals, and so on.
SEAMARK = {
    "port": 1, "starboard": 2,
    "north": 3, "east": 4, "south": 5, "west": 6,
    "isolated_danger": 7, "safe_water": 8, "special_purpose": 9,
    "light": 10, "other": 11,
}
PLACE_KINDS = {"city": 1, "town": 1, "village": 2, "hamlet": 3}

CREDITS = [
    "Map: (c) OpenStreetMap contributors, available under the Open "
    "Database Licence (ODbL), via Overture Maps.",
]
SEAMARK_CREDIT = ("Buoys, beacons and lights: OpenSeaMap, (c) OpenStreetMap "
                  "contributors (ODbL).")


# ---------------------------------------------------------------- reading

def _overture(path, bounds, columns):
    west, south, east, north = bounds
    s3 = fs.S3FileSystem(anonymous=True, region="us-west-2")
    d = ds.dataset(OVERTURE + path, filesystem=s3, format="parquet")
    f = ((pc.field("bbox", "xmin") < east) & (pc.field("bbox", "xmax") > west)
         & (pc.field("bbox", "ymin") < north) & (pc.field("bbox", "ymax") > south))
    return d.to_table(columns=columns, filter=f).to_pydict()


def _areas(geoms):
    for g in geoms:
        if g.geom_type == "Polygon":
            yield g
        elif g.geom_type in ("MultiPolygon", "GeometryCollection"):
            yield from _areas(g.geoms)


def _lines(geoms):
    for g in geoms:
        if g.geom_type == "LineString":
            yield g
        elif g.geom_type == "Polygon":
            yield g.exterior
        elif g.geom_type in ("MultiLineString", "MultiPolygon",
                             "GeometryCollection"):
            yield from _lines(g.geoms)


def _name(names):
    return (names or {}).get("primary") or ""


def read_overture(bounds):
    frame = box(*bounds)
    land, drying = [], []
    t = _overture("theme=base/type=land/", bounds,
                  ["subtype", "class", "geometry"])
    for sub, cls, g in zip(t["subtype"], t["class"], t["geometry"]):
        if cls in NOT_LAND_CLASSES:
            continue
        if sub in LAND_SUBTYPES or (sub, cls) in DRYING:
            geom = wkb.loads(g)
            if geom.geom_type in ("Polygon", "MultiPolygon"):
                (land if sub in LAND_SUBTYPES else drying).append(geom)
    built, marinas = [], []
    t = _overture("theme=base/type=land_use/", bounds,
                  ["subtype", "class", "geometry", "names"])
    for sub, cls, g, names in zip(t["subtype"], t["class"], t["geometry"],
                                  t["names"]):
        if sub in BUILT_UP or cls == "marina":
            geom = wkb.loads(g)
            if geom.geom_type not in ("Polygon", "MultiPolygon"):
                continue
            if cls == "marina":
                marinas.append((geom, _name(names)))
            else:
                built.append(geom)
    piers = []
    t = _overture("theme=base/type=infrastructure/", bounds,
                  ["class", "geometry"])
    for cls, g in zip(t["class"], t["geometry"]):
        if cls in PIER_CLASSES:
            piers.append(wkb.loads(g))
    places = []
    t = _overture("theme=divisions/type=division/", bounds,
                  ["subtype", "class", "names", "geometry"])
    for sub, cls, names, g in zip(t["subtype"], t["class"], t["names"],
                                  t["geometry"]):
        if sub == "locality" and cls in PLACE_KINDS and _name(names):
            p = wkb.loads(g)
            if frame.contains(p):
                places.append((p, PLACE_KINDS[cls], _name(names)))
    waters, inland = [], []
    t = _overture("theme=base/type=water/", bounds,
                  ["subtype", "class", "names", "geometry"])
    for sub, cls, names, g in zip(t["subtype"], t["class"], t["names"],
                                  t["geometry"]):
        if sub in INLAND_WATER and cls not in ("swimming_pool", "fountain"):
            geom = wkb.loads(g)
            # Leave out ponds and pools: only water a boat could be on.
            if geom.geom_type in ("Polygon", "MultiPolygon") and \
                    geom.area > 5e-7:
                inland.append(geom)
        if sub in ("physical", "ocean") and cls in (
                "bay", "strait", "sound", "sea", "ocean") and _name(names):
            p = wkb.loads(g).representative_point()
            if frame.contains(p):
                waters.append((p, 0, _name(names)))
    print(f"overture: {len(land)} land, {len(drying)} drying, {len(built)} "
          f"built-up, {len(marinas)} marinas, {len(piers)} piers, "
          f"{len(places)} places, {len(waters)} water names, "
          f"{len(inland)} inland waters")
    return land, drying, built, marinas, piers, places, waters, inland


def seamarks_from(features):
    """Buoys, beacons and lights among the area's extract features
    (osm_extract.load)."""
    out = []
    for f in features:
        kind = _seamark_kind(f["tags"])
        if kind is not None:
            out.append((Point(f["lon"], f["lat"]), kind,
                        f["tags"].get("seamark:name")
                        or f["tags"].get("name") or ""))
    print("seamarks (extract):", len(out))
    return out


def read_seamarks(bounds):
    """Buoys, beacons and lights from Overpass, or [] if unreachable. Only
    used when the area has no OpenStreetMap extract (osm_extract.py)."""
    west, south, east, north = bounds
    query = (f'[out:json][timeout:120];node["seamark:type"]'
             f'({south},{west},{north},{east});out;')
    # The public OpenStreetMap servers are busy at times: try each a few
    # times, waiting longer between tries.
    servers = ["https://overpass-api.de/api/interpreter",
               "https://overpass.kumi.systems/api/interpreter",
               "https://overpass.private.coffee/api/interpreter"]
    elements, last = None, None
    for attempt in range(3):
        for server in servers:
            url = server + "?data=" + urllib.parse.quote(query)
            try:
                req = urllib.request.Request(
                    url, headers={"User-Agent": "area-pack-builder/1"})
                with urllib.request.urlopen(req, timeout=180) as r:
                    elements = json.load(r)["elements"]
                break
            except Exception as e:  # noqa: BLE001 - try the next server
                last = e
                print(f"seamarks: {server} failed ({e})")
        if elements is not None:
            break
        time.sleep(30 * (attempt + 1))
    if elements is None:
        # The map is still useful without them.
        print("seamarks: skipped,", last)
        return []
    out = []
    for el in elements:
        tags = el.get("tags", {})
        kind = _seamark_kind(tags)
        if kind is None:
            continue
        out.append((Point(el["lon"], el["lat"]), kind,
                    tags.get("seamark:name") or tags.get("name") or ""))
    print("seamarks:", len(out))
    return out


def _seamark_kind(tags):
    t = tags.get("seamark:type", "")
    if t.endswith("_lateral"):
        cat = tags.get(f"seamark:{t}:category", "")
        return SEAMARK["starboard" if cat == "starboard" else "port"] \
            if cat in ("port", "starboard") else SEAMARK["other"]
    if t.endswith("_cardinal"):
        return SEAMARK.get(tags.get(f"seamark:{t}:category", ""),
                           SEAMARK["other"])
    for k in ("isolated_danger", "safe_water", "special_purpose"):
        if t.endswith(k):
            return SEAMARK[k]
    if t in ("light_major", "light_minor", "landmark") and \
            ("seamark:light:character" in tags or t != "landmark"):
        return SEAMARK["light"]
    if t.startswith("buoy_") or t.startswith("beacon_"):
        return SEAMARK["other"]
    return None


# ---------------------------------------------------------------- depths

def combined_depth(chart):
    """One depth grid for shading: the finest layer wherever it has data,
    coarser layers filling the gaps (the app's default rule).
    Returns (depth in metres with NaN for no data, bounds)."""
    _, _, _, layers = chart
    layers = sorted(layers, key=lambda l: (l[1][2] - l[1][0]) / l[2].shape[1])
    _, fb, fine = layers[0]
    depth = np.where(fine > 0, fine / 10.0, np.nan)
    for _, b, v in layers[1:]:
        rows, cols = depth.shape
        ys = fb[1] + (np.arange(rows) + 0.5) * (fb[3] - fb[1]) / rows
        xs = fb[0] + (np.arange(cols) + 0.5) * (fb[2] - fb[0]) / cols
        r = ((ys - b[1]) / (b[3] - b[1]) * v.shape[0]).astype(int)
        c = ((xs - b[0]) / (b[2] - b[0]) * v.shape[1]).astype(int)
        ok_r, ok_c = (r >= 0) & (r < v.shape[0]), (c >= 0) & (c < v.shape[1])
        coarse = np.full(depth.shape, np.nan)
        sub = v[np.ix_(r[ok_r], c[ok_c])]
        coarse[np.ix_(ok_r, ok_c)] = np.where(sub > 0, sub / 10.0, np.nan)
        depth = np.where(np.isnan(depth), coarse, depth)
    return depth, fb


def smooth_band(u, step, frame):
    """[u] with the staircase taken off its outlines (half a source grid
    square) and the corners rounded, cut to [frame]. Simplifying can make
    an outline cross itself, which stops the buffers ("side location
    conflict"), so the simplified shape is repaired first."""
    u = shapely.make_valid(u.simplify(step / 2))
    u = _areas_only(u)
    u = shapely.make_valid(u.buffer(step / 3, quad_segs=3)
                           .buffer(-step / 3, quad_segs=3))
    try:
        return u.intersection(frame)
    except shapely.errors.GEOSException:
        # Rarely the buffered outline still trips the overlay ("unable to
        # assign free hole to a shell"); snapping to a fine grid (a
        # hundredth of a source square) always works.
        return shapely.intersection(u, frame, grid_size=step / 100)


def depth_bands(chart, frame):
    """Areas of water shallower than 10, 5 and 2 m, and drying areas.
    Drawn on top of each other, deepest first, so they never leave gaps."""
    if not chart[3]:            # an inland square has no depths
        return {k: Polygon() for k in ("depth10", "depth5", "depth2",
                                       "dries")}
    depth, (w, s, e, n) = combined_depth(chart)
    # Smooth the blocky grid: resample 3x with bilinear interpolation so the
    # outlines follow the depths instead of the grid squares.
    k = 4
    have = ~np.isnan(depth)
    filled = np.where(have, depth, 50.0)
    fine = resample(filled, k, order=1)
    have_fine = resample(have.astype(float), k, order=1) > 0.5
    rows, cols = fine.shape
    # Grid rows are stored south first; rasterio wants north first.
    fine, have_fine = fine[::-1], have_fine[::-1]
    transform = from_bounds(w, s, e, n, cols, rows)
    out = {}
    for name, limit in (("depth10", 10.0), ("depth5", 5.0), ("depth2", 2.0),
                        ("dries", 0.15)):
        mask = (have_fine & (fine < limit)).astype("uint8")
        polys = [shape(g) for g, v in shapes(mask, mask=mask.astype(bool),
                                             transform=transform) if v == 1]
        u = unary_union(polys) if polys else Polygon()
        # Take the staircase off the outlines (half a source grid square)
        # and round the corners, so the shading looks like depth contours.
        step = (e - w) / depth.shape[1]
        out[name] = u = smooth_band(u, step, frame)
        print(f"depth band {name}: {len(list(_areas([u])))} areas")
    return out


# ---------------------------------------------------------------- writing

def _varint(n, out):
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return


def _zigzag(n):
    return (n << 1) ^ (n >> 63)


class Layer:
    def __init__(self, name, kind, min_zoom=0, max_zoom=99):
        self.name, self.kind = name, kind
        self.min_zoom, self.max_zoom = min_zoom, max_zoom
        self.count = 0
        self.body = bytearray()
        self.points = 0

    def add(self, parts, label="", subtype=0, origin=(0, 0)):
        parts = [p for p in parts if len(p) >= (1 if self.kind == "point"
                                                else 2)]
        if not parts:
            return
        b = self.body
        b.append(subtype)
        lab = label.encode()
        _varint(len(lab), b)
        b += lab
        _varint(len(parts), b)
        px, py = 0, 0
        for part in parts:
            _varint(len(part), b)
            for x, y in part:
                ix = round((x - origin[0]) / UNIT)
                iy = round((y - origin[1]) / UNIT)
                _varint(_zigzag(ix - px), b)
                _varint(_zigzag(iy - py), b)
                px, py = ix, iy
            self.points += len(part)
        self.count += 1

    def info(self):
        return {"name": self.name, "kind": self.kind, "minZoom": self.min_zoom,
                "maxZoom": self.max_zoom, "count": self.count}


def _tiles(bounds):
    w, s, e, n = bounds
    # Rounded first: (-5.2 - -6.4) / 0.1 is 12.000000000000002 in floating
    # point, which would add a last column of squares with no width.
    for i in range(math.ceil(round((e - w) / TILE, 6))):
        for j in range(math.ceil(round((n - s) / TILE, 6))):
            x0, y0 = w + i * TILE, s + j * TILE
            x1, y1 = min(e, x0 + TILE), min(n, y0 + TILE)
            if x1 - x0 > 1e-9 and y1 - y0 > 1e-9:
                yield box(x0, y0, x1, y1)


def _pieces(geom, tolerance, tiles, preserve):
    """[geom] simplified, then cut into [tiles] (or whole if tiles is None)."""
    if geom.is_empty:
        return []
    geom = geom.simplify(tolerance, preserve_topology=preserve)
    if tiles is None:
        return [geom]
    out = []
    for t in tiles:
        # Only cut the parts that can reach this square: much faster than
        # cutting the whole shape every time.
        near = [g for g in _parts(geom) if g.intersects(t)]
        if near:
            u = unary_union(near)
            try:
                out.append(shapely.clip_by_rect(u, *t.bounds))
            except shapely.errors.GEOSException:
                # Very thin slivers can trip the fast clip; the slower
                # exact intersection copes with them.
                out.append(shapely.make_valid(u).intersection(t))
    return out


def _parts(geom):
    return list(geom.geoms) if hasattr(geom, "geoms") else [geom]


def add_areas(layer, geom, tolerance, tiles=None, origin=(0, 0),
              min_area=0.0):
    for piece in _pieces(geom, tolerance, tiles, True):
        for p in _areas([piece]):
            if p.is_empty or p.area < max(min_area, tolerance * tolerance * 4):
                continue
            rings = [list(p.exterior.coords)[:-1]]
            rings += [list(r.coords)[:-1] for r in p.interiors]
            layer.add(rings, origin=origin)


def add_lines(layer, geom, tolerance, tiles=None, origin=(0, 0)):
    for piece in _pieces(geom, tolerance, tiles, False):
        parts = [list(l.coords) for l in _lines([piece]) if l.length > 0]
        if parts:
            layer.add(parts, origin=origin)


def _areas_only(geom):
    """The polygon parts of [geom]. Cutting land to the area's frame can
    leave stray lines and points where land only touches the edge; their
    mix is a GeometryCollection, which has no boundary."""
    if geom.is_empty:
        return Polygon()
    if geom.geom_type in ("Polygon", "MultiPolygon"):
        return geom
    parts = [g for g in getattr(geom, "geoms", [])
             if g.geom_type in ("Polygon", "MultiPolygon")]
    return unary_union(parts) if parts else Polygon()


def build(area, chart, features=None):
    """The offline map for [area] (from areas.py), given the area's chart
    pack as read by check_pack.read() and its OpenStreetMap extract
    features (osm_extract.load; None to ask Overpass for the seamarks).
    Returns the .sfmap bytes."""
    bounds = area["bounds"]
    origin = (bounds[0], bounds[1])
    frame = box(*bounds)
    tiles = list(_tiles(bounds))
    (land, drying, built, marinas, piers, places, waters,
     inland) = read_overture(bounds)
    seamarks = (seamarks_from(features) if features is not None
                else read_seamarks(bounds))
    land_u = unary_union(land).intersection(frame)
    # Water inside the coastline (harbours, rivers) is cut out of the land.
    inland_u = unary_union(inland).intersection(land_u) if inland else Polygon()
    land_u = _areas_only(land_u.difference(inland_u))
    drying_u = unary_union(drying).intersection(frame).difference(land_u) \
        if drying else Polygon()
    # Built-up areas and marinas are drawn over the land, so trim them to it.
    # Neighbouring blocks are joined (closing gaps under ~60 m, such as
    # streets) so towns draw as a few shapes rather than thousands.
    built_u = (unary_union(built).buffer(0.0003).buffer(-0.0003)
               .intersection(land_u)) if built else Polygon()
    bands = depth_bands(chart, frame)
    # The coastline is the edge of the land, not the edge of the area.
    coast = land_u.boundary.difference(frame.exterior.buffer(1e-7))

    layers = []

    def both(name, kind, geom, min_area=0.0):
        over = Layer(f"{name}", kind, 0, DETAIL_ZOOM)
        det = Layer(f"{name}", kind, DETAIL_ZOOM, 99)
        if kind == "area":
            add_areas(over, geom, OVERVIEW_TOLERANCE, origin=origin,
                      min_area=min_area)
            add_areas(det, geom, DETAIL_TOLERANCE, tiles, origin=origin)
        else:
            add_lines(over, geom, OVERVIEW_TOLERANCE, origin=origin)
            add_lines(det, geom, DETAIL_TOLERANCE, tiles, origin=origin)
        layers.extend([over, det])

    for name in ("depth10", "depth5", "depth2", "dries"):
        both(name, "area", bands[name])
    both("drying", "area", drying_u)
    both("land", "area", land_u)
    # Zoomed out, only towns show, not single streets of houses.
    both("builtUp", "area", built_u, min_area=0.002 * 0.003)

    marina_layer = Layer("marina", "area", 12, 99)
    for g, _ in marinas:
        add_areas(marina_layer, g.intersection(frame), DETAIL_TOLERANCE,
                  origin=origin)
    layers.append(marina_layer)

    both("coastline", "line", coast)
    pier_layer = Layer("pier", "line", 12, 99)
    add_lines(pier_layer, unary_union(piers).intersection(frame)
              if piers else LineString(), DETAIL_TOLERANCE, tiles,
              origin=origin)
    layers.append(pier_layer)

    def points(name, items, min_zoom=0):
        layer = Layer(name, "point", min_zoom, 99)
        for p, sub, label in items:
            layer.add([[(p.x, p.y)]], label=label, subtype=sub, origin=origin)
        layers.append(layer)

    points("seamark", seamarks, 12)
    marina_names = [(g.representative_point(), 0, n) for g, n in marinas if n]
    points("marinaName", marina_names, 13)
    points("waterName", waters, 10)
    points("place", places, 9)

    credits = list(CREDITS)
    if seamarks:
        credits.append(SEAMARK_CREDIT)
    meta = {
        "bounds": list(bounds),
        "built": datetime.date.today().isoformat(),
        "credits": credits,
        "layers": [l.info() for l in layers],
    }
    out = bytearray(b"SFMAP001")
    m = json.dumps(meta).encode()
    out += struct.pack("<I", len(m)) + m
    for l in layers:
        out += l.body
    for l in layers:
        print(f"  {l.name:12} z{l.min_zoom}-{l.max_zoom}: {l.count} features, "
              f"{l.points} points, {len(l.body) // 1024} KB")
    print("map:", len(out) // 1024, "KB")
    return bytes(out)


if __name__ == "__main__":
    sys.exit("Run build_area_pack.py, which builds the map with the chart.")
