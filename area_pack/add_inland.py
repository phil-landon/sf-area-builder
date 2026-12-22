"""Add a country's inland squares to the grid and to the packs around them.

Plain English: make_grid.py keeps a square only when a coastline crosses
it, so the middle of England had no square and the map there fell back to
a much plainer one, in a block with hard edges. This adds the squares of a
country that are mostly land and have no coast. They are built like any
other (the land, rivers, towns and places are what shows) but have no
tides: there is no sea in them.

Squares and packs already there keep their keys, so nothing people have
downloaded changes: each inland square joins the pack of the same country
with the most edge in common that has room (GROUP_KB). When none has, it
stops and says so.

Usage (needs shapely, and the internet for Natural Earth):
  python3 area_pack/add_inland.py gb [es ...] [--data DIR]

Run it again after make_grid.py, which writes the coast squares only.
"""

import argparse
import csv
import math
import os

import make_grid as mg

HERE = os.path.dirname(os.path.abspath(__file__))
# Download size of a square with no size yet, KB: the map of a square that
# is nearly all land, measured on the published ones in Europe (2026-12-22).
INLAND_KB = 1200
# A square counts as the country's when it is at least this much land.
MIN_LAND = 0.5


def read(name):
    with open(os.path.join(HERE, name), newline="", encoding="utf-8") as f:
        r = csv.DictReader(f)
        return r.fieldnames, list(r)


def save(name, fields, rows):
    with open(os.path.join(HERE, name), "w", newline="",
              encoding="utf-8") as f:
        w = csv.DictWriter(f, fields, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def bounds_of(row):
    return tuple(float(row[k]) for k in ("west", "south", "east", "north"))


def edge_length(a, b):
    """Length in degrees of the edge two boxes share, 0 for none."""
    e = mg.shared_edge(a, b)
    return math.dist(*e) if e else 0.0


def choose_pack(bounds, country, squares, packs, kb):
    """The pack row an inland square joins: of [packs] of [country] with
    room for [kb], the one sharing the most edge with it, then the smallest;
    None when no pack touching it has room."""
    edge = {}
    for s in squares:
        e = edge_length(bounds, bounds_of(s))
        if e > 0:
            edge[s["pack"]] = edge.get(s["pack"], 0) + e
    room = [p for p in packs
            if p["country"] == country and p["key"] in edge
            and int(p["est_kb"]) + kb <= mg.GROUP_KB]
    return min(room, key=lambda p: (-edge[p["key"]], int(p["est_kb"]),
                                    p["key"]), default=None)


def join(square, pack):
    """Puts the square row in the pack row."""
    square["pack"] = pack["key"]
    pack["squares"] = " ".join(sorted([*pack["squares"].split(),
                                       square["key"]]))
    pack["est_kb"] = int(pack["est_kb"]) + int(square["est_kb"])
    old, b = bounds_of(pack), bounds_of(square)
    new = (min(old[0], b[0]), min(old[1], b[1]),
           max(old[2], b[2]), max(old[3], b[3]))
    pack.update(zip(("west", "south", "east", "north"),
                    (f"{v:g}" for v in new)))
    pack["description"] = pack["description"].replace(mg.where(old),
                                                      mg.where(new), 1)


def find(country, have, data_dir):
    """Rows for [country]'s squares that are not in [have] (square keys)."""
    from shapely.geometry import box
    outline = [(g, p) for g, p in mg.load(data_dir, "ne_10m_admin_0_countries")
               if mg.country_key(p) == country]
    if not outline:
        raise SystemExit(f"unknown country: {country}")
    everyone = [g for g, _ in mg.load(data_dir, "ne_10m_admin_0_countries")]
    towns = mg.load(data_dir, "ne_10m_populated_places_simple")
    rows = []
    south = min(g.bounds[1] for g, _ in outline)
    north = max(g.bounds[3] for g, _ in outline)
    for lat0 in range(math.floor(south), math.ceil(north)):
        w = mg.width_for(lat0)
        for k in range(round(360 / w)):
            west = -180 + k * w
            key = mg.square_key(west, lat0)
            bb = box(west, lat0, west + w, lat0 + 1)
            if key in have or not any(g.intersects(bb) for g, _ in outline):
                continue
            mine = sum(g.intersection(bb).area for g, _ in outline)
            each = [g.intersection(bb).area for g in everyone
                    if g.intersects(bb)]
            if sum(each) < MIN_LAND * bb.area or mine < max(each):
                continue
            found = sorted(((p.get("pop_max") or 0, p["name"],
                             p.get("adm1name") or "")
                            for g, p in towns if bb.contains(g)),
                           reverse=True)
            rows.append(dict(
                key=key, west=f"{west:g}", south=f"{lat0:g}",
                east=f"{west + w:g}", north=f"{lat0 + 1:g}",
                batch=mg.batch_of(bb.bounds, country), country=country,
                towns=found, country_name=mg.COUNTRY_NAMES.get(country)
                or outline[0][1].get("NAME_LONG")))
    return rows


def describe(row):
    """Fills in a found square's words and the other columns."""
    towns = row.pop("towns")
    country = row.pop("country_name")
    names = [n for _, n, _ in towns[:5]]
    b = bounds_of(row)
    row["name"] = names[0] if names else f"Inland {country} ({mg.corner(b)})"
    row["description"] = (f"Land from {mg.where(b)}" + (
        f", including {mg.join_names(names)}." if names else "."))
    row["region"] = (f"{country}: {towns[0][2]}" if towns and towns[0][2]
                     else country)
    row.update(tides="inland", currents="", coast_km="0.0",
               est_kb=INLAND_KB)
    return row


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("countries", nargs="+")
    ap.add_argument("--data", default=os.path.join(
        os.environ.get("TMPDIR", "/tmp"), "naturalearth"))
    a = ap.parse_args()
    mg.fetch(a.data)
    square_fields, squares = read("grid.csv")
    pack_fields, packs = read("grid_packs.csv")
    for country in a.countries:
        for row in find(country, {s["key"] for s in squares}, a.data):
            describe(row)
            if any(s["country"] == country and s["name"] == row["name"]
                   for s in squares):
                row["name"] += f" ({mg.corner(bounds_of(row))})"
            pack = choose_pack(bounds_of(row), country, squares, packs,
                               INLAND_KB)
            if pack is None:
                raise SystemExit(f"{row['key']}: no pack of {country} next to "
                                 "it has room; nothing was written")
            join(row, pack)
            squares.append(row)
            print(f"{row['key']} {row['name']}: joins {pack['key']}")
    save("grid.csv", square_fields, sorted(squares, key=lambda s: s["key"]))
    save("grid_packs.csv", pack_fields, packs)


if __name__ == "__main__":
    main()
