"""Make the worldwide grid of area squares and the packs they are grouped in.

Plain English: the world's coasts are cut into squares one degree tall
and about 100 km wide (1 degree wide near the equator, 1.5 from 36
degrees, 2 from 54, 3 from 66, so every square is at least about 90 km
across and every width divides 360). A square is kept when a coastline
crosses it. Each square is built as its own small area (about 2 MB), so a
phone's router only ever holds the squares a route crosses.

People download packs, not squares, and a pack is a country
(2026-12-20): every country whose squares come to 20 MB or less is one
pack. A country under 10 MB is put in one pack with a neighbouring
country (squares within about a degree of each other, same continent)
while the pack stays at 20 MB or less, smallest first, so the list
isn't full of tiny countries. A country over 20 MB is split into areas:
neighbouring squares along one coast, grouped smallest first up to
20 MB and at most 15 x 10 degrees, and a piece under 5 MB left over
(an island off the coast) joins the nearest area of the country that
has room. Sizes are the real download sizes from the last published
list (--sizes), else the estimate below scaled to them.

Each square gets:
  key      n50w002: the south edge (n or s, degrees) and the west edge
           rounded down (e or w, degrees). Unique, because squares are
           at least a degree wide.
  batch    popular  well-known cruising grounds (built first)
           coasts   every other ice-free coast
           arctic   Arctic Canada, Hudson Bay, Arctic Alaska and
                    Greenland
           polar    Antarctica and the Southern Ocean islands, Arctic
                    Russia, Svalbard and everything north of 74 degrees
                    (built last; squares there stay 3 degrees wide, so
                    narrower than 90 km)
  country  the country with the most coastline in the square (ISO 3166
           two-letter code, lower case; Jersey and Guernsey are
           "channel_islands")
  name     its biggest coastal town (Natural Earth populated places);
           with no town in it, "Off" the town nearest its coast, or the
           sea it is in. Names never repeat within a country (the app
           lists squares by country): a repeated "Off Kirkwall" becomes
           "North of Kirkwall", and a name that still repeats gets the
           square's south-west corner, "Weddell Sea (75°S 30°W)". Pack
           names never repeat within a country either.
  est_kb   download size in KB: the real one from the published list
           given with --sizes, else estimated (1.09 KB per km of coast +
           0.24 KB per square km of sea, fitted to the first 20 packs)
           times EST_SCALE, the estimate's overshoot measured on the
           whole world (2026-12-20)

Writes area_pack/grid.csv (one row a square), area_pack/grid_packs.csv
(one row a pack) and area_pack/grid_countries.csv (each country's name and
continent). Both are committed: the grid only changes when this
script does, so pack keys stay the same from one build to the next.

Usage (needs shapely and numpy, and the internet for Natural Earth):
  python3 area_pack/make_grid.py [--data DIR] [--sizes areas.json]

--sizes is the published list (areas.json, saved from the bucket), so
packs are grouped by the squares' real sizes.
"""

import argparse
import collections
import csv
import json
import math
import os
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
NE_URL = ("https://raw.githubusercontent.com/nvkelso/natural-earth-vector/"
          "master/geojson/{}.geojson")
NE_FILES = ("ne_10m_coastline", "ne_10m_minor_islands",
            "ne_10m_admin_0_countries", "ne_10m_populated_places_simple",
            "ne_10m_geography_marine_polys")

# At most 3 degrees wide: nearer the poles squares are narrower than
# 90 km rather than wider (a 12-degree square would hold far too much).
WIDTHS = (1, 1.5, 2, 3)
GROUP_KB = 20 * 1024          # a pack: at most 20 MB to download
SMALL_COUNTRY_KB = 10 * 1024  # a country under this joins a neighbour
PIECE_KB = 5 * 1024           # a leftover piece of a big country under this
                              # joins the nearest area of the country
GROUP_MAX_W, GROUP_MAX_H = 15, 10   # degrees: an area of a big country
PIECE_GAP_DEG = 3.0           # ...if that area is this close (degrees)
MAX_COUNTRIES = 5             # in one pack of small countries
NEIGHBOUR_DEG = 1.0           # countries this close (degrees) are neighbours
COAST_KB_PER_KM, SEA_KB_PER_KM2 = 1.09, 0.24
EST_SCALE = 0.26              # the estimate is about 4 times the real size

