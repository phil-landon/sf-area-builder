"""Work out a harbour's own tide from its gauge, for harbour_tides.py.

Plain English: the Environment Agency's gauges can be read for the last four
weeks. That is too short to find every wave by itself, but long enough to
say how the sea's tide changes on its way in: how much later and smaller the
twice-a-day waves are, and the same for the once-a-day, four- and six-times-
a-day ones. The sea's waves come from the packs' corrected tides
(gauge_fix.py); each kind is turned and scaled to fit the readings best.

A harbour is only worth it if this makes a time it has NOT seen better, so
"check" fits each half of the readings and tests it on the other half.

Usage:
  python3 tide_pack/make_harbour_tides.py make SFTIDE_DIR
  python3 tide_pack/make_harbour_tides.py check SFTIDE_DIR
where SFTIDE_DIR holds the squares' corrected tides (gauge_fix.py's output),
named like n52e001.sftide.
"""

import json
import os
import sys
import urllib.request
from concurrent.futures import ProcessPoolExecutor
from functools import partial

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build_tides  # noqa: E402
import harbour_tides  # noqa: E402
import narrow_streams  # noqa: E402

API = "https://environment.data.gov.uk/flood-monitoring/id"
CREDIT = ("Tides of some harbours: this uses Environment Agency flood and "
          "river level data from the real-time data API (Beta), Open "
          "Government Licence v3.0, changed for this pack.")

# name, the gauge (its place, to find it by), the square whose sea tide it
# starts from, and the circles that cover the harbour but not the open sea.
HARBOURS = (
    ("Southwold Harbour", (52.3158, 1.6701), "n52e001",
     [[52.3158, 1.6701, 650], [52.318, 1.660, 700]]),
    ("Orford", (52.0895, 1.5407), "n52e001", [[52.0895, 1.5407, 1500]]),
    ("Great Yarmouth, Haven Bridge", (52.6067, 1.7234), "n52e001",
     [[52.6067, 1.7234, 700]]),
    ("Christchurch Harbour", (50.7303, -1.7734), "n50w003",
     [[50.7303, -1.7734, 700], [50.727, -1.760, 900]]),
    ("Boston, Hobhole", (52.9391, 0.0297), "n52e000",
     [[52.9391, 0.0297, 1500]]),
)
STEP = 15  # minutes between readings


def kind(speed):
    """How many times a day, near enough, a wave of this speed comes."""
    return int(round(speed / 14.5))


def fetch(url, tries=3):
    for left in range(tries - 1, -1, -1):
        try:
            with urllib.request.urlopen(url, timeout=25) as r:
                return json.load(r)["items"]
        except OSError:  # slow now and then: ask again
            if not left:
                raise


def readings(place):
    """(times, levels) of the gauge at a place, over the last four weeks."""
    lat, lon = place
    found = fetch(f"{API}/stations?parameter=level&lat={lat}&long={lon}"
                  "&dist=1")
    best = []
    for s in found:
        near = np.hypot(float(s["lat"]) - lat, float(s["long"]) - lon)
        ms = s["measures"]
        for m in ms if isinstance(ms, list) else [ms]:
            if near < 0.002 and m.get("qualifier") == "Tidal Level":
                url = m["@id"].replace("http:", "https:")
                got = [(r["dateTime"][:16], r["value"])
                       for r in fetch(url + "/readings?_limit=5000&since="
                                      + since())
                       if isinstance(r["value"], (int, float))]
                if len(got) > len(best):
                    best = got
    best.sort()
    return (np.array([t for t, _ in best], "datetime64[m]"),
            np.array([v for _, v in best], float))


def since():
    return str(np.datetime64("now", "s") - np.timedelta64(28, "D")) + "Z"


def sea_waves(path, place):
    """(names, speeds, complex waves) of the sea square nearest a place."""
    with open(path, "rb") as f:
        meta, _, z0, per = narrow_streams.read_tides(f.read())
    rows, cols = z0.shape
    r, c = np.nonzero(~np.isnan(z0))
    lat = meta["south"] + (r + .5) * (meta["north"] - meta["south"]) / rows
    lon = meta["west"] + (c + .5) * (meta["east"] - meta["west"]) / cols
    i = np.hypot(lat - place[0],
                 (lon - place[1]) * np.cos(np.radians(place[0]))).argmin()
    if np.hypot(lat[i] - place[0], lon[i] - place[1]) > 0.06:
        raise ValueError(f"{path} has no sea near {place}")
    w = per[r[i], c[i]]
    return ([k["name"] for k in meta["constituents"]],
            np.array([k["speed"] for k in meta["constituents"]]),
            w[:, 0] * np.exp(-1j * np.radians(w[:, 1])))


