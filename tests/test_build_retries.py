"""Busy servers and awkward coastlines must not stop a square building.

Run from the repo root:  python3 -m unittest discover tests
Needs numpy, shapely and the chart pack's own requirements.
"""

import os
import sys
import unittest
from unittest import mock

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
for sub in ("tide_pack", "chart_pack", "area_pack"):
    sys.path.insert(0, os.path.join(ROOT, sub))

try:
    import build_chart_pack as bcp  # noqa: E402
    import build_basemap as bb  # noqa: E402
    from shapely.geometry import (GeometryCollection, LineString,  # noqa: E402
                                  Point, box)
except ImportError as e:  # pragma: no cover - missing build requirements
    bcp = None
    MISSING = str(e)


@unittest.skipIf(bcp is None, "build requirements not installed")
class DepthRetryTest(unittest.TestCase):
    def setUp(self):
        self.sleep = mock.patch.object(bcp.time, "sleep").start()
        self.addCleanup(mock.patch.stopall)

    def test_a_failed_source_is_tried_again(self):
        calls = []

        def layer(source, bounds, low, land=None, water_level_m=0.0):
            calls.append(1)
            if len(calls) < 3:
                raise OSError("HTTP Error 502: Bad Gateway")
            return b"layer"

        with mock.patch.object(bcp, "depth_layer", layer):
            got = bcp.fetch_layer("gebco", (0, 0, 1, 1), 3.0, others=0)
        self.assertEqual(got, b"layer")
        self.assertEqual(len(calls), 3)
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list],
                         list(bcp.RETRY_WAITS))

    def test_left_out_when_another_source_is_there(self):
        with mock.patch.object(bcp, "depth_layer",
                               side_effect=OSError("502")):
            self.assertIsNone(
                bcp.fetch_layer("emodnet", (0, 0, 1, 1), 3.0, others=1))

    def test_raises_when_it_is_the_only_source(self):
        with mock.patch.object(bcp, "depth_layer",
                               side_effect=OSError("502")):
            with self.assertRaises(OSError):
                bcp.fetch_layer("gebco", (0, 0, 1, 1), 3.0, others=0)


@unittest.skipIf(bcp is None, "build requirements not installed")
class LandShapeTest(unittest.TestCase):
    def test_stray_lines_and_points_are_dropped(self):
        mixed = GeometryCollection([box(0, 0, 1, 1),
                                    LineString([(2, 2), (3, 3)]),
                                    Point(5, 5)])
        self.assertIsNone(mixed.boundary)  # what broke the builds
        got = bb._areas_only(mixed)
        self.assertEqual(got.geom_type, "Polygon")
        self.assertIsNotNone(got.boundary)

    def test_only_lines_gives_empty_land(self):
        got = bb._areas_only(box(0, 0, 1, 1).intersection(box(1, 0, 2, 1)))
        self.assertTrue(got.is_empty)
        self.assertIsNotNone(got.boundary)

    def test_polygons_pass_through(self):
        b = box(0, 0, 1, 1)
        self.assertIs(bb._areas_only(b), b)


@unittest.skipIf(bcp is None, "build requirements not installed")
class DepthBandTest(unittest.TestCase):
    def test_self_crossing_outline_still_smooths(self):
        from shapely.geometry import Polygon
        # A bow tie: its outline crosses itself, as a simplified depth
        # band's can (the failure behind n40e016, n45e028, n53e007).
        bowtie = Polygon([(0, 0), (1, 1), (1, 0), (0, 1)])
        self.assertFalse(bowtie.is_valid)
        got = bb.smooth_band(bowtie, 0.01, box(-1, -1, 2, 2))
        self.assertTrue(got.is_valid)
        self.assertGreater(got.area, 0.3)

    def test_hole_outside_its_shell(self):
        from shapely.geometry import Polygon
        # A hole outside the shell ("unable to assign free hole", n57w135).
        bad = Polygon([(0, 0), (1, 0), (1, 1), (0, 1)],
                      [[(2, 2), (3, 2), (3, 3), (2, 3)]])
        got = bb.smooth_band(bad, 0.01, box(-1, -1, 4, 4))
        self.assertTrue(got.is_valid)

    def test_plain_band_is_kept(self):
        got = bb.smooth_band(box(0, 0, 1, 1), 0.01, box(-1, -1, 2, 2))
        self.assertAlmostEqual(got.area, 1.0, places=2)


if __name__ == "__main__":
    unittest.main()
