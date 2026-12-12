"""NOAA tidal current predictions for US areas: real streams in the bays.

Plain English: outside Europe, the packs' tidal streams come from the
global FES2014 tide model, whose squares are about 9 km. That is far too
coarse for Chesapeake Bay, San Francisco Bay or Puget Sound, where the
model has little or no water and so gives weak or no streams.

NOAA (the US Center for Operational Oceanographic Products and Services,
CO-OPS) publishes official tidal current predictions for hundreds of
places in US waters: the same numbers as the US Tidal Current Tables. For
"harmonic" stations it publishes the harmonic constants (the size and
timing of each tidal wave along the main direction of the stream), so the
phone can predict them years ahead with no signal, exactly as it does for
the model's squares. "Subordinate" stations are given as a reference
station plus time and speed adjustments; we turn those into constants too
(an approximation: the average of the flood and ebb adjustments).

What this tool does:
  fetch AREA   downloads the stations inside the area's box from NOAA's
               metadata API and writes tide_pack/currents/AREA.json
               (committed, like the tide constants, because NOAA's servers
               can't be reached from a sandboxed development machine). With --check
               it also compares our predictions with NOAA's own for a few
               stations and prints the difference.
  add_stations(...)  (called by build_area_pack.py) adds the stations to an
               area pack's tide constants, with, for every square of the
               narrow-streams grid (about 170 m) near a station, which
               station(s) to use and how much. Distances are measured
               through water, so a station never leaks across a headland.
               Within STATION_FULL_M of a station its stream is used as it
               is; beyond that it fades into the model's stream, and it is
               not used past STATION_REACH_M. Between two stations the
               nearer counts more (inverse distance squared).

Licence: NOAA data are produced by the US Government and are not subject
to copyright in the US (public domain). Credit: "NOAA National Ocean
Service (CO-OPS), tidal current predictions". We must not say or imply
that NOAA endorses the product.

Limits (also in DECISIONS.md, ADR-039):
  * Only the major axis is used (NOAA's own predictions do the same), so
    the stream at a station runs along its flood/ebb line.
  * Subordinate stations: one speed factor and one time shift, the
    averages of NOAA's flood and ebb values; ebb direction is taken as the
    reverse of the flood direction.
  * The default prediction depth ("bin") of each station is used, as on
    NOAA's website; some are several metres down.
  * Weak-and-variable stations are left out.

Format: the tide constants' JSON gains "stations": {builder, source,
credit, count, cells, constituents (indices into the main list), full,
reach}; after the narrow-streams records come:
  for each station: float32 lat, float32 lon, then for each listed
      constituent float16 x 4: east amplitude (m/s), east phase (deg),
      north amplitude (m/s), north phase (deg)
  [cells] records: varint (detail square index minus the previous
      record's, the first counted from -1), uint8 n (1 or 2), then n x
      (varint station index, uint8 weight). weight / 255 is that station's
      share of the stream there; what is left over is the model's (with
      the narrow-streams rules). Where the model has no stream at all, the
      stations' streams are used at full strength.

Usage:
  python3 noaa_currents.py fetch AREA [--check] [--if-missing]
  python3 noaa_currents.py show AREA      (list the stations in the file)
"""

import argparse
import datetime
import heapq
import json
import math
import os
import struct
import sys
import time
import urllib.error
import urllib.request

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "area_pack"))

BUILDER = "noaa-currents-1"
SOURCE = "noaa"
CREDIT = ("Tidal current predictions: NOAA National Ocean Service (CO-OPS). "
          "NOAA does not endorse this product.")
MDAPI = os.environ.get(
    "NOAA_MDAPI_URL",
    "https://api.tidesandcurrents.noaa.gov/mdapi/prod/webapi")
DATAAPI = os.environ.get(
    "NOAA_DATA_URL",
    "https://api.tidesandcurrents.noaa.gov/api/prod/datagetter")
FOLDER = os.path.join(HERE, "currents")