# Well-known cruising grounds (west, south, east, north): a square whose
# middle is in one of these boxes is "popular".
POPULAR = {
    "NW Europe, Channel and Biscay": [(-11, 43, 10, 61)],
    "Spain and Portugal Atlantic": [(-10, 36, -5, 43)],
    "Mediterranean": [(-6, 30, 37, 46.5)],
    "Baltic and Denmark": [(9, 53, 31, 66)],
    "Norway": [(4, 58, 17, 70)],
    "Canaries, Madeira, Azores": [(-18.5, 27.5, -13, 29.5),
                                  (-17.5, 32.5, -16, 33.5),
                                  (-31.5, 36.5, -24.5, 40)],
    "US East and Gulf coasts": [(-82, 24, -66, 45.5), (-98, 24, -82, 31)],
    "Canada Maritimes": [(-67, 43, -59, 47.5)],
    "Caribbean and Bahamas": [(-86, 9.5, -59, 27.5)],
    "US and Canada West coast": [(-136, 32, -117, 59)],
    "Hawaii": [(-161, 18.5, -154, 22.5)],
    "Australia East and Perth": [(145, -44, 154, -19), (114, -34, 116, -31)],
    "New Zealand": [(166, -47.5, 179, -34)],
    "South Pacific islands": [(-152, -18, -148, -16), (-176, -22, -173, -15),
                              (176.5, -19.5, 180, -15.5),
                              (-180, -19.5, -178, -15.5),
                              (163, -23, 168.5, -19.5)],
    "Thailand and Malaysia": [(97, 5, 101, 9.5)],
}

# The "polar" batch: ice most of the year, built last (Antarctica, the
# French southern lands, Heard Island, South Georgia, Bouvet, Svalbard,
# Arctic Russia and everything north of 74 degrees or south of 56).
POLAR_COUNTRIES = {"aq", "tf", "hm", "gs", "bv", "sj"}
# Southern Ocean islands are listed with Antarctica.
SOUTHERN_OCEAN = {"aq", "tf", "hm", "gs", "bv"}

# Baltic and Gulf of Bothnia: a few centimetres of tide, so no tide
# constants (as for the Stockholm pack).
NO_TIDE_BOXES = [(12.6, 53.5, 31, 66.5)]

CONTINENTS = {
    "Europe": "europe", "Asia": "asia", "Africa": "africa",
    "North America": "north_america", "South America": "south_america",
    "Oceania": "oceania", "Antarctica": "antarctica",
}

# Natural Earth names that read oddly in a list.
COUNTRY_NAMES = {
    "us": "United States", "channel_islands": "Channel Islands",
    "ru": "Russia", "kr": "South Korea", "kp": "North Korea",
    "sy": "Syria", "ir": "Iran", "tz": "Tanzania",
    "cd": "DR Congo", "cg": "Republic of the Congo", "bn": "Brunei",
    "fm": "Micronesia", "vn": "Vietnam", "ci": "Côte d'Ivoire",
    "cv": "Cape Verde", "tl": "Timor-Leste", "ps": "Palestine",
    "mo": "Macau", "hk": "Hong Kong", "tw": "Taiwan", "bs": "Bahamas",
    "gm": "Gambia", "fk": "Falkland Islands", "cy": "Cyprus",
    "so": "Somalia", "co": "Colombia", "au": "Australia", "fr": "France",
    "ph": "Philippines",
}


def fetch(data_dir):
    os.makedirs(data_dir, exist_ok=True)
    for name in NE_FILES:
        path = os.path.join(data_dir, name + ".geojson")
        if not os.path.exists(path):
            print("downloading", name)
            urllib.request.urlretrieve(NE_URL.format(name), path)


def load(data_dir, name):
    from shapely.geometry import shape
    with open(os.path.join(data_dir, name + ".geojson")) as f:
        features = json.load(f)["features"]
    return [(shape(ft["geometry"]), ft["properties"]) for ft in features
            if ft.get("geometry")]


def width_for(lat0):
    """Square width in degrees for the row whose south edge is lat0."""
    near = min(abs(lat0), abs(lat0 + 1))
    for w in WIDTHS:
        if w * 111.32 * math.cos(math.radians(near)) >= 90:
            return w
    return WIDTHS[-1]


def square_key(west, south):
    lat = f"{'n' if south >= 0 else 's'}{abs(int(south)):02d}"
    lon0 = math.floor(west)
    lon = f"{'e' if lon0 >= 0 else 'w'}{abs(lon0):03d}"
    return lat + lon


