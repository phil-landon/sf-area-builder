"""Finer surveys outside the US: each kind of file is read the right way up
and in the right place, the shallowest value wins, and only water a survey
really covered counts as measured.

Run from the repo root:  python3 -m unittest discover tests
"""

import io
import os
import sys
import tempfile
import unittest
import urllib.error
import zipfile
from unittest import mock

import numpy as np

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "area_pack"))

import harbour_depths as hd  # noqa: E402
import harbour_grids as hg  # noqa: E402
import litto3d  # noqa: E402
import make_harbour_grids as maker  # noqa: E402

BOX = (5.0, 52.0, 5.01, 52.01)


def on_a_grid(grid, box=BOX, n=20):
    from rasterio.transform import from_bounds
    return grid.onto(from_bounds(*box, n, n), (n, n), "EPSG:4326", box)


class Folder(unittest.TestCase):
    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.dir = held.name


class TifTest(Folder):
    def tif(self, values, west=5.0, north=52.01, size=1e-4):
        import rasterio
        from rasterio.transform import from_origin
        path = os.path.join(self.dir, "a.tif")
        with rasterio.open(path, "w", driver="GTiff", width=values.shape[1],
                           height=values.shape[0], count=1, dtype="float32",
                           crs="EPSG:4326", nodata=-9999, tiled=True,
                           blockxsize=256, blockysize=256,
                           transform=from_origin(west, north, size,
                                                 size)) as f:
            f.write(values.astype("float32"), 1)
        return path

    def test_heights_become_depths_and_the_shallowest_wins(self):
        a = np.full((100, 100), -6.0)
        a[2, 2] = -1.5              # a rock, in the north-west corner
        a[:, 50:] = -9999
        g = hg.TifGrid({"url": self.tif(a), "sign": -1})
        d, sure = on_a_grid(g)
        self.assertAlmostEqual(float(d[0, 0]), 1.5)
        self.assertAlmostEqual(float(d[5, 5]), 6.0)
        self.assertTrue(np.isnan(d[:, 11:]).all())
        self.assertTrue(sure[5, 5])
        self.assertFalse(sure[:, 11:].any())

    def test_nothing_there(self):
        g = hg.TifGrid({"url": self.tif(np.full((100, 100), -9999.0)),
                        "sign": -1})
        self.assertIsNone(on_a_grid(g))
        self.assertIsNone(on_a_grid(g, (7, 52, 7.01, 52.01)))

    def test_empty_tiles_are_skipped_and_full_ones_never(self):
        import rasterio
        from rasterio.enums import Resampling
        a = np.full((1024, 1024), -9999.0)
        a[700:720, 300:310] = -4    # a short, thin channel
        path = self.tif(a)
        with rasterio.open(path, "r+") as f:
            f.build_overviews([2, 4, 8, 16], Resampling.nearest)
        g = hg.TifGrid({"url": path, "sign": -1})
        boxes = {(c, r): (5 + c * .0128, 52.01 - (r + 1) * .0128,
                          5 + (c + 1) * .0128, 52.01 - r * .0128)
                 for c in range(8) for r in range(8)}
        kept = g.filled(boxes, "EPSG:4326")
        self.assertIn((2, 5), kept)
        self.assertLess(len(kept), 12)


