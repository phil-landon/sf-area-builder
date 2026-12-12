"""Make the app's test fixture for NOAA current stations.

Writes OUT_DIR/synth_stations.sftide (the small synth.sftide
with an empty narrow-streams grid and two made-up stations added by
noaa_currents.add_stations) and synth_stations_expected.json (NOAA-style
predictions at the first station from noaa_currents.predict, in knots
along its flood direction), so the app's tides test checks the Dart
reader against the Python maths. Run from the repo root after changing
the format, then copy both files into the app's test fixtures:
    python3 tests/make_station_fixture.py [OUT_DIR]
OUT_DIR defaults to tests/fixtures/.
Needs numpy and utide.
"""

import json
import os
import struct
import sys

import numpy as np

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "tide_pack"))
sys.path.insert(0, os.path.join(ROOT, "chart_pack"))
import noaa_currents as nc  # noqa: E402
import narrow_streams  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures")
OUT = sys.argv[1] if len(sys.argv) > 1 else FIX

STATIONS = {"credit": "Test credit (NOAA)", "fetched": "2026-12-08", "stations": [
    {"id": "T1", "name": "Middle", "lat": 50.75, "lon": -1.30, "kind": "harmonic",
     "towards": 60.0,
     "constituents": {"M2": [1.2, 95.0], "S2": [0.4, 140.0], "K1": [0.05, 200.0],
                      "M4": [0.15, 30.0]}},
    {"id": "T2", "name": "East", "lat": 50.75, "lon": -1.20, "kind": "subordinate",
     "towards": 300.0, "constituents": {"M2": [0.6, 120.0]}},
]}


def main():
    tides = open(os.path.join(FIX, "synth.sftide"), "rb").read()
    meta, end, z0, _ = narrow_streams.read_tides(tides)
    # A plain chart: all water, 0.002 degree squares, so the detail grid
    # (3 x 3 chart squares) is 0.006 degrees.
    w, s, e, n = meta["west"], meta["south"], meta["east"], meta["north"]
    step = 0.002
    cols, rows = int(round((e - w) / step)), int(round((n - s) / step))
    land = np.zeros((rows, cols), np.uint8)
    chart = ({}, (w, s, w + cols * step, s + rows * step), land, [])
    g = narrow_streams.Grid(chart, meta, z0)
    meta["detail"] = {"builder": "test", "west": g.w, "south": g.s, "east": g.e,
                      "north": g.n, "cols": g.cols, "rows": g.rows,
                      "scaled": 0, "harbour": 0}
    m = json.dumps(meta).encode()
    old_n, = struct.unpack_from("<I", tides, 8)
    with_detail = b"SFTIDE01" + struct.pack("<I", len(m)) + m + tides[12 + old_n:end]
    out = nc.add_stations(with_detail, chart, STATIONS)
    with open(os.path.join(OUT, "synth_stations.sftide"), "wb") as f:
        f.write(out)
    st = STATIONS["stations"][0]
    times = np.arange(np.datetime64("2026-06-15T00:00"),
                      np.datetime64("2026-06-16T00:00"), np.timedelta64(90, "m"))
    knots = nc.predict(st, times)
    expected = [{"time": str(t) + ":00Z", "lat": st["lat"], "lon": st["lon"],
                 "towards": st["towards"], "knots": float(k)}
                for t, k in zip(times, knots)]
    with open(os.path.join(OUT, "synth_stations_expected.json"), "w") as f:
        json.dump(expected, f, indent=1)
    print("wrote", len(out), "bytes and", len(expected), "expected values")


if __name__ == "__main__":
    main()