def km_len(geom):
    """Rough length in km of a lon/lat line geometry."""
    import numpy as np
    total = 0.0
    for g in getattr(geom, "geoms", [geom]):
        if hasattr(g, "geoms"):
            total += km_len(g)
            continue
        if g.is_empty or g.geom_type not in ("LineString", "LinearRing"):
            continue
        c = np.asarray(g.coords)
        if len(c) < 2:
            continue
        d = np.diff(c, axis=0)
        mid = np.radians((c[1:, 1] + c[:-1, 1]) / 2)
        total += float(np.sum(np.hypot(d[:, 0] * 111.32 * np.cos(mid),
                                       d[:, 1] * 110.57)))
    return total


def km2(bounds, fraction=1.0):
    w, s, e, n = bounds
    mid = math.radians((s + n) / 2)
    return (e - w) * 111.32 * math.cos(mid) * (n - s) * 110.57 * fraction


def country_key(props):
    iso = props.get("ISO_A2_EH") or props.get("ISO_A2") or "-99"
    if iso in ("JE", "GG"):
        return "channel_islands"
    if iso == "-99":
        iso = {"CYN": "CY", "SOL": "SO", "ESB": "CY", "WSB": "CY",
               "CNM": "CY", "USG": "CU", "KOS": "XK", "PGA": "VN",
               "SCR": "PH", "BJN": "CO", "SER": "CO"}.get(
                   props.get("ADM0_A3"), props.get("ADM0_A3", "xx"))
    return iso.lower()


# Where the United Nations' list of regions differs from Natural Earth's:
# the Chagos islands, and Wake, Midway and the like.
CONTINENT_FIXES = {"io": "africa", "um": "oceania"}


def continent_of(props, lon):
    if country_key(props) in CONTINENT_FIXES:
        return CONTINENT_FIXES[country_key(props)]
    c = props.get("CONTINENT", "")
    if c in CONTINENTS:
        return CONTINENTS[c]
    # "Seven seas (open ocean)": island countries far from a continent.
    if -30 <= lon <= 60:
        return "africa"
    if 60 < lon <= 100:
        return "asia"
    return "oceania"


def batch_of(bounds, country):
    """popular, coasts, arctic or polar."""
    w, s, e, n = bounds
    if country in POLAR_COUNTRIES or s < -56 or s >= 74:
        return "polar"          # (north of 74: pack ice most of the year)
    if country == "ru" and s >= 60 and w >= 40:
        return "polar"          # Arctic Russia
    if country == "gl":
        return "arctic"
    if country == "ca" and (s >= 66 or (s >= 55 and -96 <= w <= -64)):
        return "arctic"         # Arctic Canada and Hudson Bay
    if s >= 72 or (s >= 66 and not -25 <= w <= 32):
        return "arctic" if country in ("ca", "us") else "polar"
    if in_boxes(bounds, [b for bs in POPULAR.values() for b in bs]):
        return "popular"
    return "coasts"


def in_boxes(bounds, boxes):
    cx, cy = (bounds[0] + bounds[2]) / 2, (bounds[1] + bounds[3]) / 2
    return any(b[0] <= cx <= b[2] and b[1] <= cy <= b[3] for b in boxes)