STATION_FULL_M = 1500   # a station's own stream, unchanged, this far out
STATION_REACH_M = 6000  # faded to nothing by here (through water)
SNAP_SQUARES = 3        # a station on "land" moves to water this close
KNOT = 0.514444

# NOAA's constituent names that differ from ours (utide's).
NAME_MAP = {"LAM2": "LDA2"}


# ------------------------------------------------------------------ fetching

def _get(url, tries=4):
    err = None
    for attempt in range(tries):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "area-pack-builder/1"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            err = e
        except Exception as e:  # network blip: wait and try again
            err = e
        time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"Could not download {url}: {err}")


def speed_factor(units):
    """Metres per second per unit of NOAA's current amplitudes."""
    # NOAA writes "feet, knots" or "meters, centimeters/second": the depth
    # unit first, then the speed unit, so look at the last part only.
    u = (units or "").lower().split(",")[-1].strip()
    u = u.replace(" per ", "/").replace("second", "s").replace("sec", "s")
    if "knot" in u or u in ("kt", "kts", "kn"):
        return KNOT
    if u.startswith(("cm/", "centimeter", "centimetre")):
        return 0.01
    if u.startswith(("m/", "meter", "metre")):
        return 1.0
    raise ValueError(f"unknown current units: {units!r}")


def _find_key(j, key):
    """The first dict in NOAA reply [j] (nested lists and dicts allowed)
    that has [key], or None: the offsets reply is sometimes wrapped."""
    if isinstance(j, dict):
        if key in j:
            return j
        children = j.values()
    elif isinstance(j, list):
        children = j
    else:
        return None
    for c in children:
        found = _find_key(c, key)
        if found is not None:
            return found
    return None


def _offset_urls(st, sid, bin_):
    """Where a subordinate station's offsets may be: the link the station
    listing gives, then the documented address with and without its bin."""
    urls = []
    link = st.get("currentpredictionoffsets")
    if isinstance(link, dict):
        link = link.get("self")
    if isinstance(link, str) and link.startswith("http"):
        urls.append(link)
    base = f"{MDAPI}/stations/{sid}/currentpredictionoffsets.json"
    if bin_ not in (None, ""):
        urls.append(f"{base}?bin={bin_}")
    urls.append(base)
    return list(dict.fromkeys(urls))


def _shape(j, depth=0):
    """A short picture of a reply's keys, for the build log."""
    if isinstance(j, dict) and depth < 2:
        return "{" + ", ".join(f"{k}: {_shape(v, depth + 1)}"
                               for k, v in list(j.items())[:12]) + "}"
    if isinstance(j, list):
        return f"[{len(j)} x {_shape(j[0], depth + 1) if j else ''}]"
    return type(j).__name__


def parse_harcon(j, bin_=None):
    """{our constituent name: (amplitude m/s, Greenwich phase deg)} and the
    major-axis direction (degrees true, towards) from a harcon.json reply,
    or None if it has no constants. Only one depth bin is used: [bin_], or
    the first one listed if that isn't given or isn't there."""
    rows = (j or {}).get("HarmonicConstituents") or []
    if not rows:
        return None
    bins = [r.get("binNbr") for r in rows if r.get("binNbr") is not None]
    if bins:
        want = bin_ if bin_ is not None and any(
            str(b) == str(bin_) for b in bins) else bins[0]
        rows = [r for r in rows if str(r.get("binNbr")) == str(want)]
    factor = speed_factor(j.get("units"))
    out, azi = {}, None
    for r in rows:
        name = str(r.get("constituentName", "")).strip().upper()
        name = NAME_MAP.get(name, name)
        amp = r.get("majorAmplitude")
        phase = r.get("majorPhaseGMT")  # not majorPhase: local time
        if amp is None or phase is None:
            continue
        if azi is None and r.get("azi") is not None:
            azi = float(r["azi"])
        if float(amp) != 0:
            out[name] = (float(amp) * factor, float(phase) % 360)
    if not out or azi is None:
        return None
    return out, azi