class EmoTest(Folder):
    SQUARES = 512       # to a minute: 3.6 m

    def grid(self, lines, **more):
        path = os.path.join(self.dir, "a.zip")
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("a.emo", "\r\n".join(lines) + "\r\n")
        return hg.EmoGrid({"url": path, "member": "a.emo",
                           "squares": self.SQUARES, **more},
                          (5, 52, 5.01, 52.01))

    def lines(self, tail, rock=None):
        step = 1 / 60 / self.SQUARES
        out = [f"{5.02:.8f};{52.5:.8f};1;1;1;;;;;;;;"]      # far off
        for r in range(200):
            for c in range(200):
                t = rock if rock and (r, c) == (0, 0) else tail
                out.append(f"{5.001 + c * step:.8f};"
                           f"{52.001 + r * step:.8f};{t};;;;x;")
        return out

    def test_the_least_depth_in_either_order(self):
        for tail, rock in (("9.0;8.0;8.5;0.1;30;0", "9.0;2.0;8.5;0.1;30;0"),
                           ("8.0;9.0;8.5;0.1;30;0", "2.0;9.0;8.5;0.1;30;0")):
            d, sure = on_a_grid(self.grid(self.lines(tail, rock)),
                                (5.0005, 52.0005, 5.0065, 52.0065), 12)
            self.assertAlmostEqual(float(np.nanmin(d)), 2.0)
            # South-west: the last row, first columns.
            r, c = np.unravel_index(np.nanargmin(d), d.shape)
            self.assertGreaterEqual(r, 10)
            self.assertLessEqual(c, 1)
            self.assertAlmostEqual(float(d[6, 6]), 8.0)
            self.assertTrue(sure[6, 6])

    def test_a_file_of_heights(self):
        d, _ = on_a_grid(self.grid(self.lines("-9.0;-8.0;-8.5;0.1;30;0"),
                                   sign=-1),
                         (5.002, 52.002, 5.005, 52.005), 5)
        self.assertAlmostEqual(float(d[2, 2]), 8.0)

    def test_what_counts_as_measured(self):
        box = (5.002, 52.002, 5.005, 52.005)
        for tail, more, yes in (
                ("9.0;8.0;8.5;0.1;30;0", {}, True),
                (";;8.5;;;", {}, False),                # nothing said
                ("9.0;8.0;8.5;0.1;30;1", {}, False),    # filled in
                ("9.0;8.0;8.5;0.1;30;0", {"measured": False}, False)):
            d, sure = on_a_grid(self.grid(self.lines(tail), **more), box, 5)
            self.assertTrue(np.isfinite(d).all())
            self.assertEqual(bool(sure.all()), yes, tail)
            self.assertEqual(bool(sure.any()), yes, tail)

    def test_nothing_inside(self):
        self.assertIsNone(on_a_grid(self.grid(self.lines("1;1;1;;;")[:1])))


def asc(values, west, south, half=True):
    corner = -0.5 if half else 0
    return (f"ncols {values.shape[1]}\nnrows {values.shape[0]}\n"
            f"xllcorner {west + corner}\nyllcorner {south + corner}\n"
            "cellsize 1\nNODATA_value -99999.00\n"
            + "\n".join(" ".join(f"{v:.2f}" for v in r) for r in values)
            ).encode()


def mask(values, west, south):
    from rasterio.io import MemoryFile
    from rasterio.transform import from_origin
    with MemoryFile() as m:
        with m.open(driver="GTiff", width=values.shape[1],
                    height=values.shape[0], count=1, dtype="uint8",
                    crs="EPSG:2154", transform=from_origin(
                        west - .5, south + values.shape[0] - .5, 1, 1)) as f:
            f.write(values.astype("uint8"), 1)
        return bytes(m.read())


