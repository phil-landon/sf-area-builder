"""The half hour put right in the tides from Iberia's and the world's models.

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
import half_hour  # noqa: E402
import narrow_streams  # noqa: E402

NAMES = ["O1", "M2", "M4"]
SQUARE = [[0.1, 350.0, 0.01, 10.0, 0.02, 20.0],
          [1.5, 355.0, 0.5, 60.0, 0.25, 200.0],
          [0.1, 40.0, 0.05, 340.0, 0.04, 90.0]]


def tides(source="global", **more):
    """One square of land, then one of sea."""
    meta = {"tideSource": source, "rows": 1, "cols": 2, "nodeMonths": 1,
            "constituents": [{"name": n, "speed": float(s)} for n, s in
                             zip(NAMES, build_tides.speeds(NAMES))], **more}
    m = json.dumps(meta).encode()
    return (b"SFTIDE01" + struct.pack("<I", len(m)) + m
            + np.arange(6, dtype="<f4").tobytes()
            + b"\0\1" + struct.pack("<f", 2.5)
            + np.array(SQUARE, "<f2").tobytes())


def curve(per, k, hours):
    """The height (k 0), or the stream east (2) or north (4)."""
    s = build_tides.speeds(NAMES)
    return sum(per[i, k] * np.cos(np.radians(s[i] * hours - per[i, k + 1]))
               for i in range(len(NAMES)))


class HalfHour(unittest.TestCase):
    def test_height_and_streams_come_half_an_hour_later(self):
        _, _, _, before = narrow_streams.read_tides(tides())
        meta, _, z0, after = narrow_streams.read_tides(
            half_hour.apply(tides(), verbose=False))
        t = np.arange(0, 60, 0.25)
        for k in (0, 2, 4):
            np.testing.assert_allclose(curve(after[0, 1], k, t + 0.5),
                                       curve(before[0, 1], k, t), atol=0.005)
        self.assertEqual(meta["minutesAdded"], 30)
        self.assertEqual(z0[0, 1], 2.5)
        self.assertTrue(np.isnan(z0[0, 0]))

    def test_never_twice(self):
        once = half_hour.apply(tides("ibi"), verbose=False)
        self.assertNotEqual(once, tides("ibi"))
        self.assertEqual(half_hour.apply(once, verbose=False), once)

    def test_the_north_west_shelf_is_right_as_it_is(self):
        self.assertEqual(half_hour.apply(tides("nws"), False), tides("nws"))

    def test_refuses_tides_with_finer_streams(self):
        with self.assertRaises(ValueError):
            half_hour.apply(tides(detail={}), verbose=False)


if __name__ == "__main__":
    unittest.main()
