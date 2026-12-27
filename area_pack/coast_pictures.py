"""Pictures of the world's coasts with their heights, for drawing a trip in 3D.

Plain English: an app can show a sailing trip from over the water, with the
real land behind it. It fetches the pieces of coast near the trip:

  near  a quarter of a degree each way, for the coast squares in grid.csv,
        1,500 rows of picture (about 18 m each);
  far   a whole degree, for the coast squares and those beside them, 1,000
        rows (about 110 m each).

Each piece is one file: two 32-bit numbers with the lengths of the picture and
of the heights, the picture (WebP, north up, the open sea see-through, pale
over the first of the water), then the heights, gzipped: 300 by 300
little-endian 16-bit numbers in quarter metres from the north-west corner, the
sea 0, each the difference from the one before it in its row. Last, in the far
ones, the names of towns, headlands, islands and bays, as JSON: [[name,
latitude, longitude, kind, rank], ...] (see "Names" below).

They are made from (all free to use and change, with their credit lines):
  * ESA WorldCover's Sentinel-2 yearly picture of 2021, 10 m, CC BY 4.0:
    https://registry.opendata.aws/esa-worldcover-vito-composites/
  * ESA WorldCover's land cover of 2021, for what is water, CC BY 4.0:
    https://registry.opendata.aws/esa-worldcover-vito/
  * the Copernicus elevation model, 30 m (90 m where a country's 30 m is
    held back): https://registry.opendata.aws/copernicus-dem/
  * names from OpenStreetMap, by way of Overture Maps, ODbL:
    https://docs.overturemaps.org/attribution/

In the bucket: coast/<VERSION>/near/<south>_<west>.coast, counted in quarter
degrees, coast/<VERSION>/far/<south>_<west>.coast in whole degrees, and
coast/list.json: which there are ("near": for each whole degree, 16 bits in
hex, the first the south-west one, then eastwards, then north) and "none", the
squares of land with no picture (Antarctica).

A piece never changes: change VERSION when the way they are made does.

Usage (the coast-pictures.yml workflow runs these):
  python3 coast_pictures.py plan JOBS             the squares, in JOBS groups
  python3 coast_pictures.py build OUT "50_-2 ..."  makes those squares
  python3 coast_pictures.py list OUT LIVE RESULTS...
      makes list.json from what each job made, keeping from LIVE, the list
      published before (it may be missing), the squares no job finished
"""

import concurrent.futures
import csv
import gzip
import io
import json
import math
import os
import struct
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.request

import numpy as np

VERSION = "v1"
HEIGHTS = 300
KINDS = {"near": (0.25, 1500, 72), "far": (1.0, 1000, 75)}  # degrees, rows, quality
HERE = os.path.dirname(os.path.abspath(__file__))
PICTURE = ("https://esa-worldcover-s2.s3.eu-central-1.amazonaws.com/rgbnir/"
           "2021/{n3}/ESA_WorldCover_10m_2021_v200_{n}_S2RGBNIR.tif")
COVER = ("https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/"
         "ESA_WorldCover_10m_2021_v200_{n}_Map.tif")
OVERTURE = "overturemaps-us-west-2/release/2026-12-16.0/"
DEM = "https://copernicus-dem-{m}m.s3.amazonaws.com/{d}/{d}.tif"
CREDITS = [
    "ESA WorldCover project 2021. Contains modified Copernicus Sentinel data "
    "(2021) processed by ESA WorldCover consortium. CC BY 4.0. Changed.",
    "Heights produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and "
    "© Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by "
    "the European Union and ESA; all rights reserved.",
    "The organisations in charge of the Copernicus programme by law or by "
    "delegation do not incur any liability for any use of the Copernicus "
    "WorldDEM-30.",
    "Names © OpenStreetMap contributors, Open Database Licence (ODbL), via "
    "Overture Maps.",
]


# Which squares.

def wrap(lon):
    return (lon + 180) % 360 - 180


def coast_squares(path=os.path.join(HERE, "grid.csv")):
    """The whole degrees with coast, as (south, west)."""
    with open(path, encoding="utf-8") as f:
        return sorted({(math.floor(float(r["south"])),
                        math.floor(float(r["west"])))
                       for r in csv.DictReader(f)})


