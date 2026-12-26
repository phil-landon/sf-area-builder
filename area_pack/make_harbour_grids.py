"""Makes harbour_grids.json, the list of finer surveys harbour_depths.py can
use outside the US (BlueTopo has its own index).

Plain English: each line of the list is one file of depths: whose it is,
where it is, the box it covers, how to read it, and what its heights are
measured from. Only files within about a kilometre of a marina, harbour or
anchorage are listed. Run it by hand when a source has published more:

  python3 area_pack/make_harbour_grids.py PLACES.json [--only emodnet_hr]

PLACES.json is a list of {"lon", "lat"} of the places in the live packs.
Needs what requirements.txt has. It takes a few minutes and downloads only
the start of each file.

What is left out, and why:
  * EMODnet's grids coarser than 1/64 of a minute (about 29 m): little finer
    than the chart's own squares; and those whose record doesn't say what the
    depths are measured from, or gives no CC BY 4.0 licence;
  * grids that read upside down or far from the European model
    (looks_right).
"""

import argparse
import concurrent.futures
import html
import io
import json
import os
import re
import sys
import urllib.request
import zipfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "chart_pack"))

import harbour_grids  # noqa: E402
import litto3d  # noqa: E402

OUT = harbour_grids.LIST
NEAR = 0.012        # degrees, about a kilometre and a bit
EMODNET = ("https://ows.emodnet-bathymetry.eu/wfs?service=WFS&version=2.0.0"
           "&request=GetFeature&typeNames=emodnet:hr_bathymetry_area"
           "&outputFormat=application/json")
FINEST_WANTED = 64      # squares to a minute of arc
# Grids of the British Geological Survey: their surveys come partly from the
# UK Hydrographic Office, whose own licence is not settled.
SKIP_OWNERS = {42}  # (see SKIP_BY too)
SKIP_BY = ("OceanWise",)
# Worked out from satellite pictures, not measured by a survey.
ESTIMATED = re.compile(r"^IB_")
ESTIMATED_BY = ("EOMAP",)
# Both Australian states' files, in the national library of ocean data. Their
# height datum is within about 0.1 m of mean sea level, and their squares hold
# an average and not the least depth: the rest is for that.
IMOS = "https://imos-data.s3.ap-southeast-2.amazonaws.com/"
NSW = "NSW-OEH/LIDAR-LADS/2018/"
VICTORIA = "Deakin_University/bathymetry/Victorian-coast_Bathy_10m_cog.tif"
AHD_EXTRA = 0.4
RWS = "https://downloads.rijkswaterstaatdata.nl/bodemhoogte_1mtr/"
# The low water to take off depths below NAP (about mean sea level), for
# water behind dams and locks, where the sea's tide doesn't come. The winter
# levels are 0.2 to 0.4 m below NAP on the big lakes and the North Sea Canal,
# to 0.9 m on the northern canals; the rest is for wind and margin.
STILL_WATER = {"MN_noord_NAP": 0.7, "MN_zuid_NAP": 0.7, "WNN_n_NAP": 0.7,
               "NN_lemmer_delfzijl_NAP": 1.3}
