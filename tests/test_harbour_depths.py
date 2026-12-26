"""Finer depths round harbours: the shallowest value wins, worked-out water
never passes for measured, and nothing worked out is kept on land.

Run from the repo root:  python3 -m unittest discover tests
"""

import os
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "area_pack"))

import harbour_depths as hd  # noqa: E402

BOUNDS = (-72.0, 41.0, -71.0, 42.0)
AREA = {"bounds": BOUNDS}
MARINA = {"kind": "marina", "lon": -71.5, "lat": 41.5, "name": "A"}


def row(value, coverage="1", licence="cc0-1.0", owner="NOAA",
        end="2017-06-30"):
    f = [str(value), coverage, licence, owner, end]
    return "<Row>" + "".join(f"<F>{x}</F>" for x in f) + "</Row>"


def table(*rows):
    names = ["value", "bathy_coverage", "license_name", "source_institution",
             "survey_date_end"]
    return "".join(f"<FieldDefn><Name>{n}</Name></FieldDefn>"
                   for n in names) + "".join(rows)


class FakeReader:
    """Gives every wanted tile the same depths and surveys."""
    depth = measured = by = None

    def __init__(self, source, bounds):
        pass

    def read(self, wanted, surveys, west, south, dlon, dlat, tile):
        yes, no = surveys(True, 2017, self.by), surveys(False, None)
        return {k: (np.full((tile, tile), self.depth, "float32"),
                    np.where(self.measured, yes, no).astype("uint16")
                    * np.ones((tile, tile), "uint16")) for k in wanted}


def build(depth, measured, area=AREA, places=(MARINA,), land=(), by=None,
          keys=("bluetopo",), tides=None):
    FakeReader.depth, FakeReader.measured, FakeReader.by = depth, measured, by
    with mock.patch.dict(hd.READERS, bluetopo=FakeReader):
        return hd.build(area, list(places), keys, tides,
                        land=lambda bounds: land)


class NearPlacesTest(unittest.TestCase):
    def test_a_circle_of_a_kilometre(self):
        got = hd.near_places([MARINA], BOUNDS)
        dlon, dlat = hd.steps(BOUNDS)
        metres = sum(m.sum() for m in got.values()) * (
            dlat * hd.METRES_PER_DEGREE) * (
            dlon * hd.METRES_PER_DEGREE * np.cos(np.radians(41.5)))
        self.assertAlmostEqual(metres / 1e6, np.pi, delta=0.02)

    def test_other_places_and_other_kinds(self):
        fuel = {**MARINA, "kind": "fuel"}
        self.assertEqual(hd.near_places([fuel], BOUNDS), {})

    def test_stops_at_the_edge_of_the_square(self):
        corner = {**MARINA, "lon": -71.0, "lat": 42.0}
        got = hd.near_places([corner], BOUNDS)
        self.assertTrue(got)
        rows = round(1 / hd.STEP_LAT)
        for (c, r), m in got.items():
            self.assertFalse(m[max(0, rows - r * hd.TILE):].any())


class ContributorsTest(unittest.TestCase):
    def test_measured_year_and_owner(self):
        got = hd.contributors(table(
            row(1), row(2, coverage="0", end="1957-01-01"),
            row(3, licence="CC-BY-4.0", owner="Port &amp; Co")))
        self.assertEqual(got, {1: (True, 2017, None), 2: (False, 1957, None),
                               3: (True, 2017, "Port & Co")})

    def test_the_placeholder_date_is_no_date(self):
        got = hd.contributors(table(row(0, coverage="0", end="1807-02-10")))
        self.assertEqual(got, {0: (False, None, None)})

    def test_unknown_licences_are_left_out(self):
        got = hd.contributors(table(row(1, licence="cc-by-nc-4.0"),
                                    row(2, licence="")))
        self.assertEqual(got, {})

    def test_an_owner_is_never_silently_missing(self):
        got = hd.contributors(table(row(1, licence="cc-by-4.0", owner="")))
        self.assertEqual(got[1][2], "unnamed survey")