def squares(coast):
    """{square: whether it has near pieces}: the coast and what is beside it."""
    out = {}
    for s, w in coast:
        for ds in (-1, 0, 1):
            for dw in (-1, 0, 1):
                if -90 <= s + ds < 90:
                    out.setdefault((s + ds, wrap(w + dw)), False)
    for q in coast:
        out[q] = True
    return out


def plan(jobs):
    """The squares in JOBS groups of about the same work. Neighbours are
    kept apart, so that no group is all desert or all fjords."""
    every = squares(coast_squares())
    near = sorted(q for q, n in every.items() if n)
    far = sorted(q for q, n in every.items() if not n)
    return [" ".join("%d_%d" % q for q in near[i::jobs] + far[i::jobs])
            for i in range(jobs)]


# Reading.

def tile(la, lo):
    return "%s%02d%s%03d" % ("N" if la >= 0 else "S", abs(la),
                             "E" if lo >= 0 else "W", abs(lo))


def there(url, tries=5):
    """Whether URL exists. A server that doesn't answer is not a no."""
    for i in range(tries):
        try:
            with urllib.request.urlopen(
                    urllib.request.Request(url, method="HEAD"), timeout=60):
                return True
        except urllib.error.HTTPError as e:
            if e.code in (403, 404):
                return False
        except OSError:
            pass
        time.sleep(5 * 2 ** i)
    raise OSError("no answer from " + url)


def sources(la, lo):
    """(picture, cover, heights) for a whole degree, None for each it lacks."""
    n = tile(la, lo)
    picture = PICTURE.format(n3=n[:3], n=n)
    cover = COVER.format(n=tile(math.floor(la / 3) * 3, math.floor(lo / 3) * 3))
    dem = None
    for m, arc in ((30, 10), (90, 30)):
        d = "Copernicus_DSM_COG_%d_%s_00_%s_00_DEM" % (arc, n[:3], n[3:])
        url = DEM.format(m=m, d=d)
        if there(url):
            dem = url
            break
    return (picture if there(picture) else None,
            cover if there(cover) else None, dem)


def read(url, box, shape, how, bands=1, tries=5):
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.windows import from_bounds
    for i in range(tries):
        try:
            with rasterio.open(url) as r:
                return r.read(bands, window=from_bounds(*box, r.transform),
                              out_shape=shape, resampling=Resampling[how])
        except rasterio.errors.RasterioIOError:
            if i == tries - 1:
                raise
            time.sleep(5 * 2 ** i)


# Names.

# Whole names of what a boat passes: (kind, rank). The rank says how far off
# it is worth reading: 1 a city, 4 a hamlet or a rock.
TOWN, HEAD, ISLAND, BAY = "t", "h", "i", "b"
TOWNS = {"city": 1, "town": 2, "village": 3, "hamlet": 4}
MOST_NAMES = 250
# One square's names at a time: several at once can stop for good.
READING = threading.Lock()


def latin(names):
    """The name as it is written there; where that isn't in Latin letters,
    the English one if there is one."""
    names = names or {}
    own = names.get("primary") or ""
    if any("LATIN" in unicodedata.name(ch, "") for ch in own):
        return own
    return dict(names.get("common") or []).get("en") or own


def name_of(theme, cls, across, people=None, known=False):
    """(kind, rank) of a named thing ACROSS metres from side to side, or None
    where it isn't worth a name in the picture. KNOWN: Wikidata has it."""
    if theme == "division":
        if cls not in TOWNS:
            return None
        if people:
            return TOWN, (1 if people > 50000 else 2 if people > 4000
                          else max(3, TOWNS[cls]))
        # Some countries call every bay a city.
        return TOWN, 3 if cls == "city" else TOWNS[cls]
    if theme == "land":
        if cls in ("island", "islet", "archipelago"):
            # A whole country is not a place to pass.
            if across > 150000:
                return None
            return ISLAND, 2 if across > 8000 else 3 if across > 1000 else 4
        if cls == "peninsula":
            return HEAD, 3
        # A headland is often there as its cliff, long or only a point; the
        # short ones are climbs.
        if cls == "cliff" and (known or across > 700):
            return HEAD, 3
        return (HEAD, 4) if cls == "cliff" and across < 5 else None
    if cls == "cape":
        return HEAD, 3
    if cls in ("bay", "sound", "strait", "fjord") and across < 150000:
        return BAY, 2 if across > 8000 else 3 if across > 1500 else 4
    return None