# France's groups of packages, the grid each is on, and how much more to take
# off. The mainland's height datum is below mean sea level, so nothing; the
# islands' are within a few tenths of a metre of it. Left out: two groups
# with no 1 m grids (L3D_MAR_LR_2011, L3D_MAR_PNMI_2012), and the uninhabited
# Eparses islands.
LITTO3D = [(group + "_PACK_DL", crs, extra) for group, crs, extra in (
    ("LITTO3D_BZH_2018_2021", "EPSG:2154", 0),
    ("LITTO3D_FINISTR_2014", "EPSG:2154", 0),
    ("LITTO3D_NAQ_2020_2022", "EPSG:2154", 0),
    ("LITTO3D_PACA_2015", "EPSG:2154", 0),
    ("LITTO3D_LR_2009", "EPSG:2154", 0),
    ("L3D_MAR_CORSE_2017_2018", "EPSG:2154", 0),
    ("L3D_MAR_NHDF_2016_2018", "EPSG:2154", 0),
    ("L3D_MAR_LR_2014_2015", "EPSG:2154", 0),
    ("L3D_MAR_MORBIHAN_2015", "EPSG:2154", 0),
    ("L3D_LIDAR_RANCE_2019", "EPSG:2154", 0),
    ("LITTO3D_GUAD_2016", "EPSG:32620", 0.4),
    ("LITTO3D_MART_2016", "EPSG:32620", 0.4),
    ("LITTO3D_STMARTIN_2019", "EPSG:5490", 0.4),
    ("LITTO3D_STBARTHELEMY_2019", "EPSG:5490", 0.4),
    ("LITTO3D_REUNION_2016", "EPSG:2975", 0.4),
    ("LITTO3D_MAYOT_2012", "EPSG:4471", 0.4),
    ("LITTO3D_SPM_2023", "EPSG:4467", 0.4),
    ("L3D_LIDAR_POLYNESIE_BOR_2015", "EPSG:3297", 0.4),
    ("L3D_LIDAR_POLYNESIE_MOO_2015", "EPSG:3297", 0.4),
    ("L3D_LIDAR_POLYNESIE_TAHITI_2015", "EPSG:3297", 0.4),
    ("L3D_LIDAR_POLYNESIE_TAHARUU_2015", "EPSG:3297", 0.4))]
LINZ = "https://nz-coastal.s3.ap-southeast-2.amazonaws.com/"
LINZ_WHOLE = "new-zealand/new-zealand/dem_1m/2193/"
# New Zealand's height datum is up to 0.4 m above the old local mean sea
# levels, so that much more is taken off.
LINZ_EXTRA = 0.4


def get(url, tries=4):
    for n in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=90) as r:
                return r.read()
        except OSError:
            if n == tries - 1:
                raise


def near(box, lon, lat):
    w, s, e, n = box
    return bool(((lon > w - NEAR) & (lon < e + NEAR)
                 & (lat > s - NEAR) & (lat < n + NEAR)).any())


def record(xml):
    """What a grid's record says: {owner, first, last, datum}, or None when
    it can't be used."""
    if "Creative Commons Attribution 4.0" not in xml:
        return None
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", xml))
    if re.search(r"Lowest Astronomical Tide", text):
        drop = 0.0
    elif re.search(r"mean sea level", text, re.I):
        drop = "tide"
    else:
        return None
    owner = re.search(r"<gmd:organisationName[^>]*>\s*<gco:CharacterString"
                      r"[^>]*>([^<]+)", xml)
    years = re.findall(r"<gml:endPosition[^>]*>\s*(\d{4})", xml)
    return {"owner": html.unescape(owner.group(1)).strip() if owner else None,
            "year": int(max(years)) if years else None, "drop": drop}


def looks_right(grid, bounds):
    """Whether a grid agrees with the European model where both have water:
    the right way up, and not metres out."""
    from depth_sources import SOURCES
    from rasterio.transform import from_bounds
    w, s, e, n = bounds
    g = SOURCES["emodnet"].fetch(w, s, e, n)
    rows, cols = g.depth.shape
    d, _ = grid.onto(
        from_bounds(g.west, g.south, g.east, g.north, cols, rows),
        (rows, cols), "EPSG:4326", (g.west, g.south, g.east, g.north))
    both = np.isfinite(d) & np.isfinite(g.depth) & (g.depth > 1)
    if both.sum() < 20:
        return None
    a, b = d[both], g.depth[both]
    return bool((a > 0).mean() > 0.6
                and abs(np.median(a - b)) < max(3, 0.3 * np.median(b)))


def check(name, p, area, emo, about, url):
    """One EMODnet grid's line for the list, or why it is left out."""
    item = {"source": "emodnet_hr", "id": name, "url": url, "member": emo,
            "squares": p["resolution"], "drop": about["drop"],
            "year": about["year"], "by": about["owner"],
            "bounds": [round(v, 4) for v in area.bounds]}
    if ESTIMATED.match(name) \
            or (about["owner"] or "").startswith(ESTIMATED_BY):
        item["measured"] = False
    # The start of the file is enough to see it is the right way up.
    grid = harbour_grids.EmoGrid(item, most=1_500_000)
    if grid.depth is None:
        return f"{name}: empty"
    # A few hold heights where the rest hold depths: nothing in them is
    # above 0. (Drying sands are too, in part, so all of it must be.)
    if np.nanmax(grid.depth) < 0:
        item["sign"] = -1
        grid = harbour_grids.EmoGrid(item, most=1_500_000)
    rows, cols = np.nonzero(np.isfinite(grid.depth))
    for part in (0.5, 0.1, 0.9):
        n = int(len(rows) * part)
        x, y = grid.transform * (cols[n] + 0.5, rows[n] + 0.5)
        fits = looks_right(grid, (x - 0.1, y - 0.1, x + 0.1, y + 0.1))
        if fits is not None:
            return item if fits \
                else f"{name}: doesn't match the European model"
    return f"{name}: nothing to compare it with"