def subordinate(ref, offsets):
    """Constants for a subordinate station from its reference station's
    [ref] ((constants, azimuth)) and NOAA's offsets: speeds scaled by the
    mean of the flood and ebb factors, timing shifted by the mean of the
    four time adjustments, along the station's own flood direction."""
    from build_tides import CONSTITUENTS, speeds
    # Only the constituents the packs carry: NOAA also lists some (M1, RHO)
    # that our tide maths doesn't know, and those are dropped later anyway.
    cons = {n: v for n, v in ref[0].items() if n in CONSTITUENTS}
    amp = [offsets.get(k) for k in ("mfcAmpAdj", "mecAmpAdj")]
    amp = [float(a) for a in amp if a not in (None, "")]
    factor = sum(amp) / len(amp) if amp else 1.0
    mins = [offsets.get(k) for k in ("mfcTimeAdjMin", "sbeTimeAdjMin",
                                     "mecTimeAdjMin", "sbfTimeAdjMin")]
    mins = [float(m) for m in mins if m not in (None, "")]
    shift_h = (sum(mins) / len(mins) / 60) if mins else 0.0
    names = list(cons)
    sp = dict(zip(names, speeds(names))) if names else {}
    out = {n: (a * factor, (g + sp[n] * shift_h) % 360)
           for n, (a, g) in cons.items()}
    flood = offsets.get("meanFloodDir")
    return out, float(flood) if flood not in (None, "") else ref[1]


def fetch_area(key, check=False):
    from areas import AREAS
    w, s, e, n = AREAS[key]["bounds"]
    listing = _get(f"{MDAPI}/stations.json?type=currentpredictions")
    found, seen = [], set()
    for st in (listing or {}).get("stations", []):
        if st.get("id") in seen:
            continue  # listed once per depth: the first is the default
        if s <= float(st.get("lat", 99)) <= n and w <= float(st.get("lng", 999)) <= e:
            seen.add(st.get("id"))
            found.append(st)
    print(f"{key}: {len(found)} current prediction stations in the box")
    refs = {}
    out, skipped = [], {}
    for st in found:
        sid, kind = st["id"], st.get("type", "")
        bin_ = st.get("currbin")
        rec = {"id": sid, "name": st.get("name", ""),
               "lat": round(float(st["lat"]), 5),
               "lon": round(float(st["lng"]), 5),
               "bin": bin_, "depthFeet": st.get("depth")}
        try:
            if kind == "H":
                q = f"?bin={bin_}" if bin_ not in (None, "") else ""
                h = parse_harcon(_get(
                    f"{MDAPI}/stations/{sid}/harcon.json{q}"), bin_)
                if h is None:
                    if "no constants" not in skipped:
                        print(f"  {sid}: no usable constants")
                    skipped["no constants"] = skipped.get("no constants", 0) + 1
                    continue
                rec["kind"] = "harmonic"
            elif kind == "S":
                reply = None
                for url in _offset_urls(st, sid, bin_):
                    reply = _get(url)
                    if _find_key(reply, "refStationId"):
                        break
                off = _find_key(reply, "refStationId") or {}
                ref_id = off.get("refStationId")
                if not ref_id:
                    if "no reference" not in skipped:
                        print(f"  {sid}: no reference station in {_shape(reply)}")
                    skipped["no reference"] = skipped.get("no reference", 0) + 1
                    continue
                ref_bin = off.get("refStationBin")
                rk = (ref_id, ref_bin)
                if rk not in refs:
                    q = f"?bin={ref_bin}" if ref_bin not in (None, "") else ""
                    refs[rk] = parse_harcon(_get(
                        f"{MDAPI}/stations/{ref_id}/harcon.json{q}"), ref_bin)
                if refs[rk] is None:
                    skipped["reference has no constants"] = \
                        skipped.get("reference has no constants", 0) + 1
                    continue
                h = subordinate(refs[rk], off)
                rec["kind"] = "subordinate"
                rec["ref"] = ref_id
            else:
                skipped["weak and variable"] = skipped.get("weak and variable", 0) + 1
                continue
        except (RuntimeError, ValueError) as ex:
            print(f"  {sid}: skipped ({ex})")
            skipped["error"] = skipped.get("error", 0) + 1
            continue
        cons, towards = h
        rec["towards"] = round(towards, 1)
        rec["constituents"] = {k: [round(a, 4), round(g, 2)]
                               for k, (a, g) in sorted(cons.items())}
        out.append(rec)
    print(f"  kept {len(out)} ({sum(r['kind'] == 'harmonic' for r in out)} "
          f"harmonic), skipped: {skipped or 'none'}")
    data = {
        "area": key, "source": SOURCE, "builder": BUILDER,
        "fetched": datetime.date.today().isoformat(),
        "credit": CREDIT, "units": "m/s, degrees",
        "note": ("Major-axis constants (towards = flood direction, degrees "
                 "true). Subordinate stations converted from NOAA's offsets "
                 "(mean of flood and ebb)."),
        "stations": out,
    }
    if check and out:
        compare_with_noaa(data)
    return data


