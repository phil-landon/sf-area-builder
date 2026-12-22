"""Fill the gaps between the coast squares: add inland squares to the grid.

Plain English: make_grid.py keeps a square only when a coastline crosses
it, so the middle of England had no square and the map there fell back to
a much plainer one, in a block with hard edges. This adds the squares that
are mostly land and have no coast where the gap between coast squares is
at most --max-gap km across (east to west or north to south), and any
small gap that is closed in all round. The middle of a continent stays
plain: it is thousands of squares nobody sails near. So does Greenland's
ice.

Inland squares are built like any other (land, rivers, towns, places) but
have no depths and no tides: there is no sea in them.

Squares and packs already there keep their keys, so nothing people have
downloaded moves: an inland square joins the pack of the same country with
the most edge in common that has room (GROUP_KB), and those left over make
packs of their own ("Inland France: ..."), at most GROUP_KB each.

Usage (needs shapely, and the internet for Natural Earth):
  python3 area_pack/add_inland.py [--max-gap 1000] [--data DIR]
                                  [--sizes areas.json]

--sizes is the published list (saved from the bucket), so packs are put
together by the inland squares' real sizes. Without it a square keeps the
size it has in grid.csv, and a new one gets a guess from its neighbours.

It starts from the coast squares each time, so it can be run again: always
do so after make_grid.py, which writes the coast squares only.
"""

import argparse
import collections
import csv
import math
import os

import make_grid as mg

HERE = os.path.dirname(os.path.abspath(__file__))
MAX_GAP_KM = 1000
# A closed-in gap of this many squares or fewer is filled whatever its width.
SMALL_GAP = 40
# A square counts as inland when at least this much of it is land.
MIN_LAND = 0.5
# Countries left plain inland: Greenland is ice.
LEFT_OUT = {"gl"}
# Countries with no coast whose Natural Earth name reads oddly in a list.
NAMES = {"la": "Laos"}
# Rows looked at (Antarctica, south of them, is ice).
ROWS = range(-60, 84)
# Download size when no coast square is near to go by, KB.
INLAND_KB = 1200
# How far (degrees) to look for coast squares to guess a size from.
SIZE_REACH = 4
# The end of an inland pack's key: the coast pack of that name is "KEY".
INLAND = "inland"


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


# ------------------------------------------------------------- the gaps

def land_squares(have, countries):
    """The grid's squares that are mostly land and not in [have], as
    {key: (bounds, properties of the country with the most of it)}."""
    from shapely import prepare
    from shapely.geometry import box
    from shapely.strtree import STRtree
    shapes = [g for g, _ in countries]
    for g in shapes:
        prepare(g)
    tree = STRtree(shapes)
    out = {}
    for south in ROWS:
        w = mg.width_for(south)
        for k in range(round(360 / w)):
            west = -180 + k * w
            key = mg.square_key(west, south)
            if key in have:
                continue
            bb = box(west, south, west + w, south + 1)
            land = {int(i): (bb.area if shapes[i].contains(bb)
                             else shapes[i].intersection(bb).area)
                    for i in tree.query(bb, predicate="intersects")}
            if sum(land.values()) >= MIN_LAND * bb.area:
                most = max(sorted(land), key=land.get)
                out[key] = (bb.bounds, countries[most][1])
    return out


def _by_row(squares):
    """{south: {west: key}} of {key: bounds}."""
    rows = collections.defaultdict(dict)
    for key, b in squares.items():
        rows[round(b[1])][b[0]] = key
    return rows


def gap_widths(squares):
    """How wide the gap round each of [squares] ({key: bounds}, those with
    no coast) is, in km: the shorter of the ways across it, east to west
    and north to south."""
    rows = _by_row(squares)

    def at(south, lon):
        w = mg.width_for(south)
        return rows.get(south, {}).get(
            -180 + math.floor((lon + 180) / w) * w)

    out = {}
    for key, (west, south, east, _) in squares.items():
        south, w = round(south), east - west
        row, a, b = rows[south], west, west
        while a - w in row:
            a -= w
        while b + w in row:
            b += w
        across = (b - a + w) * 111.32 * math.cos(math.radians(south + .5))
        mid, lo, hi = (west + east) / 2, south, south
        while at(lo - 1, mid):
            lo -= 1
        while at(hi + 1, mid):
            hi += 1
        out[key] = min(across, (hi - lo + 1) * 110.57)
    return out


def touching(squares):
    """Pairs of keys of [squares] ({key: bounds}) that share an edge."""
    rows = _by_row(squares)
    pairs = []
    for south, row in rows.items():
        for west, key in row.items():
            b = squares[key]
            if b[2] in row:
                pairs.append((key, row[b[2]]))
            for w2, other in rows.get(south + 1, {}).items():
                if min(b[2], squares[other][2]) - max(west, w2) > 1e-6:
                    pairs.append((key, other))
    return pairs