def make_squares(data_dir):
    from shapely.geometry import box
    from shapely.strtree import STRtree
    coast = [g for g, _ in load(data_dir, "ne_10m_coastline")]
    coast += [g.boundary for g, _ in load(data_dir, "ne_10m_minor_islands")]
    coast_tree = STRtree(coast)
    countries = load(data_dir, "ne_10m_admin_0_countries")
    country_tree = STRtree([g for g, _ in countries])
    places = load(data_dir, "ne_10m_populated_places_simple")
    place_tree = STRtree([g for g, _ in places])
    seas = load(data_dir, "ne_10m_geography_marine_polys")
    sea_tree = STRtree([g for g, _ in seas])

    squares = []
    for lat0 in range(-85, 85):
        w = width_for(lat0)
        for k in range(int(round(360 / w))):
            lon0 = -180 + k * w
            bounds = (lon0, lat0, lon0 + w, lat0 + 1)
            bb = box(*bounds)
            hits = coast_tree.query(bb)
            if not len(hits):
                continue
            pieces = [coast[i].intersection(bb) for i in hits]
            coast_km = sum(km_len(p) for p in pieces if not p.is_empty)
            if coast_km <= 0:
                continue
            # Country: the most country outline in the square; else the
            # nearest country (small islands missing from the outlines).
            best, best_len, land = None, 0.0, 0.0
            for i in country_tree.query(bb):
                g, p = countries[i]
                try:
                    land += g.intersection(bb).area
                    edge = g.boundary.intersection(bb).length
                except Exception:
                    continue
                if edge > best_len:
                    best, best_len = p, edge
            if best is None:
                best = countries[int(country_tree.nearest(bb.centroid))][1]
            country = country_key(best)
            batch = batch_of(bounds, country)
            if batch is None:
                continue
            land_frac = min(1.0, land / bb.area)
            est_kb = EST_SCALE * max(150, COAST_KB_PER_KM * coast_km
                                     + SEA_KB_PER_KM2
                                     * km2(bounds, 1 - land_frac))
            # Places in the square, those near the coast (about 20 km)
            # first, then by population.
            found = []
            for i in place_tree.query(bb):
                g, p = places[i]
                if not bb.contains(g):
                    continue
                coastal = any(coast[j].distance(g) < 0.2 for j in hits)
                found.append((coastal, p.get("pop_max") or 0, p["name"],
                              p.get("adm1name") or ""))
            found.sort(reverse=True)
            near, near_dir = "", ""
            if not found:
                near, near_dir = nearest_place(
                    bb, [p for p in pieces if not p.is_empty], places,
                    place_tree)
            sea_name = ""
            if not found:
                most = 0
                for i in sea_tree.query(bb):
                    g, p = seas[i]
                    try:
                        a = g.intersection(bb).area
                    except Exception:
                        continue
                    if a > most and p.get("name"):
                        most, sea_name = a, p["name"]
                if sea_name.isupper():
                    sea_name = sea_name.title()
            squares.append(dict(
                key=square_key(lon0, lat0), bounds=bounds, batch=batch,
                country=country,
                country_name=(COUNTRY_NAMES.get(country)
                              or best.get("NAME_LONG") or best.get("NAME")),
                continent=("antarctica" if country in SOUTHERN_OCEAN
                           else continent_of(best, lon0 + w / 2)),
                coast_km=round(coast_km, 1), est_kb=round(est_kb),
                places=[(coastal, pop, name, adm1)
                        for coastal, pop, name, adm1 in found],
                sea=sea_name, near=near, near_dir=near_dir,
                # (the global tide model stops at 80 degrees south)
                tides=("none" if in_boxes(bounds, NO_TIDE_BOXES)
                       or lat0 < -80 else ""),
                currents="noaa" if country == "us" else ""))
        print(f"row {lat0}: {len(squares)} squares so far", flush=True)
    return squares


COMPASS = ("East", "Northeast", "North", "Northwest", "West", "Southwest",
           "South", "Southeast")


def compass(dx, dy):
    """"North" for a step of (dx, dy) (km east, km north): one of eight."""
    return COMPASS[round(math.degrees(math.atan2(dy, dx)) / 45) % 8]


def nearest_place(bb, coast, places, place_tree):
    """For a square with no town in it: the town nearest the square's
    coast (within 1.5 degrees of the square), and which way the coast
    lies from it ("North"). Measured on the coast, not the square's
    middle, so a square whose only land is near another town's islands
    is named after that town (squares off Orkney and Shetland were all
    "Off Kirkwall" when measured from the middle). Returns ("", "") when no town is that close."""
    from shapely.affinity import scale
    from shapely.ops import unary_union
    if not coast:
        return "", ""
    k = math.cos(math.radians((bb.bounds[1] + bb.bounds[3]) / 2))
    line = scale(unary_union(coast), xfact=k, yfact=1, origin=(0, 0))
    best = None
    for i in place_tree.query(bb.buffer(1.5)):
        g, p = places[i]
        if g.distance(bb) >= 1.5:
            continue
        d = line.distance(scale(g, xfact=k, yfact=1, origin=(0, 0)))
        if best is None or (d, p["name"]) < best[:2]:
            best = (d, p["name"], g)
    if best is None:
        return "", ""
    mid = unary_union(coast).centroid
    _, name, g = best
    return name, compass((mid.x - g.x) * k, mid.y - g.y)


def sea_neighbours(squares, data_dir):
    """Pairs of squares (indexes) in the same country and batch that
    share an edge with at least 5 km of sea along it, so a pack follows
    the coast and never joins two coasts across land."""
    from shapely.geometry import LineString
    from shapely.strtree import STRtree
    land = [g for g, _ in load(data_dir, "ne_10m_admin_0_countries")]
    land_tree = STRtree(land)
    rows = collections.defaultdict(list)
    for i, s in enumerate(squares):
        rows[int(s["bounds"][1])].append(i)
    pairs = []
    for i, s in enumerate(squares):
        row = int(s["bounds"][1])
        for j in rows[row] + rows[row + 1]:
            t = squares[j]
            if (j <= i or s["country"] != t["country"]
                    or s["batch"] != t["batch"]):
                continue
            edge = shared_edge(s["bounds"], t["bounds"])
            if edge is None:
                continue
            line = LineString(edge)
            wet = line
            for k in land_tree.query(line):
                wet = wet.difference(land[k])
                if wet.is_empty:
                    break
            if not wet.is_empty and km_len(wet) >= 5:
                pairs.append((i, j))
    return pairs