def turning(times, names, lat):
    """Each wave's turning at each time: level = real(turning @ waves)."""
    f, vu = build_tides.fuv(times, names, lat)
    return f * np.exp(1j * np.radians(vu))


def fit(e, levels, speeds, waves, kinds=(1, 2, 4, 6)):
    """The sea's waves, each kind turned and scaled to fit the levels."""
    of = np.array([kind(s) for s in speeds])
    sums = [e[:, of == k] @ waves[of == k] for k in kinds]
    x = np.column_stack([np.ones(len(levels))]
                        + [p for s in sums for p in (s.real, -s.imag)])
    rest = levels - (e[:, ~np.isin(of, kinds)]
                     @ waves[~np.isin(of, kinds)]).real
    b = np.linalg.lstsq(x, rest, rcond=None)[0]
    out = waves.copy()
    for i, k in enumerate(kinds):
        out[of == k] *= b[1 + 2 * i] + 1j * b[2 + 2 * i]
    return out


def tops(times, levels, sign=1):
    """High waters (low with sign -1): minutes since the first time."""
    from scipy.signal import find_peaks, savgol_filter
    t = (times - times[0]) / np.timedelta64(1, "m")
    grid = np.arange(0, t[-1], STEP)
    h = savgol_filter(sign * np.interp(grid, t, levels), 7, 2)
    return grid[find_peaks(h, distance=32, prominence=.25)[0]]


def minutes_out(times, levels, e, waves, sign=1):
    """How far out our high (or low) waters are, on average."""
    real = tops(times, levels, sign)
    ours = tops(times, (e @ waves).real, sign)
    d = np.array([abs(ours - t).min() for t in real])
    return d[d < 180].mean()


def check(folder, harbour):
    """One harbour's line of the check."""
    name, place, square, _ = harbour
    times, levels = readings(place)
    names, speeds, sea = sea_waves(
        os.path.join(folder, square + ".sftide"), place)
    e = turning(times, names, place[0])
    half = len(times) // 2
    row = []
    for train, test in ((np.s_[:half], np.s_[half:]),
                        (np.s_[half:], np.s_[:half])):
        own = fit(e[train], levels[train], speeds, sea)
        for sign in (1, -1):
            row.append("%s %.0f -> %.0f" % (
                "high" if sign == 1 else "low",
                *(minutes_out(times[test], levels[test], e[test], w, sign)
                  for w in (sea, own))))
    return f"{name:30} {' | '.join(row)} ({len(times)} readings)"


def make(folder, harbour):
    """One harbour's entry in harbours.json."""
    name, place, square, area = harbour
    times, levels = readings(place)
    if len(times) < 2000:
        raise ValueError(f"{name}: only {len(times)} readings")
    names, speeds, sea = sea_waves(
        os.path.join(folder, square + ".sftide"), place)
    own = fit(turning(times, names, place[0]), levels, speeds, sea)
    amp, g = np.abs(own), np.mod(-np.degrees(np.angle(own)), 360)
    low = build_tides.lowest_astronomical_tide(
        np.zeros(1), amp[:, None], g[:, None], names, place[0])[0]
    return {"name": name, "gauge": list(place), "area": area,
            "from": str(times[0]), "to": str(times[-1]),
            "z0": round(float(-low), 3),
            "waves": {n: [round(float(a), 4), round(float(p), 1)]
                      for n, a, p in zip(names, amp, g)}}


def main():
    work = {"make": make, "check": check}[sys.argv[1]]
    with ProcessPoolExecutor() as pool:  # one harbour each: they are slow
        done = list(pool.map(partial(work, sys.argv[2]), HARBOURS))
    if work is check:
        print("minutes out, sea's tide -> own tide, each half of the readings"
              " tested on the other's fit", *done, sep="\n")
        return
    with open(harbour_tides.HARBOURS, "w") as f:
        json.dump({"credit": CREDIT, "harbours": done}, f, indent=1)
        f.write("\n")
    for h in done:
        print(f"{h['name']}: main tide {h['waves']['M2'][0]:.2f} m, mean "
              f"level {h['z0']:.2f} m above the lowest tide")


if __name__ == "__main__":
    main()
