"""The areas the app offers as downloadable area packs.

Each area holds everything the app needs for one square of coast with no
signal: the chart pack (land and depth, for the router), the offline map
you see under the route, and the tide constants (heights and streams).

THE AREAS are the squares of the worldwide grid in grid.csv: one degree
tall and about 100 km wide, wherever a coastline crosses (made by
make_grid.py from Natural Earth; see its notes). Each square is built on
its own, so a phone's router only holds the squares a route crosses.

PACKS (grid_packs.csv) are what people download: a whole country up to
20 MB ("country"), small neighbouring countries together ("countries",
Uruguay with Argentina), or an area of a country over 20 MB ("area").
areas.json lists both: every square, with the pack it belongs to, and
every pack, with its squares and countries. The app lists the countries
by continent and downloads all of a pack's squares together.
grid_countries.csv names every country and its continent.

Everything else is worked out from where a square is:

  * depths: every depth source in chart_pack/depth_sources.py whose
    coverage includes the square (EMODnet in Europe, NOAA BlueTopo in the
    US, GEBCO everywhere), each kept as its own layer;
  * tides: the finest tide model in tide_pack/tide_sources.py that
    covers the square (Copernicus North West Shelf 1.5 km around the UK
    and the Channel, Iberia-Biscay-Ireland 2.5 km further south, the
    global ~9 km tide everywhere else). The Baltic has none (a few
    centimetres of tide): grid.csv says tides "none" there.
  * NOAA tidal current stations on top, in US squares (currents "noaa").

To change the squares or how they are grouped, change make_grid.py and
run it again: `python3 area_pack/make_grid.py`. `python3 areas.py` lists
every square with the sources it gets; `--packs` lists the packs.

Batches (grid.csv "batch"): "popular" cruising grounds, other ice-free
"coasts", the "arctic" (Arctic Canada, Hudson Bay, Arctic Alaska,
Greenland) and the "polar" coasts (Antarctica and the Southern Ocean
islands, Svalbard, Arctic Russia, everything north of 74 degrees). The
Area packs job can build one batch, or part of one, at a time.
"""

import csv
import os

HERE = os.path.dirname(os.path.abspath(__file__))
GRID = os.path.join(HERE, "grid.csv")
GRID_PACKS = os.path.join(HERE, "grid_packs.csv")
GRID_COUNTRIES = os.path.join(HERE, "grid_countries.csv")
BATCHES = ("popular", "coasts", "arctic", "polar")

# Where packs are grouped on the app's Area packs screen: continent, then
# country (ADR-055). The app translates the names it knows (its
# places.dart and translation files); a key it doesn't know yet shows the
# English name from here, so a new country can be listed before the app
# learns its translation. Country keys are ISO 3166 two-letter codes in
# lower case, or a plain-English key for a group that isn't one country
# (Jersey and Guernsey are "channel_islands").
CONTINENTS = {
    "europe": "Europe",
    "north_america": "North America",
    "south_america": "South America",
    "africa": "Africa",
    "asia": "Asia",
    "oceania": "Oceania",
    "antarctica": "Antarctica",
}


def area(name, description, region, country, bounds, **options):
    return dict(name=name, description=description, region=region,
                country=country, bounds=tuple(bounds), **options)


def _read_grid():
    areas, packs, countries = {}, {}, {}
    with open(GRID_PACKS, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            packs[r["key"]] = dict(
                name=r["name"], description=r["description"],
                region=r["region"], country=r["country"],
                countries=(r.get("countries") or r["country"]).split(),
                kind=r.get("kind") or "area",
                batch=r["batch"],
                bounds=tuple(float(r[k]) for k in
                             ("west", "south", "east", "north")),
                squares=r["squares"].split(),
                est_kb=int(r["est_kb"]))
            countries[r["country"]] = (r["continent"], r["country_name"])
    # Every country, also those listed only inside another country's
    # pack (Uruguay in Argentina's).
    with open(GRID_COUNTRIES, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            countries[r["key"]] = (r["continent"], r["name"])
    with open(GRID, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            options = {}
            if r["tides"]:
                options["tides"] = r["tides"]
                if r["tides"] == "none":
                    options["tides_note"] = (
                        "The Baltic has almost no tide (a few centimetres), "
                        "so there are no tidal streams to include here.")
                    options["low_water_m"] = 0.5
            if r["currents"]:
                options["currents"] = r["currents"]
            areas[r["key"]] = area(
                r["name"], r["description"], r["region"], r["country"],
                [float(r[k]) for k in ("west", "south", "east", "north")],
                pack=r["pack"], batch=r["batch"], est_kb=int(r["est_kb"]),
                **options)
    return areas, packs, countries


AREAS, PACKS, COUNTRIES = _read_grid()


def place(key):
    """The listing fields that say where an area is grouped in the app."""
    country = AREAS[key]["country"]
    continent, country_name = COUNTRIES[country]
    return {"continent": continent, "continentName": CONTINENTS[continent],
            "country": country, "countryName": country_name}


def pack_place(key):
    """The same fields for a pack."""
    country = PACKS[key]["country"]
    continent, country_name = COUNTRIES[country]
    return {"continent": continent, "continentName": CONTINENTS[continent],
            "country": country, "countryName": country_name}


def expand(names):
    """Square keys for a list of names: square keys, pack keys, batch
    names or "all", in grid order, each once. Stops on an unknown name."""
    wanted = set()
    for name in names:
        if name == "all":
            wanted.update(AREAS)
        elif name in BATCHES:
            wanted.update(k for k, a in AREAS.items() if a["batch"] == name)
        elif name in PACKS:
            wanted.update(PACKS[name]["squares"])
        elif name in AREAS:
            wanted.add(name)
        else:
            raise SystemExit(f"unknown area, pack or batch: {name}")
    return [k for k in AREAS if k in wanted]


# ---------------------------------------------------------------- coverage

def overlaps(a, b):
    """Whether two (west, south, east, north) boxes overlap."""
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def inside(a, b):
    """Whether box [a] lies entirely inside box [b]."""
    return a[0] >= b[0] and a[1] >= b[1] and a[2] <= b[2] and a[3] <= b[3]


def depth_sources(key):
    """The depth source keys for an area, finest coverage first."""
    a = AREAS[key]
    if a.get("depths"):
        return list(a["depths"])
    import sys
    import os
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    "..", "chart_pack"))
    from depth_sources import SOURCES
    return [k for k, s in SOURCES.items() if s.covers(a["bounds"])]


def tide_source(key):
    """The tide source key for an area, or None for no tides."""
    a = AREAS[key]
    if a.get("tides") == "none":
        return None
    import sys
    import os
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    "..", "tide_pack"))
    from tide_sources import TIDE_SOURCES, best_for
    if a.get("tides"):
        return TIDE_SOURCES[a["tides"]].key
    s = best_for(a["bounds"])
    return s.key if s else None


