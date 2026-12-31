"""Harbours with a tide of their own (harbour_tides.py and its maker).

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
import harbour_tides as own  # noqa: E402
import make_harbour_tides as maker  # noqa: E402

NAMES = ["O1", "M2", "S2", "M4", "M6"]


def tides(names=NAMES, west=1.0):
    meta = {"west": west, "south": 52.0, "east": west + 1, "north": 53.0,
            "credit": "Model.", "constituents": [{"name": n} for n in names]}
    m = json.dumps(meta).encode()
    return b"SFTIDE01" + struct.pack("<I", len(m)) + m + b"the squares"


def header(b):
    n, = struct.unpack_from("<I", b, 8)
    return json.loads(b[12:12 + n]), b[12 + n:]


TABLE = {"credit": "The gauge's credit.", "harbours": [
    {"name": "Quay", "area": [[52.5, 1.5, 700]], "z0": 1.5,
     "waves": {"M2": [0.8, 200.0], "M4": [0.1, 30.0]}}]}


class Apply(unittest.TestCase):
    def test_puts_the_harbour_in_the_header_and_leaves_the_rest(self):
        meta, rest = header(own.apply(tides(), TABLE, verbose=False))
        h, = meta["harbours"]
        self.assertEqual(h["waves"], [0, 0, 0.8, 200.0, 0, 0, 0.1, 30.0, 0, 0])
        self.assertEqual(h["z0"], 1.5)
        self.assertEqual(meta["credit"], "Model. The gauge's credit.")
        self.assertEqual(rest, b"the squares")

    def test_an_area_without_one_is_unchanged(self):
        self.assertEqual(own.apply(tides(west=5.0), TABLE, False),
                         tides(west=5.0))

    def test_a_harbour_over_the_edge_is_in_both_areas(self):
        # 700 m reaches about 0.0103 degrees of longitude here.
        table = json.loads(json.dumps(TABLE))
        table["harbours"][0]["area"] = [[52.5, 2.005, 700]]
        for west in (1.0, 2.0):
            meta, _ = header(own.apply(tides(west=west), table, False))
            self.assertIn("harbours", meta)

    def test_twice_is_the_same_as_once(self):
        once = own.apply(tides(), TABLE, False)
        self.assertEqual(own.apply(once, TABLE, False), once)

    def test_the_real_harbours_make_sense(self):
        with open(own.HARBOURS) as f:
            table = json.load(f)
        self.assertIn("Open Government Licence", table["credit"])
        self.assertEqual([h["name"] for h in table["harbours"]],
                         [h[0] for h in maker.HARBOURS])
        for h in table["harbours"]:
            size = {n: a for n, (a, _) in h["waves"].items()}
            self.assertEqual(max(size, key=size.get), "M2", h["name"])
            # The mean is above the lowest tide by about the big waves' sum.
            self.assertGreater(h["z0"], size["M2"] + size["S2"])
            self.assertLess(h["z0"], sum(size.values()))
            for lat, lon, metres in h["area"]:
                self.assertLess(np.hypot(lat - h["gauge"][0],
                                         lon - h["gauge"][1]), 0.05)
                self.assertLessEqual(metres, 2000)


class Fit(unittest.TestCase):
    def test_finds_how_the_tide_changes_on_its_way_in(self):
        times = np.datetime64("2026-12-01T00:00") + np.arange(
            0, 28 * 1440, 15).astype("timedelta64[m]")
        speeds = build_tides.speeds(NAMES)
        sea = np.array([.05, 1.0, .3, .1, .02], complex)
        river = sea * np.array([1, .8 * np.exp(-1j), .8 * np.exp(-1j), 1.5, 1])
        e = maker.turning(times, NAMES, 52.0)
        noise = np.random.default_rng(1).normal(0, .1, len(times))
        got = maker.fit(e, 4.2 + (e @ river).real + noise, speeds, sea)
        np.testing.assert_allclose(got, river, atol=.02)
        # And its high waters are where they should be, not at sea's times.
        levels = (e @ river).real
        self.assertLess(maker.minutes_out(times, levels, e, got), 5)
        self.assertGreater(maker.minutes_out(times, levels, e, sea), 40)


if __name__ == "__main__":
    unittest.main()