def emodnet(lon, lat):
    from shapely import make_valid, union_all
    from shapely.geometry import shape
    grids = {}
    for f in json.loads(get(EMODNET))["features"]:
        p = f["properties"]
        if p["resolution"] >= FINEST_WANTED \
                and p["edmo_id"] not in SKIP_OWNERS:
            grids.setdefault(p["download_url"], (p, []))[1].append(
                make_valid(shape(f["geometry"])))

    def one(pair):
        url, (p, shapes) = pair
        area = union_all(shapes)
        if not near(area.bounds, lon, lat):
            return None
        from shapely import contains_xy
        wide = area.buffer(NEAR)
        here = contains_xy(wide, lon, lat)
        if not here.any():
            return None
        name = p["identifier"]
        try:
            z = zipfile.ZipFile(io.BufferedReader(
                harbour_grids.WebFile(url), 1 << 16))
            names = z.namelist()
            emo = next(n for n in names if n.endswith(".emo"))
            sdn = [n for n in names if n.startswith("SDN")]
            xml = ""
            if sdn:
                inner = zipfile.ZipFile(io.BytesIO(z.read(sdn[0])))
                xml = " ".join(inner.read(n).decode("utf-8", "ignore")
                               for n in inner.namelist()
                               if n.endswith(".xml"))
            about = record(xml)
            if about is None:
                return f"{name}: its record gives no licence or no datum"
            if (about["owner"] or "").startswith(SKIP_BY):
                return f"{name}: may hold UK Hydrographic Office surveys"
            return check(name, p, area, emo, about, url)
        except Exception as ex:     # one bad grid never stops the rest
            return f"{name}: {type(ex).__name__} {ex}"
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        return [r for r in pool.map(one, grids.items()) if r]


def netherlands(lon, lat):
    from rasterio.warp import transform_bounds
    out = []
    page = get(RWS).decode()
    for f in re.findall(r'href="([^"]*)\.tif"', page):
        # The sea's files come measured from NAP and from the lowest tide.
        if f.endswith("_NAP") and f"{f[:-4]}_LAT.tif" in page:
            continue
        with harbour_grids.open_tif(RWS + f + ".tif") as s:
            box = transform_bounds(s.crs, "EPSG:4326", *s.bounds)
        if near(box, lon, lat):
            out.append({
                "source": "rws", "id": f, "url": RWS + f + ".tif",
                "sign": -1, "metres": 1,
                "drop": 0.0 if f.endswith("_LAT")
                else STILL_WATER.get(f, "tide"),
                "bounds": [round(v, 4) for v in box]})
    return out


def france(lon, lat):
    from rasterio.warp import transform_bounds
    out = []
    for group, crs, extra in LITTO3D:
        listed = json.loads(get(f"{litto3d.SITE}/{group}"))
        for package in listed["prepackageResources"]:
            name = package["prepackageName"]
            # Named after its north-west corner, in kilometres.
            m = re.fullmatch(r"(\d{4})_(\d{4})", name)
            if not m:
                out.append(f"{group}/{name}: named in a new way")
                continue
            west, north = int(m[1]) * 1000, int(m[2]) * 1000
            box = transform_bounds(crs, "EPSG:4326", west,
                                   north - litto3d.SIDE_M,
                                   west + litto3d.SIDE_M, north)
            if near(box, lon, lat):
                out.append({
                    "source": "shom", "id": f"{group}/{name}",
                    "url": litto3d.package_url(group, name), "crs": crs,
                    "drop": "tide", "extra": extra or None,
                    "year": int(re.findall(r"20\d\d", group)[-1]),
                    "bounds": [round(v, 4) for v in box]})
    return out