def currents_source(key):
    """The tidal current station source for an area ("noaa"), or None."""
    return AREAS[key].get("currents")


def check():
    """Problems with the list: areas too big, bad bounds."""
    problems = []
    for k, a in AREAS.items():
        w, s, e, n = a["bounds"]
        if not (-180 <= w < e <= 180 and -85 <= s < n <= 85):
            problems.append(f"{k}: bounds must be west < east, south < north")
        if e - w > 3.01 or n - s > 1.01:
            problems.append(f"{k}: {e - w:.1f} x {n - s:.1f} degrees is too "
                            "big (a grid square is at most 3 x 1)")
        for f in ("name", "description", "region", "country"):
            if not a.get(f):
                problems.append(f"{k}: no {f}")
        if a.get("country") and a["country"] not in COUNTRIES:
            problems.append(f"{k}: country {a['country']!r} is not in "
                            "COUNTRIES")
    for c, (continent, name) in COUNTRIES.items():
        if continent not in CONTINENTS:
            problems.append(f"country {c}: continent {continent!r} is not "
                            "in CONTINENTS")
        if not name:
            problems.append(f"country {c}: no English name")
    for k in AREAS:
        if not k.replace("_", "").isalnum() or k != k.lower():
            problems.append(f"{k}: keys are lower case letters, digits and _")
        if AREAS[k].get("pack") not in PACKS:
            problems.append(f"{k}: pack {AREAS[k].get('pack')!r} is not in "
                            "grid_packs.csv")
    for p, info in PACKS.items():
        for k in info["squares"]:
            if k not in AREAS or AREAS[k]["pack"] != p:
                problems.append(f"pack {p}: square {k} doesn't name it")
        if info["country"] not in COUNTRIES:
            problems.append(f"pack {p}: unknown country")
        got = {AREAS[k]["country"] for k in info["squares"] if k in AREAS}
        if got != set(info["countries"]):
            problems.append(f"pack {p}: countries {info['countries']} but "
                            f"its squares are in {sorted(got)}")
    return problems


def main():
    import argparse
    ap = argparse.ArgumentParser(description="List the area squares.")
    ap.add_argument("--keys", action="store_true",
                    help="just the keys, space-separated (for scripts)")
    ap.add_argument("--json", action="store_true",
                    help="the keys as a JSON list")
    ap.add_argument("--only", default="all",
                    help="comma-separated squares, packs or batches")
    ap.add_argument("--packs", action="store_true",
                    help="list the packs instead")
    a = ap.parse_args()
    keys = expand([k.strip() for k in a.only.split(",") if k.strip()])
    if a.keys or a.json:
        import json
        print(json.dumps(keys) if a.json else " ".join(keys))
        return
    problems = check()
    if a.packs:
        for p, info in PACKS.items():
            print(f"{p:22} {info['batch']:8} {len(info['squares']):3} squares "
                  f"~{info['est_kb'] / 1024:5.1f} MB  {info['name']}")
    else:
        for k in keys:
            x = AREAS[k]
            print(f"{k:9} {x['pack']:22} {x['name'][:24]:24} "
                  f"depths: {','.join(depth_sources(k)):22} "
                  f"tides: {tide_source(k) or 'none'}")
    for p in problems:
        print("PROBLEM:", p)
    if problems:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
