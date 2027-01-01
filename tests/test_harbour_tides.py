"""Harbours with a tide of their own (harbour_tides.py and its maker).

Run from the repo root:  python3 -m unittest discover tests
"""

import collections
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
import make_river_gauges as river  # noqa: E402
import rivers  # noqa: E402
import rivers_europe  # noqa: E402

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
        self.assertGreater(len(table["harbours"]), 300)
        for h in table["harbours"]:
            size = {n: a for n, (a, _) in h["waves"].items()}
            self.assertGreater(h["z0"], -1.5, h["name"])
            self.assertLess(h["z0"], sum(size.values()) + 1.5, h["name"])
            self.assertTrue(h["area"], h["name"])
            for lat, lon, metres in h["area"]:
                self.assertTrue(43 < lat < 71 and -8 < lon < 20, h["name"])
                self.assertLessEqual(metres, 3000)


class Rivers(unittest.TestCase):
    """The hand-drawn lines, and the tide between two known points."""

    def test_every_river_has_a_known_tide_at_both_ends(self):
        for name, metres, points in maker.RIVERS:
            self.assertIsNotNone(points[0][3], name)
            self.assertIsNotNone(points[-1][3], name)
            for a, b in zip(points, points[1:]):  # no slipped digit
                self.assertLess(river.km(*a[:2], *b[:2]), 24, (name, b[2]))

    def test_every_published_gauge_asked_for_is_there(self):
        with open(river.PUBLISHED) as f:
            gauges = json.load(f)["gauges"]
        self.assertEqual({tuple(g["place"]) for g in gauges}, {
            p[3][1:] for _, _, points in rivers_europe.RIVERS
            for p in points if p[3]})

    def test_a_gauge_left_out_is_told_by_its_neighbours(self):
        with open(river.PUBLISHED) as f:
            gauges = json.load(f)["gauges"]
        t = maker.Tides((build_tides.CONSTITUENTS, None, None, None, None),
                        gauges)
        t.lowest = collections.defaultdict(float)  # heights don't matter here
        m2 = t.names.index("M2")
        for name, metres, points in rivers_europe.RIVERS:
            if name not in ("Elbe", "Weser", "Loire", "Garonne"):
                continue
            for i in range(1, len(points) - 1):
                lat, lon, place, tide = points[i]
                if not tide or tide in (points[i - 1][3], points[i + 1][3]):
                    continue
                steps = maker.along((*points[:i], (lat, lon, place, None),
                                     *points[i + 1:]), metres, t)
                near = min(steps, key=lambda s: river.km(lat, lon, *s[:2]))
                r = near[3][m2] / t.gauge(*tide)[m2]
                self.assertLess(abs(np.degrees(np.angle(r))) * 2.07, 12, place)
                self.assertLess(abs(abs(r) - 1), .12, place)

    def test_every_gauge_asked_for_is_there_and_better_than_the_sea(self):
        with open(river.GAUGES) as f:
            gauges = json.load(f)["gauges"]
        self.assertEqual({(g["kind"], *g["place"]) for g in gauges},
                         set(river.wanted()))
        better = [g["minutesOut"]["own"] < g["minutesOut"]["sea"] + 1
                  for g in gauges]
        self.assertGreater(np.mean(better), .85)

    def tides(self):
        t = maker.Tides.__new__(maker.Tides)
        t.names, t.lats, t.lons = NAMES, np.array([52.0]), np.array([1.0])
        t.waves = np.array([[.05, 1.0, .3, .1, .02]], complex)
        w = {n: [a, 0.0] for n, a in zip(NAMES, (.05, .5, .15, .1, .02))}
        w["M2"] = [.5, 40.0]
        t.gauges = {
            ("F", 52.0, 1.2): {"waves": w, "mean": [2.0, 1.4]},
            ("U", 52.0, 1.2): {"waves": w, "mean": [1.9, .6]}}
        t.lowest = {(52.0, 1.0): 1.5, (52.0, 1.1): 1.6}
        return t

    LINE = ((52.0, 1.0, "Mouth", ("sea",)), (52.0, 1.1, "Reach", None),
            (52.0, 1.2, "Quay", ("F", 52.0, 1.2)))

    def test_the_tide_goes_gradually_from_the_sea_to_the_gauge(self):
        steps = maker.along(self.LINE, 1000, self.tides())
        m2 = np.array([s[3][1] for s in steps])
        self.assertAlmostEqual(m2[0], 1.0)
        self.assertAlmostEqual(abs(m2[-1]), .5)
        late = -np.degrees(np.angle(m2))
        self.assertTrue((np.diff(late) > 0).all())
        self.assertAlmostEqual(late[-1], 40)
        self.assertEqual([steps[0][2], steps[-1][2]], ["Mouth", "Quay"])

    def test_heights_go_gradually_too(self):
        means = [s[4] for s in maker.along(self.LINE, 1000, self.tides())]
        self.assertAlmostEqual(means[0], 1.5)
        self.assertAlmostEqual(means[-1], 1.4)  # the river's own lowest
        low = list(self.LINE)
        low[1] = (52.0, 1.1, "Reach", ("low",))
        steps = maker.along(low, 1000, self.tides())
        self.assertAlmostEqual(max(s[4] for s in steps), 1.6, 2)
        self.assertAlmostEqual(abs(steps[-1][3][1]), .5)

    def test_what_a_gauge_that_dries_counts_from(self):
        t = self.tides()
        for tide, want in ((("U", 52.0, 1.2), 1.9), (("D", 52.0, 1.2), .6),
                           (("D", 52.0, 1.2, 52.0, 1.2), 1.3)):
            self.assertAlmostEqual(t.mean(52.0, 1.2, tide), want)
            self.assertAlmostEqual(abs(t.at(52.0, 1.2, tide)[1]), .5)

    def test_cuts_where_the_tide_has_changed_and_leaves_no_gap(self):
        steps = maker.along(self.LINE, 1000, self.tides())
        parts = maker.stretches(steps, 1)
        self.assertGreater(len(parts), 5)
        self.assertEqual(sum(parts, []), steps)
        for a, b in zip(steps, steps[1:]):
            self.assertLess(river.km(*a[:2], *b[:2]), 1)

    def test_a_river_like_another_changes_as_much(self):
        t = self.tides()
        whole = t.like(52.0, 1.0, (52.0, 1.0), ("F", 52.0, 1.2), 1.0)
        half = t.like(52.0, 1.0, (52.0, 1.0), ("F", 52.0, 1.2), .5)
        self.assertAlmostEqual(abs(whole[1]), .5)
        self.assertAlmostEqual(np.degrees(np.angle(half[1])), -20)

    def test_an_end_that_is_not_known_is_refused(self):
        with self.assertRaises(ValueError):
            maker.along(self.LINE[:2], 1000, self.tides())