def predict(station, times):
    """Our prediction along the station's flood direction (knots) at
    [times] (numpy datetime64, UTC), from its constants."""
    from build_tides import CONSTITUENTS, fuv
    names = [k for k in station["constituents"] if k in CONSTITUENTS]
    F, VU = fuv(times, names, station["lat"])
    v = np.zeros(len(times))
    for k, nm in enumerate(names):
        a, g = station["constituents"][nm]
        # fuv gives the whole angle at each time (V + u): no speed term.
        v += F[:, k] * a * np.cos(np.radians(VU[:, k] - g))
    return v / KNOT


def compare_with_noaa(data, how_many=3):
    """Print how far our predictions are from NOAA's own over two days."""
    start = datetime.date.today() + datetime.timedelta(days=2)
    stop = start + datetime.timedelta(days=2)
    tried = 0
    for st in data["stations"]:
        if tried >= how_many:
            break
        q = (f"{DATAAPI}?begin_date={start:%Y%m%d}&end_date={stop:%Y%m%d}"
             f"&station={st['id']}&product=currents_predictions&time_zone=gmt"
             f"&interval=30&units=english&format=json&application=area_pack_builder")
        if st.get("bin") not in (None, ""):
            q += f"&bin={st['bin']}"
        try:
            j = _get(q, tries=2)
        except RuntimeError as ex:
            print(f"  check {st['id']}: {ex}")
            continue
        rows = ((j or {}).get("current_predictions") or {}).get("cp") or []
        if not rows:
            print(f"  check {st['id']}: NOAA gave no predictions")
            continue
        tried += 1
        times = np.array([np.datetime64(r["Time"].replace(" ", "T")) for r in rows])
        theirs = np.array([float(r.get("Velocity_Major", 0)) for r in rows])
        ours = predict(st, times)
        rms = float(np.sqrt(np.mean((ours - theirs) ** 2)))
        peak = float(np.max(np.abs(theirs)))
        print(f"  check {st['id']} {st['name'][:40]} ({st['kind']}): "
              f"NOAA peak {peak:.2f} kn, ours peak "
              f"{float(np.max(np.abs(ours))):.2f} kn, RMS difference {rms:.2f} kn")


def path_for(key):
    return os.path.join(FOLDER, f"{key}.json")


def load(key):
    """The stations file for an area, or None."""
    p = path_for(key)
    if not os.path.exists(p):
        return None
    with open(p) as f:
        return json.load(f)


# ------------------------------------------------------------------ packing

