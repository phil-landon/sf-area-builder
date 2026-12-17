"""Make the worldwide grid of area squares and the packs they are grouped in.

Plain English: the world's coasts are cut into squares one degree tall
and about 100 km wide (1 degree wide near the equator, 1.5 from 36
degrees, 2 from 54, 3 from 66, so every square is at least about 90 km
across and every width divides 360). A square is kept when a coastline
crosses it. Each square is built as its own small area (about 2 MB), so a
phone's router only ever holds the squares a route crosses.

People download packs, not squares: neighbouring squares in the same
country are grouped into one pack until the group would pass about 16 MB
(estimated), so a pack is at most about 20 MB (the estimate can be 30%
out). Islands and short coasts make smaller packs.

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
  est_kb   estimated pack size: 1.09 KB per km of coast + 0.24 KB per
           square km of sea, fitted to the first 20 packs (+-30%)

Writes area_pack/grid.csv (one row a square) and area_pack/grid_packs.csv
(one row a pack). Both are committed: the grid only changes when this
script does, so pack keys stay the same from one build to the next.

Usage (needs shapely and numpy, and the internet for Natural Earth):
  python3 area_pack/make_grid.py [--data DIR]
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
GROUP_KB = 16 * 1024          # estimated; real packs up to about 20 MB
GROUP_MAX_W, GROUP_MAX_H = 6, 4   # degrees, so a pack stays one stretch of coast
COAST_KB_PER_KM, SEA_KB_PER_KM2 = 1.09, 0.24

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
    "gm": "Gambia", "fk": "Falkland Islands",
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


def continent_of(props, lon):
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
            est_kb = max(150, COAST_KB_PER_KM * coast_km
                         + SEA_KB_PER_KM2 * km2(bounds, 1 - land_frac))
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


def group(squares, pairs, limit_kb=GROUP_KB):
    """Merge neighbouring squares ([pairs], from sea_neighbours), smallest
    first, while a pack stays under limit_kb and GROUP_MAX_W x
    GROUP_MAX_H degrees. Returns lists of squares."""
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
            if u[2] - u[0] > GROUP_MAX_W or u[3] - u[1] > GROUP_MAX_H:
                continue
            for m in members[b]:
                owner[m] = a
            members[a] += members.pop(b)
            size[a] = total
            bb[a] = u
            del size[b]
            changed = True
    return [[squares[i] for i in sorted(ms)] for ms in members.values()]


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


def pack_rows(groups):
    packs, used = [], set()
    for sq in groups:
        ranked = sorted({(p[0], p[1], p[2]) for s in sq for p in s["places"]},
                        reverse=True)
        if any(r[0] for r in ranked):    # coastal places only, if any
            ranked = [r for r in ranked if r[0]]
        names = []
        for _, _, name in ranked:
            if name not in names:
                names.append(name)
        first = max(sq, key=lambda s: s["est_kb"])
        country = sq[0]["country"]
        key = f"{country}_{first['key']}"
        assert key not in used, key
        used.add(key)
        title = pack_title(sq, names)
        bounds = (min(s["bounds"][0] for s in sq),
                  min(s["bounds"][1] for s in sq),
                  max(s["bounds"][2] for s in sq),
                  max(s["bounds"][3] for s in sq))
        desc = (f"Coast and waters from {where(bounds)}"
                + (f", including {join_names(names[:6])}." if names else "."))
        packs.append(dict(
            key=key, name=title, description=desc, region=region_of(sq),
            country=country, country_name=sq[0]["country_name"],
            continent=sq[0]["continent"], batch=sq[0]["batch"],
            bounds=bounds, squares=[s["key"] for s in sq],
            est_kb=sum(s["est_kb"] for s in sq), lead=lead_square(sq), first=first))
        for s in sq:
            s["pack"] = key
    def off(p):
        s = p["lead"]
        if (s["places"] or not s["near"] or not s.get("near_dir")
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
                     "country_name", "continent", "batch", "west", "south",
                     "east", "north", "squares", "est_kb"])
        for p in sorted(packs, key=lambda p: p["key"]):
            wr.writerow([p["key"], p["name"], p["description"], p["region"],
                         p["country"], p["country_name"], p["continent"],
                         p["batch"], *[f"{v:g}" for v in p["bounds"]],
                         " ".join(p["squares"]), p["est_kb"]])


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", default=os.path.join(
        os.environ.get("TMPDIR", "/tmp"), "naturalearth"))
    ap.add_argument("--out", default=HERE)
    a = ap.parse_args()
    fetch(a.data)
    squares = make_squares(a.data)
    keys = [s["key"] for s in squares]
    assert len(keys) == len(set(keys)), "square keys repeat"
    name_squares(squares)
    packs = pack_rows(group(squares, sea_neighbours(squares, a.data)))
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


if __name__ == "__main__":
    main()
