"""Inland squares: they fill the gaps between the coast squares, join a
pack next to them or make one of their own, and leave every pack and
square already there with the same key.

Run from the repo root:  python3 -m unittest discover tests
"""

import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
for sub in ("tide_pack", "chart_pack", "area_pack"):
    sys.path.insert(0, os.path.join(ROOT, sub))

import add_inland  # noqa: E402
import areas  # noqa: E402
import build_basemap  # noqa: E402
import make_grid  # noqa: E402

INLAND = {k: a for k, a in areas.AREAS.items() if a.get("inland")}


def square(key, w, s, pack="", kb=100, country="gb", tides=""):
    return dict(key=key, west=str(w), south=str(s), east=str(w + 1),
                north=str(s + 1), pack=pack, est_kb=kb, country=country,
                tides=tides)


def pack(key, squares, kb, country="gb"):
    return dict(key=key, country=country, countries=country, est_kb=str(kb),
                squares=" ".join(squares), description="", west="0",
                south="0", east="1", north="1")


def cells(*spots):
    """Squares of one degree on the equator's rows, {key: bounds}."""
    return {f"{x},{y}": (float(x), float(y), x + 1.0, y + 1.0)
            for x, y in spots}


class GridTest(unittest.TestCase):
    def test_the_middle_of_england_is_filled(self):
        for key in ("n51w002", "n52w002", "n52w003"):
            a = areas.AREAS[key]
            self.assertEqual(a["country"], "gb")
            self.assertIn(key, areas.PACKS[a["pack"]]["squares"])
        self.assertEqual(areas.AREAS["n52w003"]["name"], "Birmingham")

    def test_gaps_round_the_world_are_filled(self):
        # New Zealand, Italy, Iceland, Japan, France (Paris), Madagascar.
        for lon, lat in ((170, -44.5), (12.6, 42.5), (-18, 64.7),
                         (138.5, 36.5), (2.35, 48.85), (47, -19)):
            w = make_grid.width_for(int(lat // 1))
            west = -180 + (lon + 180) // w * w
            self.assertIn(make_grid.square_key(west, int(lat // 1)),
                          areas.AREAS, (lon, lat))

    def test_the_middle_of_a_continent_and_greenland_stay_out(self):
        self.assertNotIn("n39w099", areas.AREAS)            # Kansas
        self.assertNotIn("gl", {a["country"] for a in INLAND.values()})

    def test_they_have_no_tides_currents_or_depths(self):
        self.assertGreater(len(INLAND), 1000)
        for k, a in INLAND.items():
            self.assertIsNone(areas.tide_source(k), k)
            self.assertIsNone(areas.currents_source(k), k)
            self.assertEqual(areas.depth_sources(k), [], k)
            self.assertIn("inland", a["tides_note"], k)
        self.assertIn("Baltic", areas.AREAS["n59e018"]["tides_note"])

    def test_the_map_builds_without_depths(self):
        bands = build_basemap.depth_bands(({}, (0, 0, 1, 1), None, []), None)
        self.assertEqual(set(bands), {"depth10", "depth5", "depth2",
                                      "dries"})
        self.assertTrue(all(b.is_empty for b in bands.values()))

    def test_packs_of_their_own_say_so(self):
        for p, info in areas.PACKS.items():
            inland = [k in INLAND for k in info["squares"]]
            self.assertEqual(p.endswith("_inland"), all(inland), p)
            if all(inland):
                self.assertTrue(info["name"].startswith("Inland "), p)
                self.assertTrue(info["description"].startswith("Land from"))


class GapsTest(unittest.TestCase):
    def test_width_is_the_shorter_way_across(self):
        # A strip 2 wide and 12 tall is about 220 km across.
        w = add_inland.gap_widths(cells(*((x, y) for x in (0, 1)
                                          for y in range(12))))
        self.assertAlmostEqual(w["0,5"], 222, delta=4)

    def test_narrow_gaps_are_filled_and_wide_ones_are_not(self):
        wide = cells(*((x, y) for x in range(12) for y in range(12)))
        self.assertEqual(add_inland.choose_gaps(wide, 1000), set())
        narrow = cells(*((x + 40, y) for x in range(8) for y in range(12)))
        self.assertEqual(add_inland.choose_gaps({**wide, **narrow}, 1000),
                         set(narrow))

    def test_what_is_left_closed_in_is_filled_too(self):
        # 144 squares are left out above, but not when small is that big.
        wide = cells(*((x, y) for x in range(12) for y in range(12)))
        self.assertEqual(add_inland.choose_gaps(wide, 1000, small=144),
                         set(wide))


class PacksTest(unittest.TestCase):
    def test_it_joins_the_pack_with_the_most_edge(self):
        around = [square("a", 0, 1, "p"), square("b", 1, 0, "q"),
                  square("c", 1, 2, "q")]
        packs = [pack("p", ["a"], 100), pack("q", ["b", "c"], 5000)]
        got = add_inland.choose_pack((1, 1, 2, 2), "gb", around, packs, 1000)
        self.assertEqual(got["key"], "q")

    def test_a_full_pack_or_another_country_is_passed_over(self):
        around = [square("a", 0, 1, "p"), square("b", 1, 0, "q"),
                  square("c", 2, 1, "r", country="ie")]
        packs = [pack("p", ["a"], 100),
                 pack("q", ["b"], make_grid.GROUP_KB - 10),
                 pack("r", ["c"], 1, country="ie")]
        got = add_inland.choose_pack((1, 1, 2, 2), "gb", around, packs, 1000)
        self.assertEqual(got["key"], "p")
        got = add_inland.choose_pack((1, 1, 2, 2), "gb", around[1:], packs,
                                     1000)
        self.assertIsNone(got)

    def test_joining_and_taking_out_again(self):
        p = pack("p", ["b"], 100)
        p["description"] = f"Coast from {make_grid.where((0, 0, 1, 1))}."
        before = dict(p)
        coast = square("b", 0, 0, "p")
        s = square("a", 1, 0, kb=1200, tides="inland")
        add_inland.join(s, p)
        self.assertEqual((s["pack"], p["squares"], p["est_kb"]),
                         ("p", "a b", 1300))
        self.assertEqual((p["west"], p["east"]), ("0", "2"))
        self.assertIn(make_grid.where((0, 0, 2, 1)), p["description"])
        squares, packs = add_inland.without_inland([coast, s], [p])
        self.assertEqual(squares, [coast])
        self.assertEqual({k: str(v) for k, v in packs[0].items()}, before)

    def test_real_sizes_come_from_the_list_and_are_kept(self):
        new = [dict(square("n00e000", 0, 0), est_kb=100),
               dict(square("n00e001", 1, 0), est_kb=100),
               dict(square("n00e002", 2, 0), est_kb=100)]
        before = [dict(square("n00e000", 0, 0), tides="inland", est_kb="700"),
                  dict(square("n00e001", 1, 0), tides="inland", est_kb="800"),
                  # a coast square that has since become an inland one
                  dict(square("n00e002", 2, 0), tides="fes", est_kb="900")]
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "areas.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"areas": [{"key": "n00e000",
                                      "downloadBytes": 5 * 1024}]}, f)
            self.assertEqual(add_inland.give_sizes(new, before, path), 1)
        self.assertEqual([s["est_kb"] for s in new], [5, 800, 100])

    def test_the_rest_make_packs_under_the_limit(self):
        rows = [dict(square(f"s{x}", x, 0, kb=9000), region="X",
                     batch="coasts", towns=[(9 - x, f"Town {x}", "")])
                for x in range(4)]
        packs = add_inland.inland_packs(rows, "Austria", "europe")
        self.assertEqual(sum(len(p["squares"].split()) for p in packs), 4)
        for p in packs:
            self.assertLessEqual(p["est_kb"], make_grid.GROUP_KB)
            self.assertTrue(p["name"].startswith("Inland Austria: Town"))


if __name__ == "__main__":
    unittest.main()