def station_constants(station, names):
    """(len(names), 4) array: east amplitude, east phase, north amplitude,
    north phase, for our constituent list [names]."""
    t = math.radians(station["towards"])
    se, sn = math.sin(t), math.cos(t)
    out = np.zeros((len(names), 4))
    for k, nm in enumerate(names):
        c = station["constituents"].get(nm)
        if not c:
            continue
        a, g = c
        for j, part in ((0, se), (2, sn)):
            amp = a * abs(part)
            out[k, j] = amp
            out[k, j + 1] = g if part >= 0 else (g + 180) % 360
    return out


def water_distances(water, dx, dy, seeds, reach):
    """For each water square, the two nearest seeds through water:
    (d1, s1, d2, s2) arrays (inf / -1 where none within [reach] metres).
    [seeds] is a list of (row, col). Eight-way steps."""
    rows, cols = water.shape
    d1 = np.full(water.shape, np.inf)
    d2 = np.full(water.shape, np.inf)
    s1 = np.full(water.shape, -1, int)
    s2 = np.full(water.shape, -1, int)
    diag = math.hypot(dx, dy)
    steps = [(-1, 0, dy), (1, 0, dy), (0, -1, dx), (0, 1, dx),
             (-1, -1, diag), (-1, 1, diag), (1, -1, diag), (1, 1, diag)]
    for si, (r0, c0) in enumerate(seeds):
        best = {(r0, c0): 0.0}
        heap = [(0.0, r0, c0)]
        while heap:
            d, r, c = heapq.heappop(heap)
            if d > best.get((r, c), math.inf):
                continue
            # Keep the two nearest stations per square.
            if d < d1[r, c]:
                d2[r, c], s2[r, c] = d1[r, c], s1[r, c]
                d1[r, c], s1[r, c] = d, si
            elif d < d2[r, c] and s1[r, c] != si:
                d2[r, c], s2[r, c] = d, si
            for dr, dc, step in steps:
                rr, cc = r + dr, c + dc
                if not (0 <= rr < rows and 0 <= cc < cols) or not water[rr, cc]:
                    continue
                nd = d + step
                if nd <= reach and nd < best.get((rr, cc), math.inf):
                    best[(rr, cc)] = nd
                    heapq.heappush(heap, (nd, rr, cc))
    return d1, s1, d2, s2


def weights(d1, d2, full=STATION_FULL_M, reach=STATION_REACH_M):
    """Each of the two nearest stations' share of the stream (0-1)."""
    share = np.clip((reach - d1) / (reach - full), 0, 1)
    with np.errstate(divide="ignore", invalid="ignore"):
        i1 = 1 / np.maximum(d1, 200.0) ** 2
        i2 = np.where(np.isfinite(d2), 1 / np.maximum(d2, 200.0) ** 2, 0)
        w1 = share * i1 / (i1 + i2)
        w2 = share * i2 / (i1 + i2)
    w1 = np.where(np.isfinite(d1), w1, 0)
    w2 = np.where(np.isfinite(d1), w2, 0)
    return w1, w2


def snap(water, r, c, squares=SNAP_SQUARES):
    """(row, col) of the nearest water square within [squares], or None."""
    rows, cols = water.shape
    if 0 <= r < rows and 0 <= c < cols and water[r, c]:
        return r, c
    best = None
    for dr in range(-squares, squares + 1):
        for dc in range(-squares, squares + 1):
            rr, cc = r + dr, c + dc
            if 0 <= rr < rows and 0 <= cc < cols and water[rr, cc]:
                d = dr * dr + dc * dc
                if best is None or d < best[0]:
                    best = (d, rr, cc)
    return None if best is None else best[1:]


def _varint(n, out):
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return


