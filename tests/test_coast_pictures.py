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


@unittest.skipUnless(CAN_DRAW, "needs scipy and Pillow")
class PieceTest(unittest.TestCase):
    def setUp(self):
        # Land on the left, 100 m high, with a lake; the sea on the right.
        self.cover = np.full((1500, 1000), 10, "u1")
        self.cover[:, 500:] = 80
        self.cover[200:300, 100:200] = 80
        self.high = np.full((750, 500), 100, "f4")
        self.high[:, 250:] = 0
        self.rgb = np.full((3, 1500, 1000), 800, "f4")

    def make(self, urls=("p", "c", "d"), kind="near", **swap):
        have = {"p": self.rgb, "c": self.cover, "d": self.high, **swap}

        def read(url, box, shape, how, bands=1):
            a = have[url]
            rows = np.arange(shape[-2]) * a.shape[-2] // shape[-2]
            cols = np.arange(shape[-1]) * a.shape[-1] // shape[-1]
            return a[..., rows[:, None], cols]
        with mock.patch.object(c, "read", read):
            return c.piece(kind, *((200, -8) if kind == "near" else (50, -2)),
                           urls)

    def test_a_piece_reads_back(self):
        b = self.make()
        n, high = struct.unpack_from("<II", b)
        picture = np.array(Image.open(io.BytesIO(b[8:8 + n])).convert("RGBA"))
        self.assertEqual(picture.shape[0], 1500)
        self.assertEqual(picture[700, 100, 3], 255)
        self.assertLess(picture[700, -20, 3], 5)
        # A lake up a hill is land.
        self.assertEqual(picture[250, 150, 3], 255)
        steps = np.frombuffer(gzip.decompress(b[8 + n:8 + n + high]), "<i2")
        heights = np.cumsum(steps.reshape(300, 300), axis=1)
        self.assertEqual(heights[150, 20], 400)
        self.assertEqual(heights[150, 290], 0)
        self.assertEqual(b[8 + n + high:], b"[]")

    def test_a_far_piece_has_the_names_by_the_sea(self):
        found = [("Inland", 50.5, -1.9, "t", 3, 0),
                 ("Port", 50.5, -1.51, "t", 3, 0)]
        with mock.patch.object(c, "read_names", return_value=found):
            b = self.make(kind="far")
        self.assertEqual(json.loads(b[8 + sum(struct.unpack_from("<II", b)):]),
                         [["Port", 50.5, -1.51, "t", 3]])

    def test_open_sea_has_none(self):
        self.assertIsNone(self.make(c=np.full((1500, 1000), 80, "u1"),
                                    d=np.zeros((750, 500), "f4")))
        self.assertIsNone(self.make(urls=(None, None, None)))

    def test_land_without_a_picture_says_so(self):
        self.assertEqual(self.make(urls=(None, "c", "d")), "none")
        self.assertEqual(self.make(p=np.zeros((3, 1500, 1000), "f4")), "none")

    def test_build_and_what_it_says(self):
        def piece(kind, s, w, urls):
            if kind == "far":
                return b"far"
            return b"near" if (s, w) in ((200, -8), (203, -5)) else None
        with tempfile.TemporaryDirectory() as out, \
                mock.patch.object(c, "sources", return_value=("p", "c", "d")), \
                mock.patch.object(c, "piece", piece):
            made = c.build(out, ["50_-2", "51_-2"], {(50, -2)})
            self.assertEqual(sorted(os.listdir(os.path.join(out, "near"))),
                             ["200_-8.coast", "203_-5.coast"])
        self.assertEqual(sorted(made["far"]), ["50_-2", "51_-2"])
        self.assertEqual(made["near"], {"50_-2": 0b1000000000000001})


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

    def test_a_square_not_made_is_not_called_sea(self):
        got = c.make_list([self.made])
        self.assertEqual(got["near"], {"50_-2": "8001"})
        self.assertEqual(got["none"], ["51_-2"])

    def test_a_square_not_made_keeps_what_was_published(self):
        live = {"version": c.VERSION, "far": ["51_-2", "50_-1"],
                "near": {"51_-2": "ffff"}, "none": []}
        got = c.make_list([self.made], live)
        self.assertEqual(got["far"], ["50_-2", "51_-2"])
        self.assertEqual(got["near"]["51_-2"], "ffff")
        self.assertEqual(got["none"], [])
        # Not from pieces made another way.
        old = c.make_list([self.made], {**live, "version": "v0"})
        self.assertEqual(old["none"], ["51_-2"])


if __name__ == "__main__":
    unittest.main()
