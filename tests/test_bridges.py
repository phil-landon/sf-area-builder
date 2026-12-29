"""The world's bridges file: what is kept, what is one bridge, its names."""

import gzip
import json
import math
import os
import sys
import tempfile
import unittest

import numpy as np
import shapely

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "area_pack"))
import bridges  # noqa: E402


def road(line, name="", wet=(0.1, 0.9), **more):
    return {"from": "map", "line": line, "name": name, "wet": list(wet),
            **more}


def east(lat, west=1.0, metres=300, off=0.0):
    """A line going east, about [metres] long, [off] metres to the north."""
    y = lat + off / bridges.METRES
    k = bridges.METRES * math.cos(math.radians(lat))
    return [[west, y], [west + metres / k, y]]


def names(got):
    return sorted(n for n, _, _ in got)


def contents(path):
    with open(path, "rb") as f:
        return f.read()


class BridgesTest(unittest.TestCase):
    def test_only_sea_marks_of_bridges_and_cables(self):
        def mark(at, **tags):
            return bridges.from_mark({"at": at, "tags": tags})
        line = [[1, 50], [1.1, 50]]
        got = mark(line, **{"seamark:type": "bridge", "name": "A"})
        assert got == {"from": "mark", "line": line, "cable": False,
                       "area": False, "name": "A"}
        assert mark(line, **{"seamark:type": "cable_overhead"})["cable"]
        assert mark(line, **{"seamark:type": "buoy_lateral"}) is None
        assert mark(line, highway="primary", maxheight="4") is None

    def test_no_height_is_kept(self):
        got = list(bridges.noaa_records({
            "geometry": {"type": "Polygon", "coordinates": [
                [[1, 50], [1.1, 50], [1.1, 50.1], [1, 50]]]},
            "properties": {"CATBRG": "fixed bridge", "OBJNAM": "B ",
                           "VERCLR": 17.0}}, 1, False))
        assert got == [{"from": "chart", "scale": 1, "cable": False,
                        "line": [[1, 50], [1.1, 50], [1.1, 50.1], [1, 50]],
                        "area": True, "name": "B", "foot": False}]

    def test_the_two_ways_of_a_motorway_are_one_and_a_railway_is_not(self):
        got = bridges.join([
            road(east(50, off=0), "A1"),
            road(east(50, off=25), "Long Bridge"),
            road(east(50, off=40), "Main Line", rail=True),
            road(east(50, off=400), "Far Road")])
        assert names(got) == ["", "Far Road", "Long Bridge"]

    def test_pieces_end_to_end_are_one(self):
        a, b = east(50), east(50, west=east(50)[1][0])
        got = bridges.join([road(a, wet=(0.5, 1)), road(b, "B", wet=(0, 0.5))])
        assert len(got) == 1 and got[0][0] == "B"
        # Only the part over the water, and a little to each side.
        xs = [x for x, _ in got[0][2]]
        k = bridges.METRES * math.cos(math.radians(50))
        assert 400 < (max(xs) - min(xs)) * k < 440

    def test_a_jetty_is_no_bridge(self):
        line = east(50)
        assert not bridges.join([road(line, foot=True, wet=(0.2, 1))])
        assert bridges.join([road(line, foot=True, wet=(0.2, 0.8))])
        # A road that seems to end in the water is a crudely drawn shore.
        assert bridges.join([road(line, wet=(0.2, 1))])

    def test_the_chart_adds_only_what_the_map_lacks(self):
        k = bridges.METRES * math.cos(math.radians(50))

        def chart(line, name="", **more):
            return {"from": "chart", "scale": 1, "line": line, "name": name,
                    "wet": [0, 1], **more}
        x = 1 + 150 / k
        y = 50 + 20 / bridges.METRES
        box = [[x, 50], [x + 0.0004, 50], [x + 0.0004, y], [x, y], [x, 50]]
        away = [[a, b + 0.02] for a, b in box]
        got = bridges.join([road(east(50)), chart(box, "Charted", area=True),
                            chart(away, "Only charted", area=True),
                            chart(east(50, off=10), cable=True)])
        assert names(got) == ["", "Charted", "Only charted"]
        assert [c for _, c, _ in got].count(True) == 1

    def test_names(self):
        assert bridges.best_name([None, "A12", "Forth Bridge"], False) == (
            "Forth Bridge")
        assert bridges.best_name(["A12"], False) == "A12"
        assert bridges.best_name(["East Coast Line"], True) == ""
        assert bridges.best_name([], False) == ""
        for name in ("Øresundsbron", "Skyebrua", "Erasmusbrug", "Kiel Hochbrücke",
                     "Galata Köprüsü", "Pont de Ré", "明石海峡大橋"):
            assert bridges.BRIDGE_WORDS.search(name), name

    def test_where_a_line_is_over_water(self):
        # Land each side of a channel 0.004 degrees wide, in chart squares of
        # 0.001; a second channel is land to the chart.
        land = [shapely.box(0, 0, 0.048, 0.1), shapely.box(0.052, 0, 0.0795, 0.1),
                shapely.box(0.080, 0, 0.1, 0.1)]
        squares = np.ones((100, 100), np.uint8)
        squares[:, 48:52] = 0

        def wet(x1, x2, area=False):
            return bridges.wet_part([[x1, 0.05], [x2, 0.05]], area,
                                    shapely.STRtree(land), (0, 0, 0.1, 0.1),
                                    squares)
        a, b = wet(0.046, 0.054)
        assert abs(a - 0.25) < 0.02
        assert abs(b - 0.75) < 0.02
        assert wet(0.01, 0.03) is None
        # Up a river the chart takes for land, but near water it shows.
        assert wet(0.078, 0.082)
        squares[:] = 1
        assert wet(0.078, 0.082) is None

    def test_the_file(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        records = os.path.join(folder.name, "in.jsonl")
        bridges.write(records, [road(east(50), "Å"), road(east(-10), "B")])
        out = os.path.join(folder.name, "out.json.gz")
        bridges.merge(out, [records])
        d = json.loads(gzip.decompress(contents(out)))
        assert d["format"] == 1
        assert [(n, c) for n, c, _ in d["bridges"]] == [("B", 0), ("Å", 0)]
        line = d["bridges"][1][2]
        assert line[:2] == [10000, 500000] and line[3] == 0
        # A second run gives the same file.
        first = contents(out)
        bridges.merge(out, [records])
        assert contents(out) == first


if __name__ == "__main__":
    unittest.main()