def shared_edge(a, b):
    """The edge two squares share, as two (lon, lat) points, or None when
    they only meet at a corner or not at all."""
    eps = 1e-6
    for x in (a[2], a[0]):
        if abs(x - (b[0] if x == a[2] else b[2])) < eps:
            lo, hi = max(a[1], b[1]), min(a[3], b[3])
            if hi - lo > eps:
                return ((x, lo), (x, hi))
    for y in (a[3], a[1]):
        if abs(y - (b[1] if y == a[3] else b[3])) < eps:
            lo, hi = max(a[0], b[0]), min(a[2], b[2])
            if hi - lo > eps:
                return ((lo, y), (hi, y))
    return None


def group(squares, pairs, limit_kb=GROUP_KB, max_w=GROUP_MAX_W,
          max_h=GROUP_MAX_H):
    """Merge neighbouring squares ([pairs], from sea_neighbours), smallest
    first, while a pack stays under limit_kb and max_w x max_h degrees.
    Returns lists of squares."""
    n = len(squares)
    owner = list(range(n))
    members = {i: [i] for i in range(n)}
    size = {i: squares[i]["est_kb"] for i in range(n)}
    bb = {i: list(squares[i]["bounds"]) for i in range(n)}
    changed = True
    while changed:
        changed = False
        cand = sorted((size[owner[i]] + size[owner[j]], owner[i], owner[j])
                      for i, j in pairs if owner[i] != owner[j])
        for total, a, b in cand:
            if a not in members or b not in members or total > limit_kb:
                continue
            if size[a] + size[b] != total:
                continue        # one of them grew earlier in this pass
            u = [min(bb[a][0], bb[b][0]), min(bb[a][1], bb[b][1]),
                 max(bb[a][2], bb[b][2]), max(bb[a][3], bb[b][3])]
            if u[2] - u[0] > max_w or u[3] - u[1] > max_h:
                continue
            for m in members[b]:
                owner[m] = a
            members[a] += members.pop(b)
            size[a] = total
            bb[a] = u
            del size[b]
            changed = True
    return [[squares[i] for i in sorted(ms)] for ms in members.values()]


def apply_sizes(squares, path):
    """Gives each square listed in the published list at [path]
    (areas.json) its real download size, in KB. Returns how many."""
    if not path:
        return 0
    with open(path, encoding="utf-8") as f:
        listed = {a["key"]: a.get("downloadBytes")
                  for a in json.load(f)["areas"]}
    n = 0
    for s in squares:
        b = listed.get(s["key"])
        if b:
            s["est_kb"] = max(1, round(b / 1024))
            n += 1
    return n


def box_gap(a, b):
    """Degrees between two boxes (west, south, east, north), 0 when they
    touch: east-west measured at their latitude, across the 180th
    meridian too."""
    dy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
    dx = min(max(0.0, max(a[0], b[0] + o) - min(a[2], b[2] + o))
             for o in (-360, 0, 360))
    lat = min(abs(v) for v in (a[1], a[3], b[1], b[3]))
    return max(dx * math.cos(math.radians(min(lat, 89))), dy)


def country_neighbours(squares, deg=NEIGHBOUR_DEG):
    """Pairs of countries (keys, sorted) on the same continent with
    squares within [deg] degrees of each other."""
    rows = collections.defaultdict(list)
    for s in squares:
        rows[int(math.floor(s["bounds"][1]))].append(s)
    reach = int(math.ceil(deg)) + 1
    out = set()
    for s in squares:
        row = int(math.floor(s["bounds"][1]))
        for r in range(row - reach, row + reach + 1):
            for t in rows.get(r, ()):
                if (t["country"] == s["country"]
                        or t["continent"] != s["continent"]):
                    continue
                pair = tuple(sorted((s["country"], t["country"])))
                if pair in out:
                    continue
                if box_gap(s["bounds"], t["bounds"]) <= deg:
                    out.add(pair)
    return out


def _kb(sq):
    return sum(s["est_kb"] for s in sq)


def _gap(a, b):
    """Degrees between the nearest squares of two groups."""
    return min(box_gap(s["bounds"], t["bounds"]) for s in a for t in b)