def add_stations(tides, chart, data, verbose=True):
    """The tide constants [tides] (bytes, with the narrow-streams grid
    already added) with NOAA's current stations [data] added. [chart] as
    read by check_pack.read()."""
    import narrow_streams
    meta, end, z0, _ = narrow_streams.read_tides(tides)
    det = meta.get("detail")
    if not det:
        raise ValueError("the narrow-streams grid must be added first")
    if "stations" in meta:
        raise ValueError("these tide constants already have stations")
    g = narrow_streams.Grid(chart, meta, z0)
    if (g.rows, g.cols) != (det["rows"], det["cols"]):
        raise ValueError("chart and narrow-streams grid don't match")
    names = [c["name"] for c in meta["constituents"]]
    seeds, kept = [], []
    for st in data.get("stations", []):
        r = int((st["lat"] - g.s) / g.dlat)
        c = int((st["lon"] - g.w) / g.dlon)
        rc = snap(g.water, r, c)
        if rc is None:
            continue
        seeds.append(rc)
        kept.append(st)
    if not kept:
        if verbose:
            print("NOAA currents: no stations in water in this area")
        return tides
    used = sorted({names.index(k) for st in kept for k in st["constituents"]
                   if k in names})
    d1, s1, d2, s2 = water_distances(g.water, g.dx, g.dy, seeds, STATION_REACH_M)
    w1, w2 = weights(d1, d2)
    body = bytearray()
    for st in kept:
        body += struct.pack("<ff", st["lat"], st["lon"])
        k4 = station_constants(st, names)[used]
        body += k4.astype("<f2").tobytes()
    recs = bytearray()
    prev, ncells = -1, 0
    q1 = np.rint(w1 * 255).astype(int)
    q2 = np.rint(w2 * 255).astype(int)
    for i in np.flatnonzero((q1 > 0).ravel()):
        r, c = divmod(int(i), g.cols)
        parts = [(int(s1[r, c]), int(q1[r, c]))]
        if q2[r, c] > 0 and s2[r, c] >= 0:
            parts.append((int(s2[r, c]), int(q2[r, c])))
        total = sum(w for _, w in parts)
        if total > 255:  # rounding: never more than the whole stream
            parts[0] = (parts[0][0], parts[0][1] - (total - 255))
        _varint(int(i) - prev, recs)
        prev = int(i)
        recs.append(len(parts))
        for s, w in parts:
            _varint(s, recs)
            recs.append(w)
        ncells += 1
    meta["stations"] = {
        "builder": BUILDER, "source": SOURCE, "credit": data.get("credit", CREDIT),
        "fetched": data.get("fetched"), "count": len(kept), "cells": ncells,
        "constituents": used, "full": STATION_FULL_M, "reach": STATION_REACH_M,
    }
    m = json.dumps(meta).encode()
    old_n, = struct.unpack_from("<I", tides, 8)
    out = b"SFTIDE01" + struct.pack("<I", len(m)) + m + tides[12 + old_n:] \
        + bytes(body) + bytes(recs)
    if verbose:
        print(f"NOAA currents: {len(kept)} stations, {ncells} squares, "
              f"{(len(body) + len(recs)) // 1024} KB")
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("area")
    f.add_argument("--check", action="store_true")
    f.add_argument("--if-missing", action="store_true")
    s = sub.add_parser("show")
    s.add_argument("area")
    a = p.parse_args()
    if a.cmd == "show":
        d = load(a.area)
        for st in (d or {}).get("stations", []):
            m2 = st["constituents"].get("M2", [0, 0])[0] / KNOT
            print(f"{st['id']:10} {st['kind']:11} {st['lat']:9.4f} {st['lon']:10.4f} "
                  f"M2 {m2:4.2f} kn towards {st['towards']:5.1f}  {st['name']}")
        return
    if a.if_missing and os.path.exists(path_for(a.area)):
        print(f"{a.area}: NOAA current stations already fetched")
        return
    data = fetch_area(a.area, a.check)
    if not data.get("stations"):
        # Don't write an empty file: --if-missing would then never try
        # again. The pack is built with the model's streams only.
        sys.exit(f"{a.area}: no usable NOAA current stations; nothing written")
    os.makedirs(FOLDER, exist_ok=True)
    with open(path_for(a.area), "w") as fh:
        json.dump(data, fh, indent=1)
    print("wrote", path_for(a.area))


if __name__ == "__main__":
    main()
