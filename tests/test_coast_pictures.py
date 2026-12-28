"""The 3D pieces of coast: which squares, what is sea, the file, the list.

Run from the repo root:  python3 -m unittest tests.test_coast_pictures
"""

import gzip
import io
import json
import os
import struct
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "area_pack"))
import coast_pictures as c  # noqa: E402

try:
    import scipy  # noqa: F401
    from PIL import Image
    CAN_DRAW = True
except ImportError:
    CAN_DRAW = False


class SquaresTest(unittest.TestCase):
    def test_the_coast_and_its_neighbours(self):
        q = c.squares([(50, -180)])
        self.assertEqual(len(q), 9)
        self.assertTrue(q[(50, -180)])
        # Joined up at 180 degrees.
        self.assertFalse(q[(50, 179)])

    def test_the_land_further_in(self):
        land = c.inland_squares()
        # Denver, Budapest and Nairobi, but no coast, no open sea and no
        # Antarctica.
        for q in ((39, -105), (47, 19), (-2, 36)):
            self.assertIn(q, land)
        self.assertFalse(land & set(c.squares(c.coast_squares())))
        self.assertNotIn((30, -40), c.land_squares())
        self.assertTrue(all(s >= -60 for s, _ in land))
        groups = " ".join(c.plan(120, land=True)).split()
        self.assertEqual(len(groups), len(land))
        self.assertEqual(len(set(groups)), len(land))

    def test_every_square_is_in_one_group(self):
        groups = c.plan(120)
        self.assertEqual(len(groups), 120)
        every = " ".join(groups).split()
        self.assertEqual(len(every), len(set(every)))
        self.assertEqual(len(every), len(c.squares(c.coast_squares())))

    def test_tile_names(self):
        self.assertEqual(c.tile(50, -2), "N50W002")
        self.assertEqual(c.tile(-42, 174), "S42E174")

    def test_no_answer_is_not_a_missing_file(self):
        with mock.patch.object(c.urllib.request, "urlopen",
                               side_effect=OSError), \
                mock.patch.object(c.time, "sleep"):
            with self.assertRaises(OSError):
                c.there("https://example.invalid/x")


class WideSquaresTest(unittest.TestCase):
    def test_wide_squares_are_whole(self):
        # 1.5 degrees wide there: none is left out between two of them.
        got = c.coast_squares()
        for w in range(-6, 2):
            self.assertIn((50, w), got)
        self.assertEqual(len(got), len(set(got)))
        self.assertTrue(all(-180 <= w < 180 for _, w in got))