def fold_pieces(parts, piece_kb=PIECE_KB, limit_kb=GROUP_KB,
                max_gap=PIECE_GAP_DEG):
    """Joins each piece under piece_kb (an island off a big country's
    coast) to the nearest other part with room within max_gap degrees,
    smallest piece first. A piece far from the rest (Martinique, of
    France) stays a pack of its own."""
    parts = [list(p) for p in parts]
    done = set()
    while True:
        small = [p for p in parts
                 if _kb(p) < piece_kb and id(p) not in done]
        if not small or len(parts) < 2:
            return parts
        p = min(small, key=lambda p: (_kb(p), p[0]["key"]))
        room = [q for q in parts
                if q is not p and _kb(p) + _kb(q) <= limit_kb
                and _gap(p, q) <= max_gap]
        if not room:
            done.add(id(p))
            continue
        q = min(room, key=lambda q: (_gap(p, q), _kb(q), q[0]["key"]))
        q.extend(p)
        parts.remove(p)
        done.discard(id(q))


def join_small(countries, neighbours, small_kb=SMALL_COUNTRY_KB,
               limit_kb=GROUP_KB, max_countries=MAX_COUNTRIES):
    """Puts countries under small_kb in one pack with a neighbour
    ([neighbours], pairs of country keys), smallest pack first, while
    together they are at limit_kb or less and max_countries or fewer (so
    a name stays readable). Small countries join each other first (both
    under small_kb, so a pack stops growing at about small_kb); then a
    pack still under small_kb joins any neighbour with room (Uruguay
    with Argentina). [countries] is a list of
    whole countries (lists of squares); returns the packs."""
    owner = {sq[0]["country"]: i for i, sq in enumerate(countries)}
    packs = {i: list(sq) for i, sq in enumerate(countries)}
    both_small = True
    while True:
        best = None
        for a, b in neighbours:
            if a not in owner or b not in owner:
                continue
            i, j = owner[a], owner[b]
            if i == j:
                continue
            ki, kj = _kb(packs[i]), _kb(packs[j])
            small = (max(ki, kj) if both_small else min(ki, kj)) < small_kb
            n = len({s["country"] for s in packs[i] + packs[j]})
            if not small or ki + kj > limit_kb or n > max_countries:
                continue
            cand = (ki + kj, min(i, j), max(i, j))
            if best is None or cand < best:
                best = cand
        if best is None:
            if not both_small:
                return [packs[i] for i in sorted(packs)]
            both_small = False
            continue
        _, i, j = best
        for s in packs[j]:
            owner[s["country"]] = i
        packs[i] += packs.pop(j)


def country_packs(squares, pairs):
    """The packs (lists of squares) and what each is: "country" (all of
    one country), "countries" (small neighbours together) or "area" (part
    of a country over GROUP_KB). [pairs] come from sea_neighbours."""
    by = collections.defaultdict(list)
    for i, s in enumerate(squares):
        by[s["country"]].append(i)
    pairs_of = collections.defaultdict(list)
    for i, j in pairs:
        pairs_of[squares[i]["country"]].append((i, j))
    whole, out = [], []
    for c in sorted(by):
        idx = by[c]
        sq = [squares[i] for i in idx]
        if _kb(sq) <= GROUP_KB:
            whole.append(sq)
            continue
        local = {i: n for n, i in enumerate(idx)}
        parts = group(sq, [(local[i], local[j]) for i, j in pairs_of[c]])
        out += [(p, "area") for p in fold_pieces(parts)]
    for p in join_small(whole, country_neighbours(squares)):
        kind = "country" if len({s["country"] for s in p}) == 1 else \
            "countries"
        out.append((p, kind))
    return out


def join_names(names):
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def square_name(s):
    if s["places"]:
        return s["places"][0][2]
    if s["near"]:
        return f"Off {s['near']}"
    return s["sea"] or f"{s['country_name']} coast"


def corner(bounds):
    """"59°N 4°W": a square's south-west corner, as in its key."""
    w, s = bounds[0], bounds[1]
    return (f"{abs(s):g}°{'N' if s >= 0 else 'S'} "
            f"{abs(w):g}°{'E' if w >= 0 else 'W'}")


def unique_names(items, name_of, off_name=None,
                 square_of=lambda it: it):
    """Names for [items] (squares or packs), none repeated within a
    country, since the app lists them by country. A repeated "Off
    Kirkwall" becomes "North of Kirkwall" (off_name gives it); a name that
    still repeats gets the south-west corner of its square (square_of; a
    pack's is the square its key names, so it never repeats): "Weddell
    Sea (75°S 30°W)". Returns {id(item): name}."""
    names = {id(it): name_of(it) for it in items}
    for _ in range(2):
        seen = collections.Counter((it["country"], names[id(it)])
                                   for it in items)
        for it in items:
            n = names[id(it)]
            if seen[(it["country"], n)] < 2:
                continue
            if _ == 0 and off_name and off_name(it):
                names[id(it)] = off_name(it)
            elif _ == 1:
                names[id(it)] = f"{n} ({corner(square_of(it)['bounds'])})"
    return names