class MergeTest(unittest.TestCase):
    def test_the_shallowest_wins(self):
        d = np.array([5, np.nan, 2, 4], "float32")
        s = np.array([1, 0, 1, 1], "uint16")
        hd.merge(d, s, np.array([3, 7, 6, np.nan], "float32"),
                 np.array([2, 2, 2, 2], "uint16"))
        self.assertEqual(d.tolist(), [3, 7, 2, 4])
        self.assertEqual(s.tolist(), [2, 2, 1, 1])


class JoinedWaterTest(unittest.TestCase):
    def test_a_river_across_tiles_is_kept_and_a_hollow_is_not(self):
        wet = {(0, 0): np.zeros((4, 4), bool), (1, 0): np.zeros((4, 4), bool)}
        ashore = {(0, 0): np.zeros((4, 4), bool), (1, 0): np.ones((4, 4), bool)}
        wet[0, 0][1, :] = True
        wet[1, 0][1, 0] = wet[1, 0][2, 1] = True    # joined at a corner
        wet[1, 0][0, 3] = True                      # on its own
        got = hd.joined_water(wet, ashore)
        self.assertFalse(got[0, 0].any())
        self.assertEqual(np.argwhere(got[1, 0]).tolist(), [[1, 0], [2, 1]])


class BuildTest(unittest.TestCase):
    def values(self, section):
        _, tiles = hd.read(section)
        return {int(v) for d, _ in tiles.values() for v in np.unique(d)} - {0}

    def test_the_low_water_drop_is_taken_off(self):
        self.assertEqual(self.values(build(8.0, True)), {50})   # 3 m default
        area = {**AREA, "low_water_m": 0.5}
        self.assertEqual(self.values(build(8.0, True, area)), {75})
        area = {**AREA, "low_water_m": 0.5, "water_level_m": -1.0}
        self.assertEqual(self.values(build(8.0, True, area)), {65})

    def test_drying_and_deep_water(self):
        self.assertEqual(self.values(build(1.0, True)), {1})
        self.assertEqual(self.values(build(90.0, True)), {255})

    def test_the_largest_nearby_drop_is_used(self):
        meta = {"west": -72, "south": 41, "east": -71, "north": 42}
        z0 = np.array([[0.5, 0.6, 0.5, 2.0]] * 4)
        z0[:, 0] = np.nan
        with mock.patch.object(hd.narrow_streams, "read_tides",
                               return_value=(meta, 0, z0, None)):
            drop = hd.drop_finder(b"x", 3.0)
        self.assertEqual(drop(-71.62, 41.5), 0.9)
        self.assertEqual(drop(-71.2, 41.5), 2.3)
        self.assertEqual(drop(-80.0, 41.5), 2.3)    # none near: the most
        self.assertEqual(hd.drop_finder(None, 3.0)(0, 0), 3.0)

    def test_only_measured_water_is_kept_on_land(self):
        from shapely.geometry import box
        land = [box(-71.5, 41, -71, 42)]
        half = build(8.0, False, land=land)
        whole = build(8.0, False)
        count = lambda s: sum((d > 0).sum()  # noqa: E731
                              for d, _ in hd.read(s)[1].values())
        self.assertAlmostEqual(count(half) / count(whole), 0.5, delta=0.02)
        self.assertEqual(count(build(8.0, True, land=land)), count(whole))
        # Measured, but nowhere joined to water off the land: a town below
        # sea level. Measured and dry: the ground.
        self.assertIsNone(build(8.0, True, land=[box(-73, 40, -70, 43)]))
        self.assertAlmostEqual(count(build(1.0, True, land=land))
                               / count(whole), 0.5, delta=0.02)
        self.assertIsNone(build(8.0, False, land=[box(-73, 40, -70, 43)]))

    def test_surveys_say_what_was_measured(self):
        meta, tiles = hd.read(build(8.0, True))
        d, s = next(iter(tiles.values()))
        self.assertEqual(meta["surveys"][s.max() - 1],
                         {"source": "bluetopo", "measured": True,
                          "year": 2017})
        self.assertTrue(((s > 0) == (d > 0)).all())

    def test_owners_are_credited(self):
        self.assertEqual(hd.read(build(8.0, True))[0]["credits"], [])
        meta, _ = hd.read(build(8.0, True, by="Port of Å"))
        self.assertTrue(meta["credits"][0].endswith("by: Port of Å."))
        # Not when none of its squares are in the pack.
        meta, _ = hd.read(build(8.0, False, by="Port of Å"))
        self.assertEqual(meta["credits"], [])

    def test_nothing_to_add(self):
        self.assertIsNone(build(8.0, True, places=()))
        self.assertIsNone(build(8.0, True, keys=("emodnet", "gebco")))

    def test_a_cut_off_section_is_refused(self):
        with self.assertRaises(Exception):
            hd.read(build(8.0, True)[:-5])


