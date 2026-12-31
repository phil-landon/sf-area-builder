"""Make, or check, the tide gauge numbers that gauge_fix.py uses.

Plain English: run by hand when there are new gauge figures, or when the
model's constants are worked out from another year. It takes the gauges'
published waves and the model's own waves in the nearest square, and writes
down how far apart they are.

The gauges are TICON-4 (https://doi.org/10.17882/109129, CC BY 4.0), read
from the npm package @neaps/tide-database, which marks the gauges whose
owners don't allow commercial use: those are LEFT OUT here. To get GAUGES.json
(a list of {id, lat, lon, commercial, to, waves: {name: [metres, degrees]}}):

  npm install --ignore-scripts @neaps/tide-database
  node tide_pack/list_gauges.mjs > GAUGES.json

MODEL_DIR holds the model's own KEY.sftide files, before gauge_fix.py (the
bucket's build/tides/), for every "nws" square.

A gauge is left out when it is over 6 km from the model's sea, within 2 km
of a better one, or so different from the model (M2 over 35 % or 30 degrees
out) that it stands somewhere the model doesn't know, such as up a river.
One read before dams changed the tide there is left out too (DAMMED).

Usage:
  python3 tide_pack/make_gauge_fix.py make GAUGES.json MODEL_DIR
  python3 tide_pack/make_gauge_fix.py check
"check" leaves out each gauge in turn, works its main tide out from the
others, and prints the error with and without the correction.
"""

import glob
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "area_pack"))
import gauge_fix as fix  # noqa: E402
import narrow_streams  # noqa: E402
from areas import AREAS, tide_source  # noqa: E402

FARTHEST_KM, SAME_KM = 6, 2
# Where two gauges stand together, the owner whose copy is taken first.
FIRST = {"bodc": 0, "cco": 1, "mi_c": 1, "refmar": 1, "rws": 1, "nhs": 1}
# Dutch waters that dams and the Eastern Scheldt's storm barrier changed: a
# gauge read there before that shows a tide that is gone.
# (south, west, north, east, last year of the old tide)
DAMMED = ((51.42, 3.66, 51.9, 4.8, 1992), (53.3, 6.1, 53.4, 6.3, 1969))
COPIED = ("Mean sea level, seasons and weather are not taken from the gauges.")


def km(lat, lon, lats, lons):
    return fix.KM * np.hypot(lats - lat,
                             (lons - lon) * np.cos(np.radians(lat)))


def model(folder):
    """Every square of the model's sea: lat, lon, waves' names, heights as
    complex numbers (squares, waves), and the size of a square."""
    lats, lons, heights, names, size = [], [], [], None, None
    for path in sorted(glob.glob(os.path.join(folder, "*.sftide"))):
        with open(path, "rb") as f:
            meta, _, z0, per = narrow_streams.read_tides(f.read())
        if meta.get("tideSource", "nws") != "nws":
            continue
        if "gaugeFix" in meta:
            raise SystemExit(f"{path} is corrected already: this needs the "
                             "model's own constants")
        names = [c["name"] for c in meta["constituents"]]
        size = ((meta["north"] - meta["south"]) / meta["rows"],
                (meta["east"] - meta["west"]) / meta["cols"])
        r, c = np.nonzero(~np.isnan(z0))
        lats.append(meta["south"] + (r + 0.5) * size[0])
        lons.append(meta["west"] + (c + 0.5) * size[1])
        p = per[r, c]
        heights.append(p[:, :, 0] * np.exp(-1j * np.radians(p[:, :, 1])))
    lat, lon = np.concatenate(lats), np.concatenate(lons)
    _, one = np.unique(np.round(np.stack([lat, lon]), 3), axis=1,
                       return_index=True)  # squares two packs share
    return lat[one], lon[one], names, np.concatenate(heights)[one], size


def sea_of(lat, lon, size):
    """The sea to measure over: the model's squares, and everything outside
    the packs, which is open sea or far inland."""
    south, west = lat.min(), lon.min()
    rows = int(round((lat.max() - south) / size[0])) + 1
    cols = int(round((lon.max() - west) / size[1])) + 1
    wet = np.ones((rows, cols), bool)

    def row(a):
        return int(np.clip(round((a - south) / size[0]), 0, rows))

    def col(a):
        return int(np.clip(round((a - west) / size[1]), 0, cols))

    for key, area in AREAS.items():
        if tide_source(key) == "nws":
            w, s, e, n = area["bounds"]
            wet[row(s):row(n) + 1, col(w):col(e) + 1] = False
    sea = fix.Sea(south, west, size[0], size[1], wet)
    r = np.round((lat - south) / size[0]).astype(int)
    c = np.round((lon - west) / size[1]).astype(int)
    wet[r, c] = True
    return sea