def name_squares(squares):
    """Gives every square its name (s["name"]), unique within its country."""
    def off(s):
        if s["places"] or not s["near"] or not s.get("near_dir"):
            return None
        return f"{s['near_dir']} of {s['near']}"
    names = unique_names(squares, square_name, off)
    for s in squares:
        s["name"] = names[id(s)]


def where(bounds):
    w, s, e, n = bounds

    def lat(v):
        return f"{abs(v):g}°{'N' if v >= 0 else 'S'}"

    def lon(v):
        return f"{abs(v):g}°{'E' if v >= 0 else 'W'}"
    return f"{lat(s)} to {lat(n)}, {lon(w)} to {lon(e)}"


def describe_square(s):
    names = [p[2] for p in s["places"][:5]]
    return (f"Coast and waters from {where(s['bounds'])}"
            + (f", including {join_names(names)}." if names else "."))


def region_of(squares):
    adm1 = collections.Counter(p[3] for s in squares for p in s["places"][:3]
                               if p[3])
    name = squares[0]["country_name"]
    if adm1:
        return f"{name}: {adm1.most_common(1)[0][0]}"
    return name


def pack_title(sq, names):
    """"Penzance to Plymouth": the biggest coastal places in the two
    named squares furthest apart; one place for a pack of one square."""
    named = [s for s in sq if s["places"] and s["places"][0][0]]
    if len(named) >= 2:
        def mid(s):
            b = s["bounds"]
            return ((b[0] + b[2]) / 2 * math.cos(math.radians(b[1])),
                    (b[1] + b[3]) / 2)
        far, ends = -1, None
        for i, a in enumerate(named):
            for b in named[i + 1:]:
                d = math.dist(mid(a), mid(b))
                if d > far:
                    far, ends = d, (a, b)
        a, b = sorted(ends, key=lambda s: (-s["bounds"][3], s["bounds"][0]))
        first, second = a["places"][0][2], b["places"][0][2]
        if first != second:
            return f"{first} to {second}"
    if len(names) >= 2:
        return f"{names[0]} and {names[1]}"
    if names:
        return names[0]
    # No town in the pack: "Off" the town nearest its biggest coast, or
    # the sea (made unique within the country later, in pack_rows).
    return square_name(lead_square(sq))


def lead_square(sq):
    """The square a pack with no town in it is named after: the one with
    a town nearby and the most coast."""
    return max(sq, key=lambda s: (bool(s["near"]), s["coast_km"], s["key"]))


def countries_of(sq):
    """The countries in a pack, biggest first: [(key, name)]."""
    kb, names = collections.Counter(), {}
    for s in sq:
        kb[s["country"]] += s["est_kb"]
        names[s["country"]] = s["country_name"]
    return [(c, names[c]) for c in sorted(kb, key=lambda c: (-kb[c], c))]


def pack_rows(groups):
    """Rows for grid_packs.csv from country_packs (a pack and its kind;
    a bare list of squares is an area)."""
    packs, used = [], set()
    for g in groups:
        sq, kind = g if isinstance(g, tuple) else (g, "area")
        sq = sorted(sq, key=lambda s: s["key"])
        ranked = sorted({(p[0], p[1], p[2]) for s in sq for p in s["places"]},
                        reverse=True)
        if any(r[0] for r in ranked):    # coastal places only, if any
            ranked = [r for r in ranked if r[0]]
        names = []
        for _, _, name in ranked:
            if name not in names:
                names.append(name)
        first = max(sq, key=lambda s: (s["est_kb"], s["key"]))
        countries = countries_of(sq)
        country = countries[0][0]
        lead = [s for s in sq if s["country"] == country]
        bounds = (min(s["bounds"][0] for s in sq),
                  min(s["bounds"][1] for s in sq),
                  max(s["bounds"][2] for s in sq),
                  max(s["bounds"][3] for s in sq))
        including = (f", including {join_names(names[:6])}." if names
                     else ".")
        if kind == "country":
            key, title = country, lead[0]["country_name"]
            desc = f"The whole coast of {title}{including}"
        elif kind == "countries":
            key = "_".join(sorted(c for c, _ in countries))
            title = join_names(sorted(n for _, n in countries))
            desc = f"The whole coasts of {title}{including}"
        else:
            key = f"{country}_{first['key']}"
            title = pack_title(sq, names)
            desc = f"Coast and waters from {where(bounds)}{including}"
        assert key not in used, key
        used.add(key)
        batch = collections.Counter(s["batch"] for s in sq).most_common(1)
        packs.append(dict(
            key=key, name=title, description=desc, region=region_of(lead),
            country=country, country_name=lead[0]["country_name"],
            countries=[c for c, _ in countries], kind=kind,
            continent=sq[0]["continent"], batch=batch[0][0],
            bounds=bounds, squares=[s["key"] for s in sq],
            est_kb=sum(s["est_kb"] for s in sq), lead=lead_square(sq),
            first=first))
        for s in sq:
            s["pack"] = key
    def off(p):
        s = p["lead"]
        if (p["kind"] != "area" or s["places"] or not s["near"] or not s.get("near_dir")
                or p["name"] != square_name(s)):
            return None
        return f"{s['near_dir']} of {s['near']}"
    names = unique_names(packs, lambda p: p["name"], off,
                         lambda p: p["first"])
    for p in packs:
        p["name"] = names[id(p)]
    return packs


