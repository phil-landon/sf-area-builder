"""Inland squares: they fill the gaps between a country's coast squares,
join a pack next to them and leave every pack and square already there with
the same key.

Run from the repo root:  python3 -m unittest discover tests
"""

import os
import sys
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
for sub in ("tide_pack", "chart_pack", "area_pack"):
    sys.path.insert(0, os.path.join(ROOT, sub))

import add_inland  # noqa: E402
import areas  # noqa: E402
import make_grid  # noqa: E402


def square(key, w, s, pack="", kb=100, country="gb"):
    return dict(key=key, west=str(w), south=str(s), east=str(w + 1),
                north=str(s + 1), pack=pack, est_kb=kb, country=country)


def pack(key, squares, kb, country="gb"):
    return dict(key=key, country=country, est_kb=str(kb),
                squares=" ".join(squares), description="", west="0",
                south="0", east="1", north="1")


class InlandTest(unittest.TestCase):
    def test_the_middle_of_england_is_filled(self):
        for key in ("n51w002", "n52w002", "n52w003"):
            a = areas.AREAS[key]
            self.assertEqual(a["country"], "gb")
            self.assertIn(key, areas.PACKS[a["pack"]]["squares"])
            self.assertIsNone(areas.tide_source(key))
            self.assertIn("inland", a["tides_note"])
        self.assertEqual(areas.AREAS["n52w003"]["name"], "Birmingham")

    def test_the_baltic_keeps_its_own_words(self):
        self.assertIn("Baltic", areas.AREAS["n59e018"]["tides_note"])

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

    def test_joining_updates_the_pack(self):
        p = pack("p", ["b"], 100)
        p["description"] = f"Coast from {make_grid.where((0, 0, 1, 1))}."
        s = square("a", 1, 0, kb=1200)
        add_inland.join(s, p)
        self.assertEqual(s["pack"], "p")
        self.assertEqual(p["squares"], "a b")
        self.assertEqual(p["est_kb"], 1300)
        self.assertEqual((p["west"], p["east"]), ("0", "2"))
        self.assertIn(make_grid.where((0, 0, 2, 1)), p["description"])


if __name__ == "__main__":
    unittest.main()