def new_zealand(lon, lat):
    c = json.loads(get(LINZ + LINZ_WHOLE + "collection.json"))
    names = [x["href"].lstrip("./") for x in c["links"]
             if x["rel"] == "item"]

    def one(name):
        j = json.loads(get(LINZ + LINZ_WHOLE + name))
        if not near(j["bbox"], lon, lat):
            return None
        tif = next(a["href"] for a in j["assets"].values()
                   if a["href"].endswith((".tif", ".tiff")))
        end = j["properties"].get("end_datetime") or \
            j["properties"].get("datetime")
        return {"source": "linz", "id": name[:-5],
                "url": LINZ + LINZ_WHOLE + tif.lstrip("./"), "sign": -1,
                "metres": 1, "drop": "tide", "extra": LINZ_EXTRA,
                "year": int(end[:4]) if end else None,
                "bounds": [round(v, 4) for v in j["bbox"]]}
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        return [r for r in pool.map(one, names) if r]


def new_south_wales(lon, lat):
    from rasterio.warp import transform_bounds
    folders = re.findall(r"<Prefix>(%s\d{8}_[^<]+)/</Prefix>" % NSW,
                         get(f"{IMOS}?list-type=2&delimiter=/&prefix={NSW}")
                         .decode())

    def one(folder):
        name = folder.split("/")[-1]
        url = f"{IMOS}{folder}/NSWOEH_{name}_LD.zip"
        z = zipfile.ZipFile(io.BufferedReader(harbour_grids.WebFile(url),
                                              1 << 20))
        member = [n for n in z.namelist() if n.endswith(".xyz")]
        zone = re.search(r"_G20Z(\d\d)AHD_", member[0]) if member else None
        if len(member) != 1 or not zone:
            return f"nsw/{name}: named in a new way"
        crs = f"EPSG:78{zone[1]}"       # GDA2020, map grid zone
        shape = next(n for n in z.namelist() if n.endswith("_SHP.shp"))
        # The outline file's own box: west, south, east, north, at byte 36.
        prj = z.read(shape[:-3] + "prj").decode()
        from rasterio.crs import CRS
        box = transform_bounds(CRS.from_wkt(prj), "EPSG:4326", *np.frombuffer(
            z.read(shape)[36:68], "<f8"))
        if not near(box, lon, lat):
            return None
        return {"source": "nsw", "id": name, "url": url, "member": member[0],
                "epsg": crs, "step": 5, "measured": False, "drop": "tide", "extra": AHD_EXTRA,
                "year": 2018, "bounds": [round(v, 4) for v in box]}
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        return [r for r in pool.map(one, folders) if r]


def victoria(lon, lat):
    return [{"source": "vcdem", "id": "Victorian-coast_Bathy_10m",
             "url": IMOS + VICTORIA, "sign": -1, "metres": 10, "flat": True,
             "measured": False, "drop": "tide", "extra": AHD_EXTRA,
             "year": 2021, "bounds": [140.9, -39.25, 150.1, -37.4]}]


MAKERS = {"emodnet_hr": emodnet, "rws": netherlands, "linz": new_zealand,
          "shom": france, "nsw": new_south_wales, "vcdem": victoria}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("places")
    ap.add_argument("--only", choices=sorted(MAKERS))
    a = ap.parse_args()
    with open(a.places) as f:
        places = json.load(f)
    lon = np.array([p["lon"] for p in places])
    lat = np.array([p["lat"] for p in places])
    items = harbour_grids.grids() if os.path.exists(OUT) else []
    for key in [a.only] if a.only else MAKERS:
        got = MAKERS[key](lon, lat)
        for why in [g for g in got if isinstance(g, str)]:
            print("left out", why)
        got = [g for g in got if not isinstance(g, str)]
        print(f"{key}: {len(got)} files")
        items = [i for i in items if i["source"] != key] + got
    items.sort(key=lambda i: (i["source"], i["id"]))
    with open(OUT, "w", encoding="utf-8") as f:
        f.write("[\n" + ",\n".join(
            json.dumps({k: v for k, v in i.items() if v is not None},
                       ensure_ascii=False) for i in items) + "\n]\n")


if __name__ == "__main__":
    main()