class Litto3dTest(Folder):
    WEST, SOUTH = 810000, 6260000

    def files(self):
        a = np.full((50, 50), -5.0)
        a[0, 0] = -1.0          # north-west: a rock
        a[:, 40:] = -99999
        near = np.zeros((50, 50))
        near[45:, :] = 9        # the south is far from any measured point
        b = np.full((50, 50), 12.0)     # a tile of dry land
        name = "P/T_0810_6260_%s_20250101_X.%s"
        return [(name % ("MNT", "asc"), asc(a, self.WEST, self.SOUTH)),
                (name % ("MNT5", "asc"), b"never read"),
                (name % ("DST_1M", "tif"), mask(near, self.WEST, self.SOUTH)),
                (name % ("PTS", "xyz"), os.urandom(5000)),
                (name % ("MTD", "txt"), b"LIDAR_BATHY_FIN   28/03/19\r\n"
                 b"LIDAR_TOPO_FIN  01/01/2021\r\n"),
                ("P/T_0811_6260_MNT_20250101_X.asc",
                 asc(b, self.WEST + 50, self.SOUTH))]

    def package(self):
        import py7zr
        f = io.BytesIO()
        for n, (name, data) in enumerate(self.files()):
            f.seek(0)
            with py7zr.SevenZipFile(f, "w" if n == 0 else "a", filters=[
                    {"id": py7zr.FILTER_LZMA2, "preset": 1}]) as z:
                z.writestr(data, name)
        return f.getvalue()

    def test_reads_only_what_it_needs(self):
        whole, asked = self.package(), []

        def read(at, size):
            asked.append((at, size))
            return whole[at:at + size]
        p = litto3d.Package(read)
        del asked[:]
        got = dict(p.files(litto3d.wanted))
        want = {n: d for n, d in self.files() if litto3d.wanted(n)}
        self.assertEqual(got, want)
        self.assertEqual(len(want), 4)
        self.assertLess(sum(s for _, s in asked), len(whole) - 5000)

    def test_cut_short(self):
        whole = self.package()
        p = litto3d.Package(lambda at, size: whole[at:at + size])
        p.read = lambda at, size: whole[at:at + size // 2]
        with self.assertRaises((ValueError, litto3d.lzma.LZMAError)):
            dict(p.files(litto3d.wanted))

    def test_the_small_copy(self):
        files = [f for f in self.files() if litto3d.wanted(f[0])]
        path = os.path.join(self.dir, "small.tif")
        with open(path, "wb") as f:
            f.write(litto3d.small_copy(files, "EPSG:2154"))
        g = hg.PackageGrid({}, path)
        self.assertEqual(g.year, 2019)
        # No sliver along the edges from the half metre.
        self.assertEqual(tuple(g.src.bounds), (
            self.WEST, self.SOUTH, self.WEST + 50, self.SOUTH + 50))
        from rasterio.windows import Window
        d, sure = g.pixels(Window(0, 0, 10, 10))
        self.assertEqual(float(d[0, 0]), 1.0)       # the rock, top left
        self.assertEqual(float(d[3, 3]), 5.0)
        self.assertTrue(np.isnan(d[:, 8:]).all())
        self.assertEqual(sure[3, 3], 1)
        self.assertEqual(sure[9, 3], 0)

    def test_no_mask_means_estimated(self):
        files = self.files()[:1]
        path = os.path.join(self.dir, "small.tif")
        with open(path, "wb") as f:
            f.write(litto3d.small_copy(files, "EPSG:2154"))
        self.assertEqual(int(hg.PackageGrid({}, path).src.read(2).max()), 0)

    def test_dry_land_only(self):
        self.assertIsNone(litto3d.small_copy(self.files()[5:], "EPSG:2154"))

    def test_every_way_the_grids_are_named(self):
        for part, want in (("MNT", True), ("MNT1M", True), ("MNT_1M", True),
                           ("MNT5", False), ("MNT5M", False),
                           ("MNT_5M", False), ("SRC", False)):
            name = f"P/LITTO3D_FRA_0250_6736_{part}_20231201_LAMB93.asc"
            self.assertEqual(litto3d.wanted(name), want, part)

    def test_a_height_typed_wrongly_is_empty(self):
        head = (b"ncols 50\nnrows 50\nxllcenter 0\nyllcenter 0\n"
                b"cellsize 1\nnodata_value -99999\n")
        row = b"3.110 " * 49
        good = (row + b"3.110\n") * 49
        heights = litto3d.read_asc(head + row + b"8.00.000\n" + good)[0]
        self.assertTrue(np.isnan(heights[0, 49]))
        self.assertEqual(np.isnan(heights).sum(), 1)
        self.assertAlmostEqual(float(heights[1, 0]), 3.11, 5)
        # A file full of them isn't one we can read.
        with self.assertRaises(ValueError):
            litto3d.read_asc(head + b"8.00.000 " * 2500)

    def test_named_in_a_new_way_is_not_taken_for_empty(self):
        masks = [f for f in self.files() if "DST" in f[0]]
        with self.assertRaises(ValueError):
            litto3d.small_copy(masks, "EPSG:2154")

    def test_a_missing_package_is_left_out(self):
        gone = urllib.error.HTTPError("u", 404, "no", {}, None)
        broken = urllib.error.HTTPError("u", 500, "no", {}, None)
        item = {"id": "G/N", "crs": "EPSG:2154"}
        with mock.patch.object(litto3d, "local_copy", side_effect=gone):
            self.assertIsInstance(hg.open_grid(item), hg.NoGrid)
        with mock.patch.object(litto3d, "local_copy", side_effect=broken):
            with self.assertRaises(urllib.error.HTTPError):
                hg.open_grid(item)


class FilledInTest(TifTest):
    def test_filled_in_water_is_left_out_with_its_edges(self):
        rough = -3 - np.random.default_rng(1).random((100, 100))
        rough[40:60, 40:60] = -13.65        # filled in with one value
        rough[10:20, 10] = -11.55           # a narrow dock
        rough[80, 80:83] = -3.5             # alike by chance
        path = self.tif(rough)
        g = hg.open_grid({"url": path, "sign": -1, "flat": True,
                          "measured": False})
        from rasterio.windows import Window
        a, sure = g.pixels(Window(0, 0, 100, 100))
        self.assertTrue(np.isnan(a[37:63, 40:60]).all())
        self.assertTrue(np.isnan(a[10:20, 8:13]).all())
        self.assertTrue(np.isfinite(a[:35, 20:]).all())
        self.assertTrue(np.isfinite(a[70:]).all())
        self.assertFalse(sure.any())
        # The same beside the edge of a window as in the middle of one.
        part, _ = g.pixels(Window(62, 30, 30, 30))
        np.testing.assert_array_equal(part, a[30:60, 62:92])


class XyzTest(Folder):
    def grid(self, bounds=None, between=","):
        # Four squares of 5 m by the sea at Sydney, and one missing.
        lines = ["342502.5,6252502.5,-4.00", "342507.5,6252502.5,-5.00",
                 "342502.5,6252507.5,1.50"]
        path = os.path.join(self.dir, "a.zip")
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("a/a.xyz", "\r\n".join(lines).replace(
                ",", between) + "\r\n")
        return hg.open_grid({"url": path, "member": "a/a.xyz",
                             "epsg": "EPSG:7856", "step": 5}, bounds)

    def test_right_way_up_and_in_the_right_place(self):
        g = self.grid()
        np.testing.assert_array_equal(
            g.depth, np.array([[-1.5, np.nan], [4, 5]], "float32"))
        from rasterio.warp import transform_bounds
        box = transform_bounds("EPSG:7856", "EPSG:4326",
                               342495, 6252495, 342515, 6252515)
        d, sure = on_a_grid(g, box, 40)
        self.assertEqual(sorted(set(d[np.isfinite(d)].tolist())),
                         [-1.5, 4, 5])
        south, north = d[20:], d[:20]
        self.assertTrue((south == 4).any() and not (north == 4).any())
        self.assertTrue(sure[np.isfinite(d)].any())

    def test_spaces_between_the_numbers(self):
        np.testing.assert_array_equal(self.grid(between=" ").depth,
                                      self.grid().depth)

    def test_the_list_can_say_it_is_estimated(self):
        g = self.grid()
        self.assertTrue(g.sure.any())
        g = hg.XyzGrid({**g.item, "measured": False})
        self.assertFalse(g.sure.any())

    def test_only_what_is_asked_for(self):
        self.assertIsNone(self.grid((5, 52, 6, 53)).onto(
            None, None, "EPSG:4326", (5, 52, 6, 53)))


class FlatGrid:
    """6 m of water everywhere, all of it measured."""
    year = None

    def filled(self, boxes, crs):
        return list(boxes)

    def onto(self, to, shape, crs, box):
        return np.full(shape, 6.0, "float32"), np.ones(shape, bool)


class BuildTest(unittest.TestCase):
    AREA = {"bounds": (4.0, 52.0, 5.0, 53.0), "low_water_m": 2.0}
    MARINA = {"kind": "marina", "lon": 4.5, "lat": 52.5, "name": "A"}

    def build(self, land=(), **item):
        item = {"id": "x", "url": "x", "sign": 1, "drop": 0.0,
                "source": "rws", "bounds": [4, 52, 5, 53], **item}
        with mock.patch.object(hg, "open_grid",
                               return_value=FlatGrid()):
            s = hd.build(self.AREA, [self.MARINA], ("emodnet",),
                         land=lambda bounds: land, grids=[item])
        return hd.read(s) if s else None

    def depth(self, **item):
        _, tiles = self.build(**item)
        return max(int(d.max()) for d, _ in tiles.values())

    def test_low_water(self):
        self.assertEqual(self.depth(), 60)
        self.assertEqual(self.depth(drop=0.7), 53)
        self.assertEqual(self.depth(drop="tide"), 40)
        self.assertEqual(self.depth(drop="tide", extra=0.4), 36)

    def test_the_credit_and_the_owner(self):
        meta, _ = self.build(source="emodnet_hr", by="A Survey", year=2016)
        self.assertEqual(meta["surveys"], [{
            "source": "emodnet_hr", "measured": True, "year": 2016,
            "by": "A Survey"}])
        self.assertIn("A Survey", meta["credits"][0])
        self.assertIn("EMODnet", meta["sources"][0]["credit"])

    def test_water_on_our_land_only_from_sources_that_are_sure(self):
        from shapely.geometry import box
        land = [box(3, 51, 6, 54)]
        self.assertIsNotNone(self.build(land))
        self.assertIsNotNone(self.build(land, source="nsw"))
        self.assertIsNone(self.build(land, source="linz"))

    def test_other_places_are_not_touched(self):
        self.assertIsNone(hd.build(self.AREA, [self.MARINA], ("emodnet",),
                                   land=lambda bounds: (), grids=[]))


class ListTest(unittest.TestCase):
    def test_every_line_can_be_used(self):
        items = hg.grids()
        self.assertEqual({i["source"] for i in items}, set(hg.SOURCES))
        seen = set()
        for i in items:
            self.assertNotIn((i["source"], i["id"]), seen)
            seen.add((i["source"], i["id"]))
            w, s, e, n = i["bounds"]
            self.assertTrue(-180 <= w < e <= 180 and -90 <= s < n <= 90, i)
            self.assertTrue(i["drop"] == "tide" or 0 <= i["drop"] < 3, i)
            self.assertTrue(i["url"].startswith("https://"), i)
            self.assertTrue("crs" in i or "squares" in i
                            or "epsg" in i or i["sign"] in (1, -1), i)
            for owner in ("Hydrographic Office", "British Geological",
                          *maker.SKIP_BY):
                self.assertNotIn(owner, i.get("by", ""))

    def test_touching(self):
        items = [{"bounds": [0, 0, 1, 1]}, {"bounds": [1, 0, 2, 1]}]
        self.assertEqual(hg.touching((0, 0, 1, 1), items), items[:1])


class RecordTest(unittest.TestCase):
    CC = "Creative Commons Attribution 4.0"

    def test_licence_and_datum_are_needed(self):
        lat = "<a>Lowest Astronomical Tide</a>"
        self.assertIsNone(maker.record(lat))
        self.assertIsNone(maker.record(self.CC))
        self.assertEqual(maker.record(self.CC + lat)["drop"], 0.0)
        self.assertEqual(maker.record(self.CC + "Mean Sea Level")["drop"],
                         "tide")


if __name__ == "__main__":
    unittest.main()