def write(squares, packs, out_dir):
    with open(os.path.join(out_dir, "grid.csv"), "w", newline="") as f:
        wr = csv.writer(f, lineterminator="\n")
        wr.writerow(["key", "west", "south", "east", "north", "batch",
                     "country", "pack", "name", "description", "region",
                     "tides", "currents", "coast_km", "est_kb"])
        for s in sorted(squares, key=lambda s: s["key"]):
            wr.writerow([s["key"], *[f"{v:g}" for v in s["bounds"]],
                         s["batch"], s["country"], s["pack"],
                         s.get("name") or square_name(s), describe_square(s),
                         region_of([s]), s["tides"], s["currents"],
                         s["coast_km"], s["est_kb"]])
    with open(os.path.join(out_dir, "grid_packs.csv"), "w", newline="") as f:
        wr = csv.writer(f, lineterminator="\n")
        wr.writerow(["key", "name", "description", "region", "country",
                     "country_name", "countries", "kind", "continent",
                     "batch", "west", "south", "east", "north", "squares",
                     "est_kb"])
        for p in sorted(packs, key=lambda p: p["key"]):
            wr.writerow([p["key"], p["name"], p["description"], p["region"],
                         p["country"], p["country_name"],
                         " ".join(p["countries"]), p["kind"], p["continent"],
                         p["batch"], *[f"{v:g}" for v in p["bounds"]],
                         " ".join(p["squares"]), p["est_kb"]])
    with open(os.path.join(out_dir, "grid_countries.csv"), "w",
              newline="") as f:
        wr = csv.writer(f, lineterminator="\n")
        wr.writerow(["key", "name", "continent"])
        # One continent a country: where most of its squares are
        # (France's overseas squares are listed with France in Europe).
        where_ = collections.defaultdict(collections.Counter)
        for s in squares:
            where_[(s["country"], s["country_name"])][s["continent"]] += 1
        for (c, name), n in sorted(where_.items()):
            wr.writerow([c, name, n.most_common(1)[0][0]])


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", default=os.path.join(
        os.environ.get("TMPDIR", "/tmp"), "naturalearth"))
    ap.add_argument("--out", default=HERE)
    ap.add_argument("--sizes", help="the published areas.json, for the "
                    "squares' real sizes")
    a = ap.parse_args()
    fetch(a.data)
    squares = make_squares(a.data)
    print(f"{apply_sizes(squares, a.sizes)} squares have their real size")
    keys = [s["key"] for s in squares]
    assert len(keys) == len(set(keys)), "square keys repeat"
    name_squares(squares)
    packs = pack_rows(country_packs(squares,
                                    sea_neighbours(squares, a.data)))
    for items in (squares, packs):
        names = collections.Counter((i["country"], i["name"]) for i in items)
        assert max(names.values()) == 1, names.most_common(1)
    write(squares, packs, a.out)
    by = collections.Counter(p["batch"] for p in packs)
    sq = collections.Counter(s["batch"] for s in squares)
    for b in ("popular", "coasts", "arctic", "polar"):
        kb = sum(p["est_kb"] for p in packs if p["batch"] == b)
        print(f"{b}: {sq[b]} squares in {by[b]} packs, about "
              f"{kb / 1048576:.1f} GB")
    kinds = collections.Counter(p["kind"] for p in packs)
    print(", ".join(f"{n} {k}" for k, n in sorted(kinds.items())))


if __name__ == "__main__":
    main()