@unittest.skipUnless(CAN_DRAW, "needs scipy and Pillow")
class PieceTest(unittest.TestCase):
    def setUp(self):
        # Land on the left, 100 m high, with a lake; the sea on the right.
        self.cover = np.full((2784, 1800), 10, "u1")
        self.cover[:, 900:] = 80
        self.cover[400:500, 100:200] = 80
        self.high = np.full((1392, 900), 100, "f4")
        self.high[:, 450:] = 0
        self.rgb = np.full((3, 2784, 1800), 800, "f4")

    def make(self, urls=("p", "c", "d"), kind="near", **swap):
        have = {"p": self.rgb, "c": self.cover, "d": self.high, **swap}

        def read(url, box, shape, how, bands=1):
            a = have[url]
            rows = np.arange(shape[-2]) * a.shape[-2] // shape[-2]
            cols = np.arange(shape[-1]) * a.shape[-1] // shape[-1]
            return a[..., rows[:, None], cols]
        with mock.patch.object(c, "read", read):
            at = (400, -16) if kind == "near" else (50, -2)
            return c.pieces(kind, *at, urls)

    def test_a_piece_reads_back(self):
        got = self.make()
        # Four made together: the two on the right are all sea.
        self.assertEqual(sorted(got), [(400, -16), (400, -15), (401, -16),
                                       (401, -15)])
        self.assertIsNone(got[(400, -15)])
        self.assertIsNone(got[(401, -15)])
        b = got[(401, -16)]
        n, high = struct.unpack_from("<II", b)
        picture = np.array(Image.open(io.BytesIO(b[8:8 + n])).convert("RGBA"))
        self.assertEqual(picture.shape[0], 1392)
        self.assertEqual(picture[700, 100, 3], 255)
        self.assertEqual(picture[700, -20, 3], 255)
        # A lake up a hill is land.
        self.assertEqual(picture[450, 150, 3], 255)
        steps = np.frombuffer(gzip.decompress(b[8 + n:8 + n + high]), "<i2")
        heights = np.cumsum(steps.reshape(150, 150), axis=1)
        self.assertEqual(heights[75, 20], 400)
        self.assertEqual(b[8 + n + high:], b"[]")

    def test_a_far_piece_has_the_names_by_the_sea(self):
        found = [("Inland", 50.5, -1.9, "t", 3, 0),
                 ("Port", 50.5, -1.51, "t", 3, 0)]
        with mock.patch.object(c, "read_names", return_value=found):
            b = self.make(kind="far")[(50, -2)]
        self.assertEqual(json.loads(b[8 + sum(struct.unpack_from("<II", b)):]),
                         [["Port", 50.5, -1.51, "t", 3]])

    def test_far_from_any_sea_the_towns_have_names(self):
        found = [("City", 50.5, -1.9, "t", 1, 0),
                 ("Town", 50.2, -1.9, "t", 2, 0),
                 ("Hamlet", 50.5, -1.51, "t", 4, 0)]
        with mock.patch.object(c, "read_names", return_value=found):
            b = self.make(kind="far", c=np.full((2784, 1800), 10, "u1"))[
                (50, -2)]
        names = json.loads(b[8 + sum(struct.unpack_from("<II", b)):])
        self.assertEqual([n[0] for n in names], ["City", "Town"])

    def test_open_sea_has_none(self):
        sea = self.make(c=np.full((2784, 1800), 80, "u1"),
                        d=np.zeros((1392, 900), "f4"))
        self.assertEqual(set(sea.values()), {None})
        self.assertEqual(set(self.make(urls=(None, None, None)).values()),
                         {None})

    def test_land_without_a_picture_says_so(self):
        for got in (self.make(urls=(None, "c", "d")),
                    self.make(p=np.zeros((3, 2784, 1800), "f4"))):
            self.assertEqual(got[(400, -16)], "none")
            self.assertIsNone(got[(400, -15)])

    def test_build_and_what_it_says(self):
        def pieces(kind, s, w, urls):
            if kind == "far":
                return {(s, w): b"far"}
            return {(s + j, w + i): b"near"
                    if (s + j, w + i) in ((400, -16), (407, -9)) else None
                    for j in (0, 1) for i in (0, 1)}
        keep = {(j, i) for j in range(8) for i in range(8)}
        with tempfile.TemporaryDirectory() as out, \
                mock.patch.object(c, "sources", return_value=("p", "c", "d")), \
                mock.patch.object(c, "near_the_sea", return_value=keep), \
                mock.patch.object(c, "pieces", pieces):
            made = c.build(out, ["50_-2", "51_-2"], {(50, -2)})
            self.assertEqual(sorted(os.listdir(os.path.join(out, "near"))),
                             ["400_-16.coast", "407_-9.coast"])
        self.assertEqual(sorted(made["far"]), ["50_-2", "51_-2"])
        self.assertEqual(made["near"], {"50_-2": 1 | 1 << 63})

    def test_far_inland_has_no_near_pieces(self):
        # The square is land, with the sea to the east of it.
        def sources(s, w):
            return (None, None if w > 10 else "land", None)

        def read(url, box, shape, how, bands=1):
            return np.full(shape, 10, "u1")
        with mock.patch.object(c, "sources", sources), \
                mock.patch.object(c, "read", read):
            keep = c.near_the_sea(0, 10)
        # A piece is about 14 km across there.
        self.assertEqual({i for _, i in keep}, {6, 7})
        self.assertEqual(len(keep), 16)


