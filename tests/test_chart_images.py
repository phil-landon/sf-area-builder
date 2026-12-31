"""The chart images: which tiles, and above all that a part of a chart, which
the chart service sends without a word, is never kept."""

import datetime
import importlib.util
import os
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "area_pack"))


def _load(name):
    spec = importlib.util.spec_from_file_location(
        "chart_" + name, os.path.join(ROOT, "chart_images", name + ".py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


build, publish = _load("build"), _load("publish")
SIZE = 256


def picture(lines, solid=255):
    """A white picture with [lines] black lines on it."""
    a = np.full((SIZE, SIZE, 4), 255, np.uint8)
    a[..., 3] = solid
    for i in range(lines):
        a[i * 4, :, :3] = 0
    return a


BLANK = picture(0, solid=0)
WHOLE, PART = picture(40), picture(20)
JOB = (13, 1, 1)


def server(*answers):
    """Gives [answers] in turn, then the last again and again."""
    left = list(answers)
    return lambda url: left.pop(0) if len(left) > 1 else left[0]


def fetched(*answers):
    done = build.fetch_all([JOB], server(*answers), lambda s: None)
    return build.unpack(done[JOB])


class CompleteTest(unittest.TestCase):
    def test_two_that_agree_are_kept(self):
        self.assertTrue((fetched(WHOLE, WHOLE) == WHOLE).all())

    def test_a_part_first_is_not_kept(self):
        self.assertTrue((fetched(PART, WHOLE, WHOLE) == WHOLE).all())

    def test_a_part_twice_loses_to_the_whole(self):
        # The whole came once, so the two parts aren't enough.
        self.assertTrue(
            (fetched(PART, WHOLE, PART, WHOLE) == WHOLE).all())

    def test_blank_first_is_asked_again(self):
        self.assertTrue(
            (fetched(BLANK, BLANK, WHOLE, WHOLE) == WHOLE).all())

    def test_nothing_there_stays_blank(self):
        self.assertEqual(build.drawn(fetched(BLANK)), 0)

    def test_failed_requests_do_not_count(self):
        self.assertTrue(
            (fetched(None, WHOLE, None, WHOLE) == WHOLE).all())

    def test_never_the_same_twice_fails(self):
        with self.assertRaises(build.Unsettled):
            fetched(*(picture(5 + 5 * n) for n in range(build.PASSES)))

    def test_no_answer_fails(self):
        with self.assertRaises(build.Unsettled):
            fetched(None)

    def test_a_label_moved_still_agrees(self):
        b = WHOLE.copy()
        b[200:204, 10:60, :3] = 0
        self.assertTrue(build.agree(WHOLE, b))
        self.assertFalse(build.agree(WHOLE, PART))


class TilesTest(unittest.TestCase):
    def test_neighbours_share_no_tile_and_leave_no_gap(self):
        for z in range(10, 15):
            a = set(build.tiles_of((-72, 41, -71, 42), z))
            b = set(build.tiles_of((-71, 41, -70, 42), z))
            both = set(build.tiles_of((-72, 41, -70, 42), z))
            self.assertFalse(a & b)
            self.assertEqual(a | b, both)

    def test_a_small_square_has_a_tile_at_every_zoom(self):
        p = build.plan((-72, 41, -71.5, 41.4), [])
        for z in range(build.MIN_ZOOM, build.ALL_ZOOM + 1):
            self.assertTrue(p[z])
        self.assertEqual(p[build.CLOSE_ZOOM], [])

    def test_near_a_place(self):
        tiles = build.tiles_of((-72, 41, -71, 42), 14)
        got = build.near(tiles, 14, [(41.5, -71.5)], 5)
        x, y = build.tile_xy(41.5, -71.5, 14)
        self.assertIn((int(x), int(y)), got)
        # A tile is about 1.8 km there, so about 7 across.
        self.assertTrue(30 < len(got) < 60, len(got))

    def test_a_picture_url_covers_its_block_and_gutter(self):
        url = build.picture_url(14, 100, 100)
        self.assertIn(f"WIDTH={build.BLOCK * 512 + 128}", url)

    def test_zoom_14_is_asked_for_with_its_depth_figures(self):
        # Above 88 the service leaves them out at this zoom.
        dpi = {z: int(build.picture_url(z, 1, 1).split("&DPI=")[1])
               for z in (13, 14, 15)}
        self.assertLessEqual(dpi[14], 88)
        self.assertEqual((dpi[13], dpi[15]), (120, 120))


class FileTest(unittest.TestCase):
    def test_round_trip(self):
        tiles = {(13, 2, 1): b"abc", (12, 1, 0): b"xy", (13, 2, 2): b"abc"}
        data = build.write({"key": "k"}, tiles)
        self.assertEqual(build.read(data), ({"key": "k"}, tiles))
        self.assertEqual(data.count(b"abc"), 1)

    def test_a_tile_keeps_its_clear_parts(self):
        import io
        from PIL import Image
        a = np.zeros((512, 512, 4), np.uint8)
        a[:256] = 255
        im = np.asarray(Image.open(io.BytesIO(build.encode(a)))
                        .convert("RGBA"))
        self.assertEqual((im[0, 0, 3], im[500, 0, 3]), (255, 0))
        a[..., 3] = 0
        self.assertIsNone(build.encode(a))


class SquareTest(unittest.TestCase):
    """A whole square, with pictures the real size."""

    def setUp(self):
        self.was = (build.MIN_ZOOM, build.ALL_ZOOM)
        build.MIN_ZOOM = build.ALL_ZOOM = 10
        n = build.BLOCK * build.TILE
        self.full = np.full((n, n, 4), 255, np.uint8)
        self.full[::16, :, :3] = 0
        self.empty = np.zeros((n, n, 4), np.uint8)

    def tearDown(self):
        build.MIN_ZOOM, build.ALL_ZOOM = self.was

    def make(self, a, before=None):
        return build.build("n41w072", [], before, lambda url: a,
                           lambda s: None)

    def test_entry_and_file(self):
        entry, data = self.make(self.full)
        header, tiles = build.read(data)
        self.assertEqual(header["depths"], "feet")
        self.assertEqual(len(tiles), header["tiles"])
        self.assertEqual(entry["bytes"], len(data))
        self.assertIn(entry["version"], entry["url"])
        # Much less than before is refused, the same is not.
        self.make(self.full, entry)
        with self.assertRaises(build.Unsettled):
            self.make(self.full, {"drawn": entry["drawn"] * 2})

    def test_gone_blank_is_refused_never_there_is_not(self):
        self.assertIsNone(self.make(self.empty))
        with self.assertRaises(build.Unsettled):
            self.make(self.empty, {"drawn": 1.0})


class PublishTest(unittest.TestCase):
    def test_every_square_once_a_month(self):
        days = [publish.plan("", [], d) for d in range(1, 29)]
        self.assertEqual(sorted(k for d in days for k in d),
                         publish.squares())
        self.assertIn("n41w072", publish.squares())

    def test_missing_and_named(self):
        live = [{"key": "n41w072"}]
        got = publish.plan("missing", live, 1)
        self.assertNotIn("n41w072", got)
        self.assertEqual(len(got), publish.PER_RUN)
        self.assertEqual(publish.plan("n41w072", live, 1), ["n41w072"])
        with self.assertRaises(SystemExit):
            publish.plan("n50w002", live, 1)

    def test_made_before_a_day(self):
        every = [{"key": k, "made": "2027-01-02"} for k in publish.squares()]
        every[3]["made"] = "2026-12-31"
        gone = every.pop(5)["key"]
        self.assertEqual(publish.plan("before:2027-01-02", every, 1),
                         [every[3]["key"], gone])
        self.assertEqual(len(publish.plan("before:2027-01-03", every, 1)),
                         publish.PER_RUN)
        with self.assertRaises(ValueError):
            publish.plan("before:tomorrow", every, 1)

    def test_list_keeps_squares_not_made(self):
        got = publish.merge([{"key": "b", "v": 1}, {"key": "a", "v": 1}],
                            [{"key": "b", "v": 2}])
        self.assertEqual(got, [{"key": "a", "v": 1}, {"key": "b", "v": 2}])

    def test_stale(self):
        now = datetime.datetime(2026, 12, 26,
                                tzinfo=datetime.timezone.utc)
        old = now - datetime.timedelta(days=5)
        objects = {"charts/us/a-1.sfchartimg": (old, 1),
                   "charts/us/a-2.sfchartimg": (old, 1),
                   "charts/us/a-3.sfchartimg": (now, 1),
                   "charts/charts.json": (old, 1),
                   "us/x-1.sfarea.gz": (old, 1)}
        live = [{"key": "a", "url": "charts/us/a-2.sfchartimg"},
                {"key": "z", "empty": True}]
        self.assertEqual(publish.stale(live, objects, now),
                         ["charts/us/a-1.sfchartimg"])
        self.assertEqual(publish.stale([], objects, now), [])

    def test_room_counts_only_the_charts(self):
        # On 2026-12-28 other pictures in the bucket stopped every chart.
        with tempfile.TemporaryDirectory() as d:
            def room(charts):
                path = os.path.join(d, "objects.txt")
                with open(path, "w") as f:
                    f.write("2026-12-28 04:00:00 40000000000 coast/a.bin\n"
                            f"2026-12-28 04:00:00 {charts} "
                            "charts/us/a-1.sfchartimg\n")
                argv = ["publish.py", "room", "--objects", path, "--add", d]
                with mock.patch.object(sys, "argv", argv):
                    publish.main()
            room(1_000_000)
            with self.assertRaises(SystemExit):
                room(publish.MOST_BYTES + 1)


if __name__ == "__main__":
    unittest.main()
