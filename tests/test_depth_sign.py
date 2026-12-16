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
import os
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


if __name__ == "__main__":
    unittest.main()