class NamesTest(unittest.TestCase):
    def test_what_is_worth_a_name(self):
        self.assertEqual(c.name_of("division", "town", 0), ("t", 2))
        self.assertEqual(c.name_of("division", "city", 0, 90000), ("t", 1))
        # Not every bay called a city is one.
        self.assertEqual(c.name_of("division", "city", 0), ("t", 3))
        self.assertIsNone(c.name_of("division", "suburb", 0))
        self.assertEqual(c.name_of("water", "cape", 10), ("h", 3))
        self.assertEqual(c.name_of("land", "cliff", 4000), ("h", 3))
        self.assertIsNone(c.name_of("land", "cliff", 50))
        self.assertEqual(c.name_of("land", "cliff", 1), ("h", 4))
        self.assertEqual(c.name_of("land", "cliff", 1, None, True), ("h", 3))
        self.assertIsNone(c.name_of("land", "island", 900000))

    def test_a_name_that_can_be_read(self):
        self.assertEqual(c.latin({"primary": "Ύδρα", "common":
                                  [("en", "Hydra")]}), "Hydra")
        self.assertEqual(c.latin({"primary": "Göteborg", "common":
                                  [("en", "Gothenburg")]}), "Göteborg")
        self.assertEqual(c.latin({"primary": "Ύδρα", "common": None}), "Ύδρα")
        self.assertEqual(c.latin(None), "")

    def test_the_same_thing_in_bits_is_named_once(self):
        got = c.pick_names([("Head", 50.0, 0.0, "h", 3, 100),
                            ("Head", 50.01, 0.01, "h", 3, 900),
                            ("Head", 50.9, 0.0, "h", 3, 100),
                            ("Town", 50.0, 0.0, "t", 2, 0)])
        self.assertEqual([g[:3] for g in got],
                         [["Town", 50.0, 0.0], ["Head", 50.01, 0.01],
                          ["Head", 50.9, 0.0]])


class ListTest(unittest.TestCase):
    made = {"seen": ["50_-2", "50_-1"], "far": ["50_-2"],
            "near": {"50_-2": 0x8001, "50_-1": 0}, "none": []}

    def setUp(self):
        p = mock.patch.object(c, "squares", return_value=dict.fromkeys(
            [(50, -2), (50, -1), (51, -2)]))
        p.start()
        self.addCleanup(p.stop)
        # Land further in, beside them.
        p = mock.patch.object(c, "land_squares",
                              return_value={(50, -2), (48, 9)})
        p.start()
        self.addCleanup(p.stop)

    def test_a_square_not_made_is_not_called_sea(self):
        got = c.make_list([self.made])
        self.assertEqual(got["near"], {"50_-2": "0000000000008001"})
        self.assertEqual(got["none"], ["48_9", "51_-2"])

    def test_a_square_not_made_keeps_what_was_published(self):
        live = {"version": c.VERSION, "far": ["51_-2", "50_-1"],
                "near": {"51_-2": "ffff"}, "none": []}
        got = c.make_list([self.made], live)
        self.assertEqual(got["far"], ["50_-2", "51_-2"])
        self.assertEqual(got["near"]["51_-2"], "0" * 12 + "ffff")
        # Land that the list before didn't know of is not sea either.
        self.assertEqual(got["none"], ["48_9"])
        again = c.make_list([self.made], {**live, "far": ["51_-2", "48_9"]})
        self.assertEqual(again["none"], [])
        self.assertIn("48_9", again["far"])
        # Not from pieces made another way.
        old = c.make_list([self.made], {**live, "version": "v0"})
        self.assertEqual(old["none"], ["48_9", "51_-2"])


if __name__ == "__main__":
    unittest.main()