def islands_of(keys, pairs):
    """[keys] in lists of those joined by [pairs]."""
    owner = {k: k for k in keys}

    def top(k):
        while owner[k] != k:
            owner[k] = owner[owner[k]]
            k = owner[k]
        return k

    for a, b in pairs:
        if a in owner and b in owner:
            owner[top(a)] = top(b)
    out = collections.defaultdict(list)
    for k in keys:
        out[top(k)].append(k)
    return list(out.values())


def choose_gaps(squares, max_gap=MAX_GAP_KM, small=SMALL_GAP):
    """The keys of [squares] ({key: bounds}) to fill: where the gap is at
    most [max_gap] km across, and what is then left closed in with [small]
    squares or fewer."""
    widths = gap_widths(squares)
    pairs = touching(squares)
    chosen = {k for k, km in widths.items() if km <= max_gap}
    left = [k for k in squares if k not in chosen]
    for part in islands_of(left, pairs):
        if len(part) <= small:
            chosen.update(part)
    return chosen


# ------------------------------------------------------------- the packs

def guess_kb(bounds, coast):
    """The download size to expect: the middle one of the coast squares
    near by ([coast], rows), as towns make most of it."""
    near = sorted(int(s["est_kb"]) for s in coast
                  if mg.box_gap(bounds, bounds_of(s)) <= SIZE_REACH)
    return near[len(near) // 2] if near else INLAND_KB


def give_sizes(new, before, path=None):
    """Gives the inland rows [new] the size they had in the grid [before],
    then the real one from the published list at [path], if any. Returns how
    many got a real size."""
    had = {s["key"]: int(s["est_kb"]) for s in before if s["tides"] == INLAND}
    for s in new:
        s["est_kb"] = had.get(s["key"], s["est_kb"])
    return mg.apply_sizes(new, path)


def choose_pack(bounds, country, squares, packs, kb):
    """The pack row an inland square joins: of [packs] of [country] with
    room for [kb], the one sharing the most edge with it, then the smallest;
    None when no pack touching it has room."""
    edge = collections.Counter()
    for s in squares:
        e = edge_length(bounds, bounds_of(s))
        if e > 0:
            edge[s["pack"]] += e
    room = [p for p in packs
            if country in p["countries"].split() and p["key"] in edge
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


def inland_packs(squares, country_name, continent):
    """Pack rows for one country's inland squares (rows, each with its
    "towns") that found no coast pack with room."""
    items = [dict(key=s["key"], bounds=bounds_of(s), est_kb=s["est_kb"],
                  row=s) for s in squares]
    index = {s["key"]: i for i, s in enumerate(items)}
    pairs = [(index[a], index[b]) for a, b in
             touching({s["key"]: s["bounds"] for s in items})]
    out = []
    for part in mg.fold_pieces(mg.group(items, pairs)):
        rows = [p["row"] for p in part]
        towns = list(dict.fromkeys(
            n for _, n, _ in sorted((t for r in rows for t in r["towns"]),
                                    reverse=True)))
        first = max(rows, key=lambda r: (r["est_kb"], r["key"]))
        country = rows[0]["country"]
        boxes = [p["bounds"] for p in part]
        bounds = (min(b[0] for b in boxes), min(b[1] for b in boxes),
                  max(b[2] for b in boxes), max(b[3] for b in boxes))
        key = f"{country}_{first['key']}_{INLAND}"
        for r in rows:
            r["pack"] = key
        out.append(dict(
            key=key,
            name=f"Inland {country_name}: "
                 + (mg.join_names(towns[:2]) if towns
                    else mg.corner(bounds_of(first))),
            description=f"Land from {mg.where(bounds)}" + (
                f", including {mg.join_names(towns[:6])}." if towns else "."),
            region=first["region"], country=country,
            country_name=country_name, countries=country, kind="area",
            continent=continent,
            batch=collections.Counter(
                r["batch"] for r in rows).most_common(1)[0][0],
            **dict(zip(("west", "south", "east", "north"),
                       (f"{v:g}" for v in bounds))),
            squares=" ".join(sorted(r["key"] for r in rows)),
            est_kb=sum(r["est_kb"] for r in rows)))
    return out


# -------------------------------------------------------------- the grid

def without_inland(squares, packs):
    """The rows as make_grid.py wrote them: an earlier run's inland
    squares taken out again."""
    inland = {s["key"]: s for s in squares if s["tides"] == INLAND}
    coast = [s for s in squares if s["key"] not in inland]
    kept = []
    for p in packs:
        keys = [k for k in p["squares"].split() if k not in inland]
        if not keys:
            continue
        if len(keys) != len(p["squares"].split()):
            boxes = [bounds_of(s) for s in coast if s["pack"] == p["key"]]
            old = bounds_of(p)
            new = (min(b[0] for b in boxes), min(b[1] for b in boxes),
                   max(b[2] for b in boxes), max(b[3] for b in boxes))
            p = dict(p, squares=" ".join(keys),
                     est_kb=sum(int(s["est_kb"]) for s in coast
                                if s["pack"] == p["key"]),
                     description=p["description"].replace(
                         mg.where(old), mg.where(new), 1))
            p.update(zip(("west", "south", "east", "north"),
                         (f"{v:g}" for v in new)))
        kept.append(p)
    return coast, kept


def rows_for(found, towns, coast, known):
    """grid.csv rows (with "towns") for the squares [found] ({key: (bounds,
    country's properties)})."""
    from shapely.geometry import box
    from shapely.strtree import STRtree
    tree = STRtree([g for g, _ in towns])
    rows = []
    for key, (b, props) in sorted(found.items()):
        country = mg.country_key(props)
        here = []
        for i in tree.query(box(*b), predicate="contains"):
            p = towns[i][1]
            if p.get("adm0_a3") != props.get("ADM0_A3"):
                continue        # a town over the border
            here.append((p.get("pop_max") or 0,
                         " ".join(p["name"].split()),
                         p.get("adm1name") or ""))
        here.sort(reverse=True)
        name = known.get(country, {}).get("name") or name_of(country, props)
        names = [n for _, n, _ in here[:5]]
        rows.append(dict(
            key=key, **dict(zip(("west", "south", "east", "north"),
                                (f"{v:g}" for v in b))),
            batch=mg.batch_of(b, country), country=country,
            name=names[0] if names else f"Inland {name}",
            description=f"Land from {mg.where(b)}" + (
                f", including {mg.join_names(names)}." if names else "."),
            region=(f"{name}: {here[0][2]}" if here and here[0][2]
                    else name),
            tides=INLAND, currents="", coast_km="0.0",
            est_kb=guess_kb(b, coast), towns=here, country_name=name,
            continent=known.get(country, {}).get("continent")
            or mg.continent_of(props, b[0])))
    return rows


def name_of(country, props):
    return NAMES.get(country) or mg.COUNTRY_NAMES.get(country) or props.get("NAME_LONG") \
        or props["NAME"]


def tell_apart(new, old):
    """Adds the corner to a name used twice in a country."""
    seen = collections.Counter((r["country"], r["name"]) for r in old + new)
    for r in new:
        if seen[(r["country"], r["name"])] > 1:
            r["name"] += f" ({mg.corner(bounds_of(r))})"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--max-gap", type=float, default=MAX_GAP_KM)
    ap.add_argument("--data", default=os.path.join(
        os.environ.get("TMPDIR", "/tmp"), "naturalearth"))
    ap.add_argument("--sizes", help="the published areas.json, for the "
                    "inland squares' real sizes")
    a = ap.parse_args()
    mg.fetch(a.data)
    square_fields, squares = read("grid.csv")
    pack_fields, packs = read("grid_packs.csv")
    country_fields, countries = read("grid_countries.csv")
    coast, packs = without_inland(squares, packs)
    # Countries with no coast (an earlier run's) come from Natural Earth.
    on_coast = {s["country"] for s in coast}
    known = {c["key"]: c for c in countries if c["key"] in on_coast}
    land = land_squares({s["key"] for s in coast},
                        mg.load(a.data, "ne_10m_admin_0_countries"))
    chosen = choose_gaps({k: b for k, (b, _) in land.items()}, a.max_gap)
    new = rows_for({k: land[k] for k in chosen
                    if mg.country_key(land[k][1]) not in LEFT_OUT},
                   mg.load(a.data, "ne_10m_populated_places_simple"),
                   coast, known)
    tell_apart(new, coast)
    print(f"{give_sizes(new, squares, a.sizes)} have their real size")
    # Join the coast packs with room, working inwards from the coast.
    placed, waiting, joined = list(coast), list(new), True
    while joined:
        joined = False
        for row in list(waiting):
            pack = choose_pack(bounds_of(row), row["country"], placed, packs,
                               row["est_kb"])
            if pack:
                join(row, pack)
                placed.append(row)
                waiting.remove(row)
                joined = True
    left = collections.defaultdict(list)
    for row in waiting:
        left[row["country"]].append(row)
    made = []
    for rows in left.values():
        made += inland_packs(rows, rows[0]["country_name"],
                             rows[0]["continent"])
    tell_apart(made, packs)
    for r in new:
        if r["country"] not in known:
            known[r["country"]] = dict(key=r["country"],
                                       name=r["country_name"],
                                       continent=r["continent"])
    for r in new:
        for k in ("towns", "country_name", "continent"):
            del r[k]
    save("grid.csv", square_fields,
         sorted(coast + new, key=lambda s: s["key"]))
    save("grid_packs.csv", pack_fields,
         sorted(packs + made, key=lambda p: p["key"]))
    save("grid_countries.csv", country_fields,
         sorted(known.values(), key=lambda c: c["key"]))
    print(f"{len(new)} inland squares, about "
          f"{sum(r['est_kb'] for r in new) / 1048576:.1f} GB: "
          f"{len(new) - len(waiting)} joined coast packs, {len(waiting)} in "
          f"{len(made)} packs of their own")


if __name__ == "__main__":
    main()
