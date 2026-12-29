"""Which areas count as firing ranges, and one file from several sources."""

import gzip
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "area_pack"))

import firing_ranges as fr  # noqa: E402


def box(w, s, e, n):
    return {"type": "Polygon",
            "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}


class WhatCounts(unittest.TestCase):
    def test_the_map(self):
        sea = {"seamark:type": "military_practice_area"}
        firing = {**sea, fr.SEAMARK: "firing_danger_area", "name": "X5009"}
        self.assertEqual(fr.from_map(firing, box(0, 50, 1, 51))["name"],
                         "X5009")
        self.assertIsNone(fr.from_map(
            {**sea, fr.SEAMARK: "submarine_exercise_area"},
            box(0, 50, 1, 51)))
        self.assertIsNotNone(fr.from_map({"military": "danger_area"},
                                         box(0, 50, 1, 51)))
        self.assertIsNone(fr.from_map({"military": "danger_area",
                                       "disused": "yes"},
                                      box(0, 50, 1, 51)))
        for name in ("Unstable Land - Old Mine", "Wreck Exclusion Zone",
                     "Minefield"):
            self.assertIsNone(fr.from_map({"military": "danger_area",
                                           "name": name},
                                          box(0, 50, 1, 51)))
        self.assertIsNone(fr.from_map({"military": "base"},
                                      box(0, 50, 1, 51)))
        # A place without an outline can't be crossed.
        self.assertIsNone(fr.from_map(firing, {"type": "Point",
                                               "coordinates": [0, 50]}))

    def test_europe(self):
        def one(**p):
            return fr.from_europe(p, box(0, 50, 1, 51))
        self.assertIsNotNone(one(type_1="Firing Area", status="Active"))
        self.assertIsNone(one(type_1="Firing Area", status="Deactivated"))
        self.assertIsNone(one(type_1="Submarine exercise", status="Active"))
        self.assertIsNone(one(type_1="Munitions dump", status="Active"))

    def test_the_us(self):
        self.assertIsNotNone(fr.from_us(
            {"CATMPA": "firing danger area", "INFORM": "33 CFR 334.950"},
            box(0, 50, 1, 51)))
        self.assertIsNone(fr.from_us(
            {"CATMPA": " ", "INFORM": "33 CFR 165.1141"},
            box(0, 50, 1, 51)))


class OneFile(unittest.TestCase):
    def test_merge(self):
        def r(name, *b):
            return {"from": "map", "name": name, "kind": "",
                    "rings": box(*b)["coordinates"]}
        with tempfile.TemporaryDirectory() as d:
            land = os.path.join(d, "land.json")
            with open(land, "w", encoding="utf-8") as f:
                json.dump({"features": [{"geometry": box(0, 50, 5, 52)}]}, f)
            path = os.path.join(d, "in.jsonl")
            with open(path, "w", encoding="utf-8") as f:
                for x in (r("", 1, 49, 2, 50.1), r("Lulworth", 1, 49.05, 2, 50.1),
                          # Inside it with another name, so its own range.
                          r("Inner", 1.2, 49.5, 1.4, 50),
                          # Ashore.
                          r("Plain", 2, 51, 3, 51.5)):
                    f.write(json.dumps(x) + "\n")
            out = os.path.join(d, "out.json.gz")
            fr.merge(out, land, [path])
            with gzip.open(out) as f:
                done = json.load(f)
        self.assertEqual(sorted(x[0] for x in done["ranges"]),
                         ["Inner", "Lulworth"])
        ring = next(x for x in done["ranges"] if x[0] == "Lulworth")[1][0]
        self.assertEqual(len(ring), 8)
        lon, lat = sum(ring[::2]), sum(ring[1::2])
        self.assertTrue(10000 <= lon <= 20000 and 490000 <= lat <= 501000)


if __name__ == "__main__":
    unittest.main()