def pick_names(found):
    """The most worth reading of FOUND, (name, lat, lon, kind, rank, across),
    each once, as the file has them."""
    out, seen = [], []
    for name, la, lo, kind, rank, across in sorted(
            found, key=lambda f: (f[4], -f[5], f[0])):
        # The same thing drawn in several bits.
        if any(n == name and abs(a - la) < 0.03 and abs(o - lo) < 0.05
               for n, a, o in seen):
            continue
        seen.append((name, la, lo))
        out.append([name, round(la, 4), round(lo, 4), kind, rank])
        if len(out) == MOST_NAMES:
            break
    return out


def by_the_sea(found, off):
    """Those of FOUND that a boat could pass: near the sea, or a town further
    in. OFF is a grid of metres to the sea over the whole degree."""
    rows, cols = off.shape
    for f in found:
        la, lo, kind, rank = f[1:5]
        away = off[int((1 - la % 1) * rows) % rows, int(lo % 1 * cols)]
        if away < (3000 if kind == TOWN else 1000) or rank == 1 \
                or rank == 2 and away < 15000:
            yield f


def read_names(la, lo, tries=5):
    """The names in a whole degree, from OpenStreetMap by way of Overture."""
    import pyarrow.compute as pc
    import pyarrow.dataset as ds
    from pyarrow import fs
    from shapely import wkb
    s3 = fs.S3FileSystem(anonymous=True, region="us-west-2")
    wanted = {
        "land": ("base", ["island", "islet", "archipelago", "peninsula",
                          "cliff"]),
        "water": ("base", ["cape", "bay", "sound", "strait", "fjord"]),
        "division": ("divisions", list(TOWNS))}
    found = []
    for kind, (theme, classes) in wanted.items():
        for i in range(tries):
            try:
                rows = ds.dataset(
                    OVERTURE + "theme=%s/type=%s/" % (theme, kind),
                    filesystem=s3, format="parquet").to_table(
                        columns=["class", "names", "geometry", "bbox"]
                        + ["population" if kind == "division" else "wikidata"],
                        filter=(pc.field("bbox", "xmin") < lo + 1)
                        & (pc.field("bbox", "xmax") >= lo)
                        & (pc.field("bbox", "ymin") < la + 1)
                        & (pc.field("bbox", "ymax") >= la)
                        & pc.field("class").isin(classes)).to_pylist()
                break
            except OSError:
                if i == tries - 1:
                    raise
                time.sleep(5 * 2 ** i)
        # A cliff is drawn in many bits: how long are they together?
        cliffs = {}
        for r in rows:
            r["name"], b = latin(r["names"]), r["bbox"]
            r["across"] = 111195 * max(
                b["ymax"] - b["ymin"],
                (b["xmax"] - b["xmin"]) * math.cos(math.radians(la + 0.5)))
            if r["class"] == "cliff":
                cliffs[r["name"]] = cliffs.get(r["name"], 0) + r["across"]
        for r in rows:
            name, across = r["name"], cliffs.get(r["name"], r["across"])
            what = name and name_of(kind, r["class"], across,
                                   r.get("population"),
                                   bool(r.get("wikidata")))
            if not what:
                continue
            p = wkb.loads(r["geometry"]).representative_point()
            if la <= p.y < la + 1 and lo <= p.x < lo + 1:
                found.append((name, p.y, p.x, *what, across))
    return found


# Drawing.

def is_sea(cover, heights):
    """The sea and what opens on to it, not a lake up a hill."""
    from scipy import ndimage as nd
    water = (cover == 80) | (cover == 0)
    lab, n = nd.label(water)
    if not n:
        return water
    each = range(1, n + 1)
    big = nd.sum(water, lab, each) > 400
    low = nd.median(heights, lab, each) < 3
    return np.r_[False, big & low][lab]


