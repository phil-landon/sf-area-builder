"""Work out the tide at each gauge that rivers.py names, from its readings.

Plain English: the Environment Agency and SEPA publish what their gauges read
every 15 minutes. From most of a year of that each wave of the tide can be
found by itself ("F" in rivers.py). A gauge that stands on mud reads the mud
at low water, not the tide; for one of those ("U") only the readings well
above its floor count, and the sea's own waves are turned and scaled to fit
them, so its high waters are right and its low waters are the sea's.

Each is tested on readings it has not seen (ten days in, ten days out) and
the minutes its high waters are out go into the file, beside the sea's.
Weather moves high water by five to ten minutes, so nothing gets to nought.

Usage:
  python3 tide_pack/make_river_gauges.py read READINGS_DIR [DAYS]
  python3 tide_pack/make_river_gauges.py fit READINGS_DIR SFTIDE_DIR
READINGS_DIR keeps one small file a day, so "read" can be stopped and run
again; a year is some 20 GB to download. SFTIDE_DIR holds the squares'
corrected tides (gauge_fix.py's output), named like n52e001.sftide.
Writes gauges/river_gauges.json.

  python3 tide_pack/make_river_gauges.py published GAUGES.json
GAUGES.json is list_gauges.mjs's (see make_gauge_fix.py). Writes the published
waves of the gauges that rivers_europe.py names to gauges/published_gauges.json.
"""

import glob
import json
import os
import subprocess
import sys
import urllib.request
from concurrent.futures import ProcessPoolExecutor
from functools import partial

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build_tides  # noqa: E402
import make_gauge_fix  # noqa: E402
import narrow_streams  # noqa: E402
import rivers  # noqa: E402
import rivers_europe  # noqa: E402

GAUGES = os.path.join(HERE, "gauges", "river_gauges.json")
PUBLISHED = os.path.join(HERE, "gauges", "published_gauges.json")
EA = "https://environment.data.gov.uk/flood-monitoring"
SEPA = ("https://timeseries.sepa.org.uk/KiWIS/KiWIS?service=kisters"
        "&type=queryServices&datasource=0&format=json&request=")
STEP = 15  # minutes between readings
NEAR = 0.35  # km: a gauge this near the place in rivers.py is the one meant
# Slow waves: a year of weather hides them, so they stay the sea's.
SLOW = ("SA", "SSA", "MM", "MSF", "MF")
MEAN_SEA = .3  # metres the mean sea stands above Ordnance Datum round Britain
FALLS_WITH_SEA = .27  # part of the sea's fall that may be missing
LOCAL = .8  # a mean level this far off MEAN_SEA is on a scale of its own
# How much each kind of wave (so many times a day) may change from the sea's
# at a gauge that dries: shallow-water waves differ most.
FREE = {1: .3, 2: .25, 4: 1.5, 6: 1.5}


def km(lat, lon, lats, lons):
    return 111.2 * np.hypot(lats - lat,
                            (lons - lon) * np.cos(np.radians(lat)))


def wanted():
    """The gauges rivers.py asks for: {(kind, lat, lon)}."""
    out = set()
    for _, _, points in rivers.RIVERS:
        for *_, tide in points:
            if tide and tide[0] in "FUD":
                out.add(("F" if tide[0] == "F" else "U", *tide[1:3]))
            elif tide and tide[0] == "like":
                out.add(tuple(tide[3:6]))
    return sorted(out)


# ---- reading -------------------------------------------------------------

def get(url):
    with urllib.request.urlopen(url, timeout=100) as r:
        return json.load(r)


def ea_measures(places):
    """{measure id: (station, lat, lon)} of the level gauges at places."""
    def number(v):
        return float(v[0] if isinstance(v, list) else v)
    out = {}
    for s in get(f"{EA}/id/stations?parameter=level&_limit=10000")["items"]:
        try:
            lat, lon = number(s["lat"]), number(s["long"])
        except (KeyError, TypeError, ValueError):
            continue
        if km(lat, lon, *places.T).min() > NEAR:
            continue
        ms = s["measures"]
        for m in ms if isinstance(ms, list) else [ms]:
            out[m["@id"].split("/")[-1]] = (str(s["label"]), lat, lon)
    return out


