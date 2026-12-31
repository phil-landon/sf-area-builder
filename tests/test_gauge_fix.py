"""The North West Shelf tides put right from tide gauges (gauge_fix.py).

Run from the repo root:  python3 -m unittest discover tests
"""

import json
import os
import struct
import sys
import unittest

import numpy as np

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "tide_pack"))
import build_tides  # noqa: E402
import gauge_fix as fix  # noqa: E402
import narrow_streams  # noqa: E402

NAMES = ["M2", "N2", "NU2", "S2", "M4"]
ROWS, COLS = 3, 7


def tides(source="nws", extra=b"after the squares"):
    """A small file: every square the same tide, one square of land."""
    meta = {"tideSource": source, "source": "Model.", "credit": "Model credit.",
            "west": 0.0, "south": 50.0, "east": 0.7, "north": 50.3,
            "cols": COLS, "rows": ROWS, "nodeStart": "2025-01",
            "nodeMonths": 1,
            "constituents": [{"name": n, "speed": float(s)} for n, s in
                             zip(NAMES, build_tides.speeds(NAMES))]}
    m = json.dumps(meta).encode()
    b = b"SFTIDE01" + struct.pack("<I", len(m)) + m
    b += np.ones((1, len(NAMES), 2), "<f4").tobytes()
    cell = np.array([[2.0, 100, 1.0, 10, 0.5, 200], [0.4, 80, 0.2, 350, .1, 180],
                     [0.01, 5, 0.01, 5, 0.01, 5], [0.7, 150, 0.3, 60, .2, 250],
                     [0.1, 30, 0.05, 40, 0.05, 50]], "<f2")
    for i in range(ROWS * COLS):
        b += b"\x00" if i == 0 else (b"\x01" + struct.pack("<f", 3.0)
                                     + cell.tobytes())
    return b + extra


def sea(wall=False):
    wet = np.ones((ROWS, COLS), bool)
    wet[0, 0] = False
    if wall:
        wet[:, 3] = False
    return fix.Sea(50.05, 0.05, 0.1, 0.1, wet)


def turn(size, later):
    v = size * np.exp(-1j * np.radians(later))
    return [v.real, v.imag]


def gauge(lon, m2=(0.9, 7.0)):
    return {"id": "g", "at": [50.15, lon], "fix": {
        "M2": turn(*m2), "N2": turn(1, 4), "S2": [1, 0],
        "NU2": turn(0.2, 3), "M4": [0.05, 0.0]}}


class GaugeFixTest(unittest.TestCase):
    def test_the_square_at_a_gauge_gets_the_gauges_tide(self):
        out = fix.apply(tides(), [gauge(0.05)], sea(), verbose=False)
        meta, end, z0, per = narrow_streams.read_tides(out)
        c = per[1, 0]
        self.assertAlmostEqual(c[0, 0], 1.8, 2)     # M2: 0.9 as big
        self.assertAlmostEqual(c[0, 1], 107, 0)     # and 7 degrees later
        self.assertAlmostEqual(c[2, 0], 0.08, 2)    # NU2: a fifth of N2
        self.assertAlmostEqual(c[2, 1], 87, 0)      # after N2's own change
        m4 = 0.1 * np.exp(-1j * np.radians(30)) + 0.05
        self.assertAlmostEqual(c[4, 0], abs(m4), 2)
        self.assertEqual(meta["gaugeFix"]["gauges"], 1)
        self.assertIn("TICON-4", meta["credit"])
        self.assertTrue(np.isnan(z0[0, 0]))         # land stays land
        self.assertEqual(out[end:], b"after the squares")

    def test_streams_keep_their_speed_and_move_with_the_heights(self):
        _, _, _, per = narrow_streams.read_tides(
            fix.apply(tides(), [gauge(0.05)], sea(), verbose=False))
        c = per[1, 0]
        self.assertAlmostEqual(c[0, 2], 1.0, 2)
        self.assertAlmostEqual(c[0, 3], 17, 0)
        self.assertAlmostEqual(c[0, 5], 207, 0)
        self.assertAlmostEqual(c[4, 2], 0.05, 3)    # shallow waves left alone
        self.assertAlmostEqual(c[4, 3], 40, 0)

    def test_the_zero_is_worked_out_again(self):
        _, _, z0, per = narrow_streams.read_tides(
            fix.apply(tides(), [gauge(0.05)], sea(), verbose=False))
        c = per[1, 0]
        low = build_tides.lowest_astronomical_tide(
            np.zeros(1), c[:, 0:1], c[:, 1:2], NAMES, 50.15)
        self.assertAlmostEqual(z0[1, 0], -low[0], 2)
        self.assertLess(z0[1, 0], c[:, 0].sum() * 1.2)

    def test_a_gauge_counts_by_water_not_across_land(self):
        two = [gauge(0.05, (0.9, 20.0)), gauge(0.65, (0.9, 0.0))]
        s = sea()
        at = s.nodes([50.15, 50.15], [0.05, 0.65])
        self.assertAlmostEqual(
            s.distances(at[:1], at[1:])[0, 0],
            0.6 * fix.KM * np.cos(np.radians(50.15)), 1)
        self.assertEqual(sea(wall=True).distances(at[:1], at[1:])[0, 0],
                         np.inf)
        _, _, _, per = narrow_streams.read_tides(
            fix.apply(tides(), two, s, verbose=False))
        later = per[1, :, 0, 1] - 100
        self.assertTrue((np.diff(later) < 0).all(), later)

    def test_other_models_and_corrected_files_are_left_alone(self):
        other = tides("global")
        self.assertIs(fix.apply(other, [gauge(0.05)], sea()), other)
        once = fix.apply(tides(), [gauge(0.05)], sea(), verbose=False)
        self.assertIs(fix.apply(once, [gauge(0.05)], sea()), once)


class GaugeFileTest(unittest.TestCase):
    def test_the_gauges_stand_in_the_sea_and_are_reasonable(self):
        with open(fix.GAUGES) as f:
            gauges = json.load(f)["gauges"]
        self.assertGreater(len(gauges), 200)
        self.assertEqual(len({g["id"] for g in gauges}), len(gauges))
        at = fix.Sea.load().nodes([g["at"][0] for g in gauges],
                                  [g["at"][1] for g in gauges])
        self.assertTrue((at >= 0).all())
        m2 = [complex(*g["fix"]["M2"]) for g in gauges]
        self.assertLess(max(abs(abs(v) - 1) for v in m2), 0.351)
        # Copies whose owner allows no commercial use must never be here.
        self.assertEqual([g["id"] for g in gauges
                          if g["id"].endswith("-cmems")], [])

    def test_the_main_tide_comes_later_round_britain(self):
        with open(fix.GAUGES) as f:
            gauges = json.load(f)["gauges"]
        later = [-np.degrees(np.angle(complex(*g["fix"]["M2"])))
                 for g in gauges if "-gbr-" in g["id"]]
        self.assertGreater(np.median(later), 2)
        self.assertLess(np.median(later), 7)


if __name__ == "__main__":
    unittest.main()
