"""Outlines that gather islands are not land.

An archipelago outline (OpenStreetMap place=archipelago, listed by Overture
as land) takes in all the sea between its islands. The land mask once
marked whole squares of open sea around the islands as land, and the
upside-down check then refused their depths. Both the chart builder and
the map now skip those outlines.

Run from the repo root:  python3 -m unittest discover tests
"""

import contextlib
import io
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
for sub in ("tide_pack", "chart_pack", "area_pack"):
    sys.path.insert(0, os.path.join(ROOT, sub))

from shapely import wkb  # noqa: E402
from shapely.geometry import box  # noqa: E402


def load(module):
    """Import [module], standing in for map tools that aren't installed
    (the tests run without pyarrow). The stand-ins stay, so that numpy
    and the others are imported once only."""
    for name in ("pyarrow", "pyarrow.compute", "pyarrow.dataset",
                 "pyarrow.fs"):
        try:
            __import__(name)
        except ImportError:
            sys.modules.setdefault(name, mock.MagicMock())
    return __import__(module)


SQUARE = (-77.0, 23.0, -76.0, 24.0)  # Southeast of Nassau, mostly sea
ISLAND = box(-76.9, 23.5, -76.8, 23.6)
OUTLINE = box(-80.7, 20.7, -72.4, 27.5)  # like "The Bahamas"


class ChartLandTest(unittest.TestCase):
    def setUp(self):
        self.bcp = load("build_chart_pack")

    def pick(self, rows):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            shapes = list(self.bcp.pick_land(rows, SQUARE))
        return shapes, out.getvalue()

    def test_an_archipelago_outline_is_not_land(self):
        shapes, _ = self.pick([
            ("land", "archipelago", {"primary": "The Bahamas"}, OUTLINE.wkb),
            ("land", "island", {"primary": "Cay"}, ISLAND.wkb),
        ])
        self.assertEqual([s.bounds for s in shapes], [ISLAND.bounds])

    def test_land_rock_sand_and_wetland_still_count(self):
        for sub, cls in (("land", "land"), ("land", "islet"),
                         ("rock", "bare_rock"), ("sand", "beach"),
                         ("wetland", "wetland")):
            self.assertTrue(self.bcp.is_no_go(sub, cls), (sub, cls))
        for sub, cls in (("land", "archipelago"), ("reef", "reef"),
                         ("grass", "grass")):
            self.assertFalse(self.bcp.is_no_go(sub, cls), (sub, cls))

    def test_a_named_shape_over_the_whole_square_is_warned_about(self):
        # A class not on the skip list that covers the whole square: kept,
        # but the log says so.
        _, log = self.pick([("land", "island", {"primary": "Big"},
                             OUTLINE.wkb)])
        self.assertIn("::warning::", log)
        self.assertIn("island: Big", log)

    def test_coastline_land_and_small_islands_are_not_warned_about(self):
        _, log = self.pick([
            ("land", "land", None, box(*SQUARE).wkb),
            ("land", "island", {"primary": "Cay"}, ISLAND.wkb),
        ])
        self.assertEqual(log, "")


class MapLandTest(unittest.TestCase):
    def test_the_map_skips_archipelago_outlines_too(self):
        bm = load("build_basemap")
        table = {"subtype": ["land", "land"],
                 "class": ["archipelago", "island"],
                 "geometry": [OUTLINE.wkb, ISLAND.wkb]}
        empty = {"subtype": [], "class": [], "geometry": [], "names": []}

        def fake(path, bounds, columns):
            return table if path == "theme=base/type=land/" else empty

        with mock.patch.object(bm, "_overture", side_effect=fake):
            result = bm.read_overture(SQUARE)
        land = result[0]
        self.assertEqual([g.bounds for g in land], [ISLAND.bounds])

    def test_both_builders_skip_the_same_classes(self):
        self.assertEqual(load("build_basemap").NOT_LAND_CLASSES,
                         load("build_chart_pack").NOT_LAND_CLASSES)


if __name__ == "__main__":
    unittest.main()