class BlueTopoReaderTest(unittest.TestCase):
    """Reads a made-up tile of NOAA's kind: 4 m squares in UTM."""

    def read(self, height, who, xml):
        import rasterio
        from rasterio.transform import from_origin
        from rasterio.warp import transform, transform_bounds
        (x,), (y,) = transform("EPSG:4269", "EPSG:26919", [-71.5], [41.5])
        t = from_origin(x - 400, y + 400, 4, 4)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "t.tiff")
            with rasterio.open(path, "w", driver="GTiff", width=200,
                               height=200, count=3, dtype="float32",
                               crs="EPSG:26919", transform=t,
                               nodata=np.nan) as f:
                f.write(height.astype("float32"), 1)
                f.write(np.zeros((200, 200), "float32"), 2)
                f.write(who.astype("float32"), 3)
            reader = hd.BlueTopoReader.__new__(hd.BlueTopoReader)
            reader.tiles = [(path, 4.0, transform_bounds(
                "EPSG:26919", "EPSG:4269", x - 400, y - 400, x + 400,
                y + 400))]
            surveys = []

            def survey(*s):
                if s not in surveys:
                    surveys.append(s)
                return surveys.index(s) + 1
            real = rasterio.open
            with mock.patch.object(hd, "fetch", return_value=xml), \
                    mock.patch.object(rasterio, "open", lambda p: real(
                        p.replace("/vsicurl/", ""))):
                got = reader.read(hd.near_places([MARINA], BOUNDS), survey,
                                  *BOUNDS[:2], *hd.steps(BOUNDS), hd.TILE)
        return got, surveys

    def test_shallowest_measured_and_place(self):
        height = np.full((200, 200), -8.0)
        height[:, :100] = -5.0          # the west half is shallower
        height[50, 150] = -1.0          # one shoal square of 4 m
        who = np.ones((200, 200))
        who[:, :100] = 2
        got, surveys = self.read(height, who,
                                 table(row(1), row(2, coverage="0")))
        d = np.concatenate([a.ravel() for a, _ in got.values()])
        s = np.concatenate([b.ravel() for _, b in got.values()])
        self.assertAlmostEqual(np.nanmin(d), 1.0, places=3)
        measured = [i + 1 for i, x in enumerate(surveys) if x[0]]
        self.assertTrue((d[np.isin(s, measured)] != 5.0).all())
        dlon, _ = hd.steps(BOUNDS)
        for (c, r), (a, _) in got.items():
            lon = BOUNDS[0] + (c * hd.TILE + np.arange(hd.TILE) + 0.5) * dlon
            west = a[:, lon < -71.5 - 2e-4]
            self.assertTrue((west[np.isfinite(west)] == 5.0).all())

    def test_no_seam_at_the_edge_of_a_file(self):
        got, surveys = self.read(np.full((200, 200), -8.0),
                                 np.ones((200, 200)), table(row(1)))
        self.assertTrue(got)
        self.assertEqual(surveys, [(True, 2017, None)])

    def test_water_under_another_licence_is_left_out(self):
        got, _ = self.read(np.full((200, 200), -8.0), np.ones((200, 200)),
                           table(row(1, licence="all rights reserved")))
        self.assertEqual(got, {})


if __name__ == "__main__":
    unittest.main()
