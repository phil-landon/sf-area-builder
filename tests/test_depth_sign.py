"""Heights and depths must never come out the wrong way round.

A square that is mostly land once had its whole sea marked as drying and
its land as deep water: the EMODnet reader guessed from the median value
whether the server sent heights or depths, assuming most of the box was
sea. Now EMODnet is always read as heights, and the chart builder refuses
any layer that reads deep where the land is.

Run from the repo root:  python3 -m unittest discover tests
Needs numpy, rasterio and the chart pack's own requirements.
"""

import io
import json
import os
import struct
import sys
import unittest
from unittest import mock

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
for sub in ("tide_pack", "chart_pack", "area_pack"):
    sys.path.insert(0, os.path.join(ROOT, sub))

try:
    import numpy as np  # noqa: E402
    import rasterio  # noqa: E402
    from rasterio.transform import from_bounds  # noqa: E402
    import build_chart_pack as bcp  # noqa: E402
    import depth_sources as ds  # noqa: E402
except ImportError as e:  # pragma: no cover - missing build requirements
    bcp = None
    MISSING = str(e)


def geotiff(elevation, bounds):
    """A GeoTIFF of [elevation] (north row first) over [bounds]."""
    rows, cols = elevation.shape
    buf = io.BytesIO()
    with rasterio.MemoryFile() as mem:
        with mem.open(driver="GTiff", width=cols, height=rows, count=1,
                      dtype="float32", crs="EPSG:4326", nodata=-9999.0,
                      transform=from_bounds(*bounds, cols, rows)) as dst:
            dst.write(elevation.astype("float32"), 1)
        buf.write(mem.read())
    return buf.getvalue()


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@unittest.skipIf(bcp is None, "build requirements not installed")
class EmodnetSignTest(unittest.TestCase):
    def fetch(self, elevation):
        bounds = (-4.5, 51.0, -3.0, 52.0)
        body = geotiff(elevation, bounds)
        with mock.patch.object(ds.urllib.request, "urlopen",
                               return_value=FakeResponse(body)):
            return ds.SOURCES["emodnet"].fetch(*bounds)

    def test_a_square_mostly_land_keeps_its_sea_deep(self):
        # Two thirds land at 100 m high, one third sea 40 m deep: the old
        # median guess read this as depths and turned it over.
        e = np.full((30, 30), 100.0)
        e[10:20, :] = -40.0
        g = self.fetch(e)
        self.assertAlmostEqual(float(g.depth[15, 5]), 40.0)
        self.assertAlmostEqual(float(g.depth[2, 5]), -100.0)

    def test_a_square_mostly_sea_too(self):
        e = np.full((30, 30), -25.0)
        e[:5, :] = 10.0
        g = self.fetch(e)
        self.assertAlmostEqual(float(g.depth[20, 5]), 25.0)
        self.assertAlmostEqual(float(g.depth[1, 5]), -10.0)


@unittest.skipIf(bcp is None, "build requirements not installed")
class UpsideDownCheckTest(unittest.TestCase):
    bounds = (0.0, 0.0, 1.0, 1.0)

    def land(self):
        # South row first: the northern half is land.
        land = np.zeros((100, 100), "uint8")
        land[50:, :] = 1
        return land

    def layer(self, sea, on_land):
        """A layer on its own 80 x 80 grid, south row first."""
        v = np.full((80, 80), sea, "uint8")
        v[40:, :] = on_land
        return v

    def test_right_way_up_passes(self):
        bcp.check_not_upside_down("emodnet", self.layer(255, 1), self.bounds,
                                  self.land(), self.bounds)

    def test_upside_down_is_refused(self):
        with self.assertRaises(bcp.UpsideDown):
            bcp.check_not_upside_down("emodnet", self.layer(1, 255),
                                      self.bounds, self.land(), self.bounds)

    def test_wide_drying_flats_are_not_upside_down(self):
        # A sea that mostly dries (a Wadden Sea square) with land that dries
        # too: fine.
        bcp.check_not_upside_down("emodnet", self.layer(1, 1), self.bounds,
                                  self.land(), self.bounds)

    def test_deep_land_readings_with_a_deep_sea_pass(self):
        # A square that is nearly all sea, whose few land readings are
        # deep (lagoons or harbours inside the land outline): the sea reads
        # deep, so the layer is the right way up.
        bcp.check_not_upside_down("emodnet", self.layer(255, 255),
                                  self.bounds, self.land(), self.bounds)

    def test_upside_down_with_too_little_sea_to_judge(self):
        # Nearly all land, read deep, with only a sliver of sea: judged on
        # the land alone.
        land = np.ones((100, 100), "uint8")
        land[0, 0] = 0
        with self.assertRaises(bcp.UpsideDown):
            bcp.check_not_upside_down("emodnet", self.layer(1, 255),
                                      self.bounds, land, self.bounds)

    def test_too_little_land_to_judge(self):
        land = np.zeros((100, 100), "uint8")
        land[99, 99] = 1
        bcp.check_not_upside_down("emodnet", self.layer(1, 255), self.bounds,
                                  land, self.bounds)

    def test_never_retried_or_left_out(self):
        sleep = mock.patch.object(bcp.time, "sleep").start()
        self.addCleanup(mock.patch.stopall)
        with mock.patch.object(bcp, "depth_layer",
                               side_effect=bcp.UpsideDown("turned over")):
            with self.assertRaises(bcp.UpsideDown):
                bcp.fetch_layer("emodnet", self.bounds, 3.0, others=1,
                                land=self.land())
        sleep.assert_not_called()