def ea_day(folder, keys, day):
    """One day's archive, all England, cut down to our gauges."""
    path = os.path.join(folder, f"ea-{day}.npz")
    if os.path.exists(path):
        return
    url = f"{EA}/archive/readings-{day}.csv"
    raw = subprocess.run(["curl", "-sf", "-m", "300", url],
                         capture_output=True).stdout.decode()
    k, t, v = [], [], []
    for line in raw.splitlines():
        part = line.split(",")
        key = part[1].rsplit("/", 1)[-1] if len(part) > 2 else None
        if key in keys:
            try:
                level = float(part[2].split("|")[0])
            except ValueError:
                continue
            k.append(key)
            t.append(int(part[0][11:13]) * 60 + int(part[0][14:16]))
            v.append(level)
    if k:  # a day that didn't come is asked for again next time
        np.savez_compressed(path, k=np.array(k), t=np.array(t, "i2"),
                            v=np.array(v, "f4"))


def read(folder, days=362):
    os.makedirs(folder, exist_ok=True)
    places = np.array([w[1:] for w in wanted()], float)
    keys = ea_measures(places)
    with open(os.path.join(folder, "ea.json"), "w") as f:
        json.dump(keys, f)
    last = np.datetime64("today") - 2
    with ProcessPoolExecutor(4) as pool:
        list(pool.map(partial(ea_day, folder, set(keys)),
                      [str(last - i) for i in range(days)]))
    rows = get(SEPA + "getStationlist&stationparameter_name=TidalLevel"
               "&returnfields=station_id,station_no,station_name,"
               "station_latitude,station_longitude")
    for ident, number, name, lat, lon in rows[1:]:
        lat, lon = float(lat), float(lon)
        if km(lat, lon, *places.T).min() > NEAR:
            continue
        series = get(SEPA + f"getTimeseriesList&station_id={ident}"
                     "&stationparameter_name=TidalLevel"
                     "&returnfields=ts_id,ts_name")
        for ts, kind in series[1:]:
            if kind != "15minute":
                continue
            got = get(SEPA + f"getTimeseriesValues&ts_id={ts}"
                      f"&from={last - days}&to={last}"
                      "&returnfields=Timestamp,Value")[0]["data"]
            got = [(t[:16], v) for t, v in got if v is not None]
            np.savez_compressed(
                os.path.join(folder, f"sepa-{number}.npz"),
                t=np.array([t for t, _ in got], "datetime64[m]"),
                v=np.array([v for _, v in got], "f4"),
                name=name, lat=lat, lon=lon)