def draw(rgb, sea, heights, metres):
    """The picture (rows, columns, RGBA) from the satellite's RGB, with the
    hills lit from the north west and pale water along the shore."""
    from scipy import ndimage as nd
    empty = rgb.max(0) == 0
    # Dark woods and bright sand both keep their detail.
    x = 1 - np.exp(-np.clip(rgb, 0, None) / 1150.0)
    x = np.clip(x, 0, 1) ** 0.72
    grey = x.mean(0, keepdims=True)
    x = np.clip(grey + (x - grey) * 1.3, 0, 1)
    smooth = nd.gaussian_filter(heights, 1.2)
    gy, gx = np.gradient(smooth, metres)
    normal = np.stack([-gx * 2.4, gy * 2.4, np.ones_like(gx)])
    normal /= np.linalg.norm(normal, axis=0)
    sun = np.array([-0.62, 0.38, 0.68])
    sun /= np.linalg.norm(sun)
    lit = (normal * sun[:, None, None]).sum(0) / sun[2]
    warm = np.array([1.05, 1.0, 0.93])[:, None, None]
    x = np.clip(x * (0.35 + 0.65 * np.clip(lit, 0.55, 1.35)) * warm, 0, 1)
    land = 1 - nd.gaussian_filter(sea.astype("f4"), 0.8)
    # The land's colour carried out under the shore, so its edge isn't dark.
    gap = sea | empty
    if gap.any() and not gap.all():
        i = nd.distance_transform_edt(gap, return_distances=False,
                                      return_indices=True)
        x = x[:, i[0], i[1]]
    if sea.all():
        out = np.full(sea.shape, 1e6)
    else:
        out = nd.distance_transform_edt(sea) * metres
    pale = np.exp(-out / 130) * sea * 0.62
    foam = np.exp(-((out - 14) / 12) ** 2) * sea
    water = np.array([0.42, 0.70, 0.68])[:, None, None] * (1 - foam) + foam * 0.97
    thick = np.clip(pale * (1 - foam) + foam * 0.75, 0, 1)
    alpha = land + (1 - land) * thick
    colour = (x * land + water * thick * (1 - land)) / np.maximum(alpha, 1e-4)
    return (np.r_[np.clip(colour, 0, 1), alpha[None]] * 255
            ).astype("u1").transpose(1, 2, 0)


