"""The file of where anchoring is banned (area_pack/anchor_bans.py)."""

import gzip
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "area_pack"))

from shapely.geometry import Point, shape  # noqa: E402

import anchor_bans as bans  # noqa: E402


def square(x, y, size=0.1):
    return [[x, y], [x + size, y], [x + size, y + size], [x, y + size], [x, y]]


def feature(ring, **properties):
    return {"type": "Feature", "properties": properties,
            "geometry": {"type": "Polygon", "coordinates": [ring]}}


def restricted(ring, code, **more):
    return feature(ring, RESTRN=code, **more)["geometry"], {
        "RESTRN": code, **more}


def found(records):
    return sorted((r["kind"], round(bans.as_polygon(r["polygon"]).area, 4))
                  for r in records)


class AnchorBansTest(unittest.TestCase):
    def test_codes_however_they_are_written(self):
        self.assertEqual(bans.kind_of("1,7,11"), "ban")
        self.assertEqual(bans.kind_of("(2:1,7)"), "ban")
        self.assertEqual(bans.kind_of(["2", "8"]), "rule")
        # 11 is no diving and 12 diving with rules: neither is anchoring.
        for other in ("11", "12,21", "7", "", None, "(1:11)"):
            self.assertIsNone(bans.kind_of(other), other)

    def test_dates(self):
        self.assertEqual(bans.dates_of("--0615", "--0915"), ["0615", "0915"])
        for bad in (("--0615", None), ("2026", "2027"), ("--1315", "--0101")):
            self.assertIsNone(bans.dates_of(*bad))

    def test_words_without_where_else_to_look(self):
        for note, left in (
                ("See French sailing directions.", ""),
                ("Buoyed", "Buoyed"),
                ("Zone interdite (voir Instructions Nautiques).",
                 "Zone interdite."),
                ("In this area, anchoring is prohibited (see French sailing "
                 "directions).", "In this area, anchoring is prohibited."),
                ("No\n entry. For further details, see French sailing "
                 "directions.", "No entry."), (None, "")):
            self.assertEqual(bans.words_of(note), left)

    def test_volunteers_words(self):
        tag = bans.TAG
        got = bans.world([
            feature(square(1, 50), **{tag: "no_fishing;no_anchoring"}),
            feature(square(2, 50), **{tag: "restricted_anchoring"}),
            feature(square(3, 50), **{tag: "no_entry"})])["areas"]
        self.assertEqual([r["kind"] for r in got], ["ban", "rule"])

    def test_france_keeps_the_words_in_both_languages(self):
        got = bans.france(
            [feature(square(6, 43), restrn="2", persta="--0601",
                     perend="--0930", inform="Over 24 metres",
                     ninfom="Plus de\n24 mètres"),
             feature(square(7, 43), restrn="3", inform=None)],
            [feature(square(6, 42, 2))])
        self.assertEqual(len(got["areas"]), 1)
        r = got["areas"][0]
        self.assertEqual((r["note"], r["note_local"], r["dates"]),
                         ("Over 24 metres", "Plus de 24 mètres",
                          ["0601", "0930"]))
        self.assertEqual(len(got["covered"]), 1)

    def test_a_bay_behind_the_territorial_sea_is_covered_too(self):
        # The line runs along 43 north with the coast behind it, and another
        # country's water starts past the sea's other side.
        line = {"geometry": {"type": "LineString",
                             "coordinates": [[6, 43], [8, 43]]}}
        got = bans.france([], [feature(
            [[6, 42.8], [8, 42.8], [8, 43], [6, 43], [6, 42.8]])], [line])
        water = [shape({"type": "Polygon", "coordinates": c})
                 for c in got["covered"]]
        self.assertTrue(any(w.contains(Point(7, 43.2)) for w in water))
        self.assertFalse(any(w.contains(Point(7, 42.7)) for w in water))
        self.assertFalse(any(w.contains(Point(8.1, 43.1)) for w in water))

    def test_a_list_that_came_back_half_empty_is_noticed(self):
        def found(ours, water=5):
            return {"areas": [["ban", "fr"]] * ours + [["rule", "us"]] * 2,
                    "covered": [[]] * water}
        self.assertEqual(bans.shrunk(found(500), found(500)), [])
        # A few go every month.
        self.assertEqual(bans.shrunk(found(450), found(500)), [])
        self.assertEqual(bans.shrunk(found(250), found(500)),
                         ["fr ban: 250, was 500"])
        self.assertEqual(bans.shrunk(found(500, 0), found(500)),
                         ["stretches of water: 0, was 5"])

    def test_a_detailed_chart_wins_over_a_rough_one(self):
        # The harbour chart shows no ban where the coast's one still does.
        water = {"type": "Polygon", "coordinates": [square(0, 0)]}
        wide = {"type": "Polygon", "coordinates": [square(0, 0, 1)]}
        got = bans.united_states([
            (80000, [restricted(square(0, 0, 0.2), "1")], [wide]),
            (10000, [restricted(square(0.01, 0.01, 0.02), "2")], [water])])
        self.assertEqual(found(got["areas"]), [("ban", 0.03), ("rule", 0.0004)])

    def test_an_area_cut_by_the_edge_of_a_chart_is_one_again(self):
        got = bans.united_states([
            (10000, [restricted(square(0, 0), "1", INFORM="A")], []),
            (10000, [restricted(square(0.1, 0), "1", INFORM="A")], [])])
        self.assertEqual(found(got["areas"]), [("ban", 0.02)])

    def test_merge(self):
        fr = {"areas": [bans.record("ban", "fr", bans.as_polygon(
            [square(6, 43)]), ["0601", "0930"], "No", "Non")],
            "covered": [[square(6, 43, 1)]]}
        osm = {"areas": [
            bans.record("ban", "osm", bans.as_polygon([square(6.01, 43)])),
            bans.record("rule", "osm", bans.as_polygon([square(8, 43)]))],
            "covered": []}
        got = bans.merge([fr, osm, fr], "2026-12-29")
        # One from France though listed twice, one from volunteers where
        # France's list has none, and England's own.
        self.assertEqual([(a[0], a[1], a[2]) for a in got["areas"]],
                         [("ban", "fr", "0601-0930"), ("ban", "gb", ""),
                          ("rule", "osm", "")])
        self.assertEqual(got["areas"][0][5][0],
                         [600000, 4300000, 10000, 0, 0, 10000, -10000, 0])
        self.assertTrue(got["covered"])

    def test_a_hole_is_kept_and_a_crossed_outline_is_mended(self):
        hole = bans.as_polygon([square(0, 0), square(0.02, 0.02, 0.05)])
        self.assertEqual(len(bans.rings(hole)), 2)
        bow = bans.as_polygon([[[0, 0], [1, 1], [1, 0], [0, 1], [0, 0]]])
        self.assertEqual(len(bans.polygons(bow)), 2)

    def test_england(self):
        (r,) = bans.england()
        area = bans.as_polygon(r["polygon"])
        self.assertTrue(area.is_valid)
        x, y = area.centroid.coords[0]
        self.assertAlmostEqual(y, 54.755, delta=0.01)
        self.assertAlmostEqual(x, -3.49, delta=0.02)

    @unittest.skipUnless(shutil.which("osmium"), "needs osmium")
    def test_filter(self):
        nodes = "".join(
            f'<node id="{i + 1}" version="1" lat="{y}" lon="{x}"/>'
            for i, (x, y) in enumerate(square(1, 50)[:4]))
        refs = "".join(f'<nd ref="{i}"/>' for i in (1, 2, 3, 4, 1))
        with tempfile.TemporaryDirectory() as d:
            src, out = os.path.join(d, "in.osm"), os.path.join(d, "out")
            with open(src, "w", encoding="utf-8") as f:
                f.write(f'<osm version="0.6">{nodes}<way id="7" version="1">'
                        f'{refs}<tag k="{bans.TAG}" v="no_anchoring"/></way>'
                        f'<way id="8" version="1">{refs}'
                        f'<tag k="natural" v="reef"/></way></osm>')
            bans.filter_pbf(src, out)
            self.assertEqual(found(bans.world(bans.read(out))["areas"]),
                             [("ban", 0.01)])

    def test_the_file_can_be_read_back(self):
        with tempfile.TemporaryDirectory() as d:
            one, out = os.path.join(d, "a.json"), os.path.join(d, "b.gz")
            with open(one, "w", encoding="utf-8") as f:
                json.dump({"areas": [], "covered": []}, f)
            bans.main(["merge", out, one])
            with gzip.open(out) as f:
                self.assertEqual(json.load(f)["format"], bans.FORMAT)


if __name__ == "__main__":
    unittest.main()