def series(folder):
    """[(name, lat, lon, owner, times, levels)], one for each gauge."""
    files = sorted(glob.glob(os.path.join(folder, "ea-*.npz")))
    out = []
    if files:
        with open(os.path.join(folder, "ea.json")) as f:
            keys = json.load(f)
        first = np.datetime64(files[0][-14:-4])
        n = (int((np.datetime64(files[-1][-14:-4]) - first).astype(int)) + 1
             ) * (1440 // STEP)
        times = (first.astype("datetime64[m]")
                 + np.arange(n) * np.timedelta64(STEP, "m"))
        levels = {}
        for path in files:
            day = int((np.datetime64(path[-14:-4]) - first).astype(int))
            z = np.load(path)
            k, slot, v = z["k"], z["t"].astype(int) // STEP, z["v"]
            order = np.argsort(k, kind="stable")
            each, start = np.unique(k[order], return_index=True)
            for key, i in zip(each, np.split(order, start[1:])):
                if key in keys:
                    row = levels.setdefault(str(key), np.full(n, np.nan))
                    row[day * (1440 // STEP) + slot[i]] = v[i]
        out += [(*keys[key], "EA", times, v) for key, v in levels.items()]
    for path in glob.glob(os.path.join(folder, "sepa-*.npz")):
        z = np.load(path)
        out.append((str(z["name"]), float(z["lat"]), float(z["lon"]),
                    "SEPA", z["t"], z["v"].astype(float)))
    return out


# ---- fitting -------------------------------------------------------------

def kind(speed):
    """How many times a day, near enough, a wave of this speed comes."""
    return int(round(speed / 14.5))


def turning(times, names, lat):
    """Each wave's turning at each time: level = real(turning @ waves)."""
    f, vu = build_tides.fuv(times, names, lat)
    return f * np.exp(1j * np.radians(vu))


def usable(v):
    """The readings that can be levels: no gaps, no wild spikes."""
    ok = np.isfinite(v)
    middle = np.median(v[ok])
    far = np.abs(np.where(ok, v, middle) - middle)
    return ok & (far < 2 * np.percentile(far[ok], 99) + .5)


def fit_full(e, v, ok, names, sea):
    """(mean level, waves): every wave but the SLOW ones by itself."""
    own = np.array([n not in SLOW for n in names])
    x = np.column_stack([np.ones(len(v)), e[:, own].real, -e[:, own].imag])
    y = np.nan_to_num(v)
    use = ok.copy()
    for _ in range(3):  # leave out what no tide explains, and again
        a = x[use]
        b = np.linalg.lstsq(a.T @ a, a.T @ y[use], rcond=1e-9)[0]
        off = np.abs(y - x @ b)
        use = ok & (off < 4 * off[use].std() + .05)
    n = own.sum()
    h = np.array(sea, complex)
    h[own] = b[1:1 + n] + 1j * b[1 + n:]
    return b[0], h


def mean_above(mean, levels, sea_low):
    """How far a gauge's mean level is above what heights may count from:
    (the sea's lowest tide, the lowest the river falls to).

    [mean] and [levels] are on the gauge's own scale; [sea_low] is how far the
    sea's mean is above its own lowest tide. A river that never empties falls
    less than the sea, so there heights count from the lowest the gauge reads,
    or water is shown that isn't there. (Not its one lowest reading, which may
    be a fault.) One that falls with the sea is another matter: what it often
    reads at springs is above the lowest tide of 19 years.
    """
    own_scale = abs(mean - MEAN_SEA) > LOCAL  # not on Ordnance Datum
    sea = sea_low if own_scale else mean - (MEAN_SEA - sea_low)
    falls = mean - float(np.percentile(levels, 1))
    if falls > sea_low * (1 - FALLS_WITH_SEA):
        return float(sea), float(sea)
    return float(sea), float(min(sea, falls))


def above_floor(v, ok):
    """The readings well above the mud a gauge stands on."""
    low, high = np.percentile(v[ok], [1, 99])
    return ok & (np.nan_to_num(v, nan=low) > low + .3 * (high - low))


def fit_upper(e, v, ok, speeds, sea):
    """(mean level, waves): the sea's, each kind turned and scaled to fit the
    readings above the floor, and held near the sea's where they can't say."""
    of = np.array([kind(s) for s in speeds])
    parts = [e[:, of == k] @ sea[of == k] for k in FREE]
    x = np.column_stack([np.ones(len(v))]
                        + [p for s in parts for p in (s.real, -s.imag)])
    y = np.nan_to_num(v) - (e @ sea).real
    noise = .2  # metres of weather, new about every twenty readings
    hold = np.diag([0] + [f ** -2 for f in FREE.values() for _ in "ab"])
    use = good = above_floor(v, ok)
    for _ in range(5):
        a = x[use] / (noise * np.sqrt(20))
        b = np.linalg.solve(a.T @ a + hold,
                            a.T @ y[use] / (noise * np.sqrt(20)))
        off = np.abs(y - x @ b)
        use = good & (off < 4 * off[use].std() + .05)
    h = np.array(sea, complex)
    for i, k in enumerate(FREE):
        h[of == k] *= 1 + b[1 + 2 * i] + 1j * b[2 + 2 * i]
    return b[0], h


def tops(levels, sign=1):
    """High waters (low with sign -1), in minutes from the first reading."""
    from scipy.signal import find_peaks, savgol_filter
    y = savgol_filter(sign * levels, 5, 2)
    p = find_peaks(y, distance=32,
                   prominence=max(.1, .15 * np.std(levels)))[0]
    p = p[(p > 1) & (p < len(y) - 2)]
    a, b, c = y[p - 1], y[p], y[p + 1]
    return (p + np.clip((a - c) / (2 * (a - 2 * b + c) - 1e-9), -1, 1)
            ) * STEP


def minutes_out(levels, ok, ours, where=None, sign=1):
    """How far out our high (or low) waters are, on average."""
    i = np.arange(len(levels))
    real = tops(np.interp(i, i[ok], levels[ok]), sign)
    at = np.minimum((real / STEP).astype(int), len(levels) - 1)
    good = np.convolve(ok, np.ones(9), "same")[at] > 8
    if where is not None:
        good &= where[at]
    mine = tops(ours, sign)
    if not good.any() or not len(mine):
        return float("nan")
    d = np.array([abs(mine - t).min() for t in real[good]])
    return float(d[d < 200].mean())


def sea_table(folder):
    """The sea squares: (names, speeds, lat, lon, complex waves)."""
    lats, lons, waves = [], [], []
    for path in sorted(glob.glob(os.path.join(folder, "*.sftide"))):
        with open(path, "rb") as f:
            meta, _, z0, per = narrow_streams.read_tides(f.read())
        rows, cols = z0.shape
        r, c = np.nonzero(~np.isnan(z0))
        lats.append(meta["south"] + (r + .5)
                    * (meta["north"] - meta["south"]) / rows)
        lons.append(meta["west"] + (c + .5)
                    * (meta["east"] - meta["west"]) / cols)
        w = per[r, c]
        waves.append(w[..., 0] * np.exp(-1j * np.radians(w[..., 1])))
    return ([k["name"] for k in meta["constituents"]],
            np.array([k["speed"] for k in meta["constituents"]]),
            np.concatenate(lats), np.concatenate(lons),
            np.concatenate(waves))


def published(listed):
    """Keep the published waves of the gauges that rivers_europe.py asks for:
    the nearest within NEAR whose owner allows it, the latest read first."""
    with open(listed) as f:
        gauges = [g for g in json.load(f)
                  if g["commercial"] and not make_gauge_fix.gone(g)]
    names = build_tides.CONSTITUENTS
    out = []
    for place in sorted({p[3][1:] for _, _, points in rivers_europe.RIVERS
                         for p in points if p[3]}):
        near = [g for g in gauges
                if km(*place, g["lat"], g["lon"]) < NEAR and "M2" in g["waves"]]
        if not near:
            raise ValueError(f"no gauge at {place}")
        g = max(near, key=lambda g: (g["to"] or 0, len(g["waves"])))
        out.append({"id": g["id"], "place": place, "kind": "T", "waves": {
            n: [round(x, 4) for x in g["waves"].get(n, (0, 0))]
            for n in names}})
    with open(PUBLISHED, "w") as f:
        f.write('{"gauges": [\n' + ",\n".join(map(json.dumps, out))
                + "\n]}\n")
    print(f"{len(out)} published gauges")


def fit(sea, want, gauge):
    """One gauge's entry, with how far out its high waters are."""
    names, speeds, lats, lons, waves = sea
    name, lat, lon, owner, times, v = gauge
    if np.isfinite(v).sum() < 3000:
        return None
    ok = usable(v)
    sea_here = waves[km(lat, lon, lats, lons).argmin()].astype(complex)
    e = turning(times, names, lat)
    how = (partial(fit_full, names=names) if want[0] == "F"
           else partial(fit_upper, speeds=speeds))
    ten_days = np.arange(len(v)) // (14400 // STEP) % 2 == 0
    out = []
    for seen in (ten_days, ~ten_days):
        _, h = how(e, v, ok & seen, sea=sea_here)
        out.append(minutes_out(v, ok, (e @ h).real, ~seen))
    mean, h = how(e, v, ok, sea=sea_here)
    amp, late = np.abs(sea_here), np.mod(-np.degrees(np.angle(sea_here)), 360)
    sea_low = -build_tides.lowest_astronomical_tide(
        np.zeros(1), amp[:, None], late[:, None], names, lat)[0]
    return {"name": name, "place": list(want[1:]), "kind": want[0],
            "owner": owner, "readings": int(ok.sum()),
            "from": str(times[np.isfinite(v)][0])[:10],
            "to": str(times[np.isfinite(v)][-1])[:10],
            "minutesOut": {"sea": round(minutes_out(
                v, ok, (e @ sea_here).real), 1),
                "own": round(float(np.mean(out)), 1)},
            "mean": [round(m, 3) for m in mean_above(mean, v[ok], sea_low)],
            "waves": {n: [round(abs(w), 4),
                          round(float(np.degrees(-np.angle(w)) % 360), 1)]
                      for n, w in zip(names, h)}}


def make(readings, folder):
    sea = sea_table(folder)
    gauges = series(readings)
    jobs = [(w, g) for w in wanted() for g in gauges
            if km(w[1], w[2], g[1], g[2]) < NEAR]
    with ProcessPoolExecutor(4) as pool:
        done = [d for d in pool.map(partial(fit, sea), *zip(*jobs)) if d]
    best = {}
    for d in done:  # some places have two or three gauges side by side
        key = (d["kind"], *d["place"])
        if key not in best or (d["minutesOut"]["own"]
                               < best[key]["minutesOut"]["own"]):
            best[key] = d
    lost = [w for w in wanted() if w not in best]
    if lost:
        raise ValueError(f"no readings for {lost}")
    with open(GAUGES, "w") as f:
        f.write('{"gauges": [\n' + ",\n".join(
            json.dumps(best[w]) for w in wanted()) + "\n]}\n")
    for w in wanted():
        d = best[w]
        print(f"{d['name'][:30]:30} {w[0]} high water out: sea "
              f"{d['minutesOut']['sea']:5.1f} min, own "
              f"{d['minutesOut']['own']:5.1f}")


if __name__ == "__main__":
    if sys.argv[1] == "published":
        published(sys.argv[2])
    elif sys.argv[1] == "read":
        read(sys.argv[2], *map(int, sys.argv[3:4]))
    else:
        make(sys.argv[2], sys.argv[3])