def pack(picture, heights, sea, quality, names=()):
    """One piece as a file: how long the picture and the heights are, those
    two, and the names."""
    from PIL import Image
    from scipy import ndimage as nd
    low = np.where(sea, 0, np.maximum(heights, 0.5))
    h = nd.zoom(nd.uniform_filter(low, low.shape[0] // HEIGHTS),
                (HEIGHTS / low.shape[0], HEIGHTS / low.shape[1]), order=1)
    q = np.clip(np.round(h * 4), 0, 32000).astype("<i2")
    steps = np.diff(q, axis=1, prepend=0).astype("<i2").tobytes()
    b = io.BytesIO()
    Image.fromarray(picture).save(b, "WEBP", quality=quality, alpha_quality=80,
                                  method=5)
    high = gzip.compress(steps, 9, mtime=0)
    return (struct.pack("<II", len(b.getvalue()), len(high)) + b.getvalue()
            + high + json.dumps(list(names), ensure_ascii=False,
                                separators=(",", ":")).encode())


def piece(kind, south, west, urls):
    """The file for one piece, None where it is all sea, or "none" where
    there is land but no picture of it."""
    from scipy import ndimage as nd
    picture, cover, dem = urls
    if dem is None:
        return None
    step, rows, quality = KINDS[kind]
    box = (west * step, south * step, (west + 1) * step, (south + 1) * step)
    across = math.cos(math.radians((south + 0.5) * step))
    cols = max(100, int(round(rows * across / 50)) * 50)
    heights = nd.zoom(read(dem, box, (rows // 2, cols // 2), "average")
                      .astype("f4"), (2, 2), order=1)
    if cover is None:
        sea = heights <= 0
    else:
        sea = is_sea(read(cover, box, (rows, cols), "nearest"), heights)
    if sea.mean() > 0.9998:
        return None
    if picture is None:
        return "none"
    rgb = read(picture, box, (3, rows, cols), "average", (1, 2, 3)).astype("f4")
    if ((rgb.max(0) == 0) & ~sea).sum() > 0.4 * (~sea).sum():
        return "none"
    metres = step * 111195 / rows
    names = ()
    if kind == "far":
        off = (nd.distance_transform_edt(~sea) * metres if sea.any()
               else np.full(sea.shape, np.inf))
        with READING:
            found = read_names(south, west)
        names = pick_names(by_the_sea(found, off))
    return pack(draw(rgb, sea, heights, metres), heights, sea, quality, names)


# Making and listing them.

def build(out, names, near, done=()):
    """Makes the squares NAMES ("50_-2") into OUT, but those in DONE. Returns
    what each has, for make_list."""
    os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
    os.environ.setdefault("GDAL_HTTP_MULTIRANGE", "YES")
    os.environ.setdefault("GDAL_CACHEMAX", "256")
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    done, made = set(done), {"seen": list(names), "far": [], "near": {},
                              "none": []}

    def one(job):
        kind, s, w, urls = job
        path = "%s/%d_%d.coast" % (kind, s, w)
        if path in done:
            return job, True
        data = piece(kind, s, w, urls)
        if isinstance(data, bytes):
            os.makedirs(os.path.join(out, kind), exist_ok=True)
            with open(os.path.join(out, path), "wb") as f:
                f.write(data)
            return job, True
        return job, data

    jobs = []
    for name in names:
        s, w = map(int, name.split("_"))
        urls = sources(s, w)
        jobs.append(("far", s, w, urls))
        if (s, w) in near:
            jobs += [("near", s * 4 + j, w * 4 + i, urls)
                     for j in range(4) for i in range(4)]
            made["near"][name] = 0
    with concurrent.futures.ThreadPoolExecutor(os.cpu_count() or 2) as pool:
        for (kind, s, w, _), got in pool.map(one, jobs):
            q = (s, w) if kind == "far" else (s // 4, w // 4)
            name = "%d_%d" % q
            if got == "none" and name not in made["none"]:
                made["none"].append(name)
            if got is not True:
                continue
            if kind == "far":
                made["far"].append(name)
            else:
                made["near"][name] |= 1 << ((s % 4) * 4 + w % 4)
    return made


def make_list(results, live=None):
    """list.json from what each job made. A square that no job finished keeps
    what the LIVE list says of it; failing that it counts as having no
    picture, so that its land is never taken for open sea."""
    seen, far, near, none = set(), set(), {}, set()
    for r in results:
        seen.update(r["seen"])
        far.update(r["far"])
        near.update(r["near"])
        none.update(r["none"])
    missing = {"%d_%d" % q for q in squares(coast_squares())} - seen
    if live and live.get("version") == VERSION:
        far |= missing & set(live["far"])
        none |= missing & set(live["none"])
        near.update({k: int(v, 16) for k, v in live["near"].items()
                     if k in missing})
    else:
        none |= missing
    return {"version": VERSION, "credits": CREDITS, "far": sorted(far),
            "near": {k: "%04x" % v for k, v in sorted(near.items()) if v},
            "none": sorted(none)}


def main():
    cmd = sys.argv[1]
    if cmd == "plan":
        print(json.dumps(plan(int(sys.argv[2]))))
    elif cmd == "build":
        out, names = sys.argv[2], sys.argv[3].split()
        done = [line.strip() for line in sys.stdin] if "--done" in sys.argv else []
        made = build(out, names, set(coast_squares()), done)
        with open(os.path.join(out, "made.json"), "w") as f:
            json.dump(made, f)
        print("%d far, %d squares near, %d without a picture"
              % (len(made["far"]), len(made["near"]), len(made["none"])))
    elif cmd == "list":
        results, live = [], None
        if os.path.exists(sys.argv[3]):
            with open(sys.argv[3], encoding="utf-8") as f:
                live = json.load(f)
        for path in sys.argv[4:]:
            with open(path) as f:
                results.append(json.load(f))
        with open(sys.argv[2], "w", encoding="utf-8") as f:
            json.dump(make_list(results, live), f, separators=(",", ":"))


if __name__ == "__main__":
    main()