class Fit(unittest.TestCase):
    """A gauge's own waves, found again from made-up readings."""

    def setUp(self):
        self.times = np.datetime64("2026-01-01T00:00") + np.arange(
            0, 200 * 1440, 15).astype("timedelta64[m]")
        self.speeds = build_tides.speeds(NAMES)
        self.sea = np.array([.05, 1.0, .3, .1, .02], complex)
        self.own = self.sea * np.array(
            [1, .9 * np.exp(-.6j), .9 * np.exp(-.6j), 1.5, 1])
        self.e = river.turning(self.times, NAMES, 52.0)
        self.true = (self.e @ self.own).real
        self.levels = 4.2 + self.true + np.random.default_rng(1).normal(
            0, .1, len(self.times))

    def test_all_the_readings(self):
        self.levels[500:900] = np.nan
        self.levels[2000] = 80  # a spike
        ok = river.usable(self.levels)
        mean, got = river.fit_full(self.e, self.levels, ok, NAMES, self.sea)
        self.assertAlmostEqual(mean, 4.2, 1)
        np.testing.assert_allclose(got, self.own, atol=.02)

    def test_what_heights_count_from(self):
        levels = np.array([-1.0, 0, 3])  # falls 1.5 m below its mean of .5
        sea, lowest = river.mean_above(.5, levels, 3.0)
        self.assertAlmostEqual(sea, 3.2)
        self.assertAlmostEqual(lowest, 1.48, 2)
        # One that falls with the sea: a year's lowest isn't the lowest.
        sea, lowest = river.mean_above(.3, np.array([-2.5, 3]), 3.0)
        self.assertAlmostEqual(lowest, 3.0)
        # The same, on a scale of its own.
        sea, lowest = river.mean_above(4.0, np.array([1.2, 6]), 3.0)
        self.assertAlmostEqual(sea, 3.0)
        self.assertAlmostEqual(lowest, 3.0)

    def test_a_gauge_that_dries_still_gives_the_whole_tide(self):
        dry = np.maximum(self.levels, 4.0)  # it stands on mud
        ok = river.usable(dry)
        _, got = river.fit_upper(self.e, dry, ok, self.speeds, self.sea)
        np.testing.assert_allclose(got[1], self.own[1], atol=.08)
        ours, sea = ((self.e @ w).real for w in (got, self.sea))
        self.assertLess(river.minutes_out(self.true, ok, ours), 8)
        self.assertGreater(river.minutes_out(self.true, ok, sea), 25)


class Dammed(unittest.TestCase):
    def test_a_gauge_from_before_the_dams_is_not_used(self):
        import make_gauge_fix
        old = {"lat": 51.738, "lon": 3.903, "to": 1970}  # a lake since 1971
        self.assertTrue(make_gauge_fix.gone(old))
        self.assertFalse(make_gauge_fix.gone({**old, "to": 2022}))
        self.assertFalse(make_gauge_fix.gone({**old, "lat": 51.35}))


if __name__ == "__main__":
    unittest.main()