def gone(g):
    """Whether a gauge was read before the sea was dammed off there."""
    return g.get("to") is not None and any(
        s <= g["lat"] <= n and w <= g["lon"] <= e and g["to"] <= year
        for s, w, n, e, year in DAMMED)


def choose(listed, lat, lon, names, heights):
    """The gauges to use, each with its "fix" for every wave."""
    kept = []
    order = sorted((g for g in listed
                    if g["commercial"] and "/" not in g["id"] and not gone(g)), key=lambda g: (
        FIRST.get(g["id"].split("-")[-1], 2), -g.get("years", 0)))
    for g in order:
        d = km(g["lat"], g["lon"], lat, lon)
        i = int(d.argmin())
        if d[i] > FARTHEST_KM or any(
                km(g["lat"], g["lon"], *k["gauge"]) < SAME_KM for k in kept):
            continue
        ours = dict(zip(names, heights[i]))
        real = {w: a * np.exp(-1j * np.radians(p))
                for w, (a, p) in g["waves"].items()}
        if "M2" not in real or "S2" not in real:
            continue
        r = real["M2"] / ours["M2"]
        if abs(abs(r) - 1) >= 0.35 or abs(np.degrees(np.angle(r))) >= 30:
            continue
        out = {w: real[w] / ours[w] for w in fix.RATIO if w in real}
        out.update({w: real[w] / real[p] for w, p in fix.RELATIVE.items()
                    if w in real and p in real})
        out.update({w: real[w] - ours[w] for w in fix.ADDED if w in real})
        kept.append({
            "id": g["id"], "gauge": [round(g["lat"], 4), round(g["lon"], 4)],
            "at": [round(float(lat[i]), 5), round(float(lon[i]), 5)],
            "fix": {w: [round(float(v.real), 4), round(float(v.imag), 4)]
                    for w, v in out.items()}})
    return sorted(kept, key=lambda g: g["id"])


def make(gauges_json, folder):
    with open(gauges_json) as f:
        listed = json.load(f)
    lat, lon, names, heights, size = model(folder)
    sea = sea_of(lat, lon, size)
    kept = choose(listed, lat, lon, names, heights)
    np.savez_compressed(
        fix.SEA, grid=[sea.south, sea.west, sea.dlat, sea.dlon],
        shape=sea.sea.shape, sea=np.packbits(sea.sea))
    head = {"source": fix.CREDIT, "note": COPIED,
            "kinds": {"times the model's": list(fix.RATIO),
                      "times another wave": fix.RELATIVE,
                      "added to the model's, metres": list(fix.ADDED)}}
    with open(fix.GAUGES, "w") as f:
        f.write(json.dumps(head)[:-1] + ', "gauges": [\n')
        f.write(",\n".join(json.dumps(g) for g in kept) + "\n]}\n")
    print(f"{len(kept)} gauges of {len(listed)}, sea {sea.sea.shape}")


def check():
    with open(fix.GAUGES) as f:
        gauges = json.load(f)["gauges"]
    sea = fix.Sea.load()
    at = sea.nodes([g["at"][0] for g in gauges], [g["at"][1] for g in gauges])
    d = sea.distances(at, at)
    for wave in ("M2", "S2", "N2"):
        v = np.array([complex(*g["fix"].get(wave, (np.nan, 0)))
                      for g in gauges])
        guess = np.full(len(v), complex(np.nan))
        for i in range(len(v)):
            others = v.copy()
            others[d[i] < 3] = np.nan
            guess[i] = fix.spread(others, d, d[:, i:i + 1],
                                  fix.REACH["ratio"])[0]
        print(f"{wave}, share of the wave wrong at a gauge left out: "
              f"{np.nanmedian(abs(v - 1)):.3f} before, "
              f"{np.nanmedian(abs(v / guess - 1)):.3f} after")


if __name__ == "__main__":
    if sys.argv[1:2] == ["make"] and len(sys.argv) == 4:
        make(sys.argv[2], sys.argv[3])
    if sys.argv[1:2] in (["make"], ["check"]):
        check()
    else:
        raise SystemExit(__doc__)