@unittest.skipIf(bcp is None, "build requirements not installed")
class SeaLevelTest(unittest.TestCase):
    """The Caspian's surface is ~29 m below the ocean's. GEBCO gives
    heights above the ocean's mean sea level, so its depths there must be
    measured from the Caspian's own surface: n47e049 and n47e051 (land
    20 m below the ocean's level) were refused as upside down, and the
    Caspian's 2 m shallows were published as 31 m deep."""

    bounds = (49.5, 47.0, 51.0, 48.0)

    def source(self, elevation):
        """A fake "msl" source with [elevation] (north row first)."""
        b = self.bounds
        depth = -np.asarray(elevation, "float32")
        src = ds.DepthSource(key="gebco", name="GEBCO", url="",
                             credit="", licence="", year=2024,
                             resolution_m=460, datum="Mean sea level, less "
                             "the low-tide drop here", description="",
                             datum_kind="msl")
        src.fetch = lambda *a: ds.Grid(b[0], b[1], b[2], b[3], depth)
        return src

    def read(self, layer):
        info_len = int.from_bytes(layer[:4], "little")
        info = json.loads(layer[4:4 + info_len])
        rest = layer[4 + info_len + 40:]
        runs = rest[4:]
        values = []
        for i in range(0, len(runs), 3):
            v, k = struct.unpack("<BH", runs[i:i + 3])
            values += [v] * k
        return info, values

    def test_caspian_squares_get_its_level(self):
        import areas
        for key in ("n47e049", "n47e051", "n46e051", "n40e049", "n36e052"):
            self.assertEqual(areas.AREAS[key]["water_level_m"], -30.0, key)
        for key in ("n50w002", "n45e036", "n41e028", "n29e048"):
            if key in areas.AREAS:
                self.assertNotIn("water_level_m", areas.AREAS[key], key)

    def test_every_caspian_square_is_inside_the_box(self):
        import areas
        box = areas.SEA_LEVELS[0][1]
        for key, a in areas.AREAS.items():
            if a.get("inland"):     # no depths, so no water level
                continue
            if areas.overlaps(a["bounds"], box):
                self.assertIn("water_level_m", a, key)

    def test_land_below_the_ocean_is_not_upside_down(self):
        # All land, 20 m below the ocean's level, by the Caspian: with its
        # level it dries; without, it is refused (what failed on main).
        land = np.ones((100, 100), "uint8")
        e = np.full((50, 50), -20.0)
        bcp.depth_layer(self.source(e), self.bounds, 1.0, land=land,
                        water_level_m=-30.0)
        with self.assertRaises(bcp.UpsideDown):
            bcp.depth_layer(self.source(e), self.bounds, 1.0, land=land)

    def test_shallows_read_shallow(self):
        # Sea floor 32 m below the ocean's level: 2 m under a surface 30 m
        # below it, less a 1 m low-water drop, is 1 m (10 tenths).
        layer = bcp.depth_layer(self.source(np.full((10, 10), -32.0)),
                                self.bounds, 1.0, water_level_m=-30.0)
        info, values = self.read(layer)
        self.assertEqual(set(values), {10})
        self.assertIn("30.0 m below mean sea level", info["datum"])

    def test_ocean_depths_unchanged(self):
        layer = bcp.depth_layer(self.source(np.full((10, 10), -32.0)),
                                self.bounds, 1.0)
        info, values = self.read(layer)
        self.assertEqual(set(values), {255})
        self.assertNotIn("below mean sea level", info["datum"])

    def test_build_passes_the_level_on(self):
        import areas
        seen = {}

        def fake(key, bounds, low_water_m, others, land=None,
                 water_level_m=0.0):
            seen[key] = water_level_m
            return None

        with mock.patch.object(bcp, "fetch_layer", side_effect=fake), \
                mock.patch.object(bcp, "land_shapes", return_value=[]):
            bcp.build(areas.AREAS["n47e051"], ["gebco"], 1.0)
        self.assertEqual(seen, {"gebco": -30.0})


if __name__ == "__main__":
    unittest.main()
