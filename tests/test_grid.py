"""The worldwide grid: every square belongs to one pack, packs stay small
and on one coast, keys are what the app and the workflow expect, and the
plan never asks GitHub for more than 256 jobs.

Run from the repo root:  python3 -m unittest discover tests
"""

import json
import os
import subprocess
import sys
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
for sub in ("tide_pack", "chart_pack", "area_pack"):
    sys.path.insert(0, os.path.join(ROOT, sub))

import areas  # noqa: E402
import make_grid  # noqa: E402
import plan  # noqa: E402


class GridTest(unittest.TestCase):
    def test_the_list_has_no_problems(self):
        self.assertEqual(areas.check(), [])

    def test_about_five_thousand_coast_squares_in_about_250_packs(self):
        coast = [a for a in areas.AREAS.values() if not a.get("inland")]
        self.assertGreater(len(coast), 4500)
        self.assertLess(len(coast), 5500)
        self.assertGreater(len(areas.PACKS), 180)
        self.assertLess(len(areas.PACKS), 400)

    def test_every_square_is_in_exactly_one_pack(self):
        seen = {}
        for p, info in areas.PACKS.items():
            for k in info["squares"]:
                self.assertNotIn(k, seen, f"{k} in {p} and {seen.get(k)}")
                seen[k] = p
        self.assertEqual(set(seen), set(areas.AREAS))

    def test_packs_are_at_most_twenty_megabytes(self):
        # Real sizes from the published list (make_grid.py --sizes).
        for p, info in areas.PACKS.items():
            self.assertLessEqual(info["est_kb"], make_grid.GROUP_KB, p)
            self.assertEqual(info["est_kb"],
                             sum(areas.AREAS[k]["est_kb"]
                                 for k in info["squares"]), p)

    def test_a_country_is_one_pack_unless_it_is_over_twenty_megabytes(self):
        kb, packs_of = {}, {}
        for k, a in areas.AREAS.items():
            if a.get("inland"):     # test_inland.py
                continue
            kb[a["country"]] = kb.get(a["country"], 0) + a["est_kb"]
            packs_of.setdefault(a["country"], set()).add(a["pack"])
        for c, total in kb.items():
            if total <= make_grid.GROUP_KB:
                self.assertEqual(len(packs_of[c]), 1, c)
                self.assertIn(areas.PACKS[next(iter(packs_of[c]))]["kind"],
                              ("country", "countries"), c)
            else:
                self.assertGreater(len(packs_of[c]), 1, c)
                for p in packs_of[c]:
                    self.assertEqual(areas.PACKS[p]["kind"], "area", c)
                    self.assertEqual(areas.PACKS[p]["countries"], [c], p)

    def test_known_packs(self):
        self.assertEqual(areas.PACKS["ie"]["name"], "Ireland")
        self.assertEqual(areas.PACKS["ie"]["kind"], "country")
        # Uruguay (about 1 MB) goes with its neighbour Argentina.
        uy = areas.AREAS["s35w055"]["pack"]
        self.assertIn("ar", areas.PACKS[uy]["countries"])
        self.assertEqual(areas.PACKS[uy]["kind"], "countries")
        # The UK (about 85 MB) is split into areas; the Solent is in one.
        solent = areas.PACKS[areas.AREAS["n50w002"]["pack"]]
        self.assertEqual(solent["kind"], "area")
        self.assertEqual(solent["country"], "gb")

    def test_a_pack_of_countries_is_named_by_them(self):
        for p, info in areas.PACKS.items():
            if info["kind"] != "countries":
                continue
            self.assertGreater(len(info["countries"]), 1, p)
            self.assertLessEqual(len(info["countries"]),
                                 make_grid.MAX_COUNTRIES, p)
            self.assertLessEqual(info["est_kb"], make_grid.GROUP_KB, p)
            for c in info["countries"]:
                self.assertIn(areas.COUNTRIES[c][1], info["name"], p)

    def test_an_area_is_one_stretch_of_coast(self):
        # Every square is near another of its pack (pieces off the coast
        # are folded in only when near), so an area is never two coasts
        # far apart.
        for p, info in areas.PACKS.items():
            if info["kind"] != "area" or len(info["squares"]) < 2:
                continue
            boxes = [areas.AREAS[k]["bounds"] for k in info["squares"]]
            for i, b in enumerate(boxes):
                near = min(make_grid.box_gap(b, c)
                           for j, c in enumerate(boxes) if j != i)
                self.assertLessEqual(near, make_grid.PIECE_GAP_DEG, p)

    def test_batches_and_left_out_places(self):
        batches = {a["batch"] for a in areas.AREAS.values()}
        self.assertEqual(batches, set(areas.BATCHES))
        countries = {a["country"] for a in areas.AREAS.values()}
        self.assertIn("gl", countries)       # Greenland, in the arctic batch
        self.assertEqual(areas.AREAS["n50w002"]["batch"], "popular")
        # The whole world: ice coasts are in the polar batch.
        polar = [a for a in areas.AREAS.values() if a["batch"] == "polar"]
        self.assertIn("aq", {a["country"] for a in polar})
        self.assertTrue(any(a["bounds"][1] >= 78 for a in polar))
        self.assertTrue(all(a["bounds"][3] <= 74 or a["batch"] == "polar"
                            for a in areas.AREAS.values()))
        # South of the global tide model's edge: no tides asked for.
        self.assertTrue(all(areas.tide_source(k) is None
                            for k, a in areas.AREAS.items()
                            if a["bounds"][1] < -80))

    def test_known_squares(self):
        solent = areas.AREAS["n50w002"]
        self.assertEqual(solent["bounds"], (-1.5, 50.0, 0.0, 51.0))
        self.assertEqual(solent["country"], "gb")
        self.assertEqual(areas.tide_source("n50w002"), "nws")
        self.assertIsNone(areas.tide_source("n59e018"))     # Baltic
        self.assertEqual(areas.currents_source("n41w074"), "noaa")
        self.assertIsNone(areas.currents_source("n50w002"))

    def test_names_never_repeat_within_a_country(self):
        # The app lists squares and packs by country; three squares off
        # Orkney and Shetland were all "Off Kirkwall".
        for items in (areas.AREAS, areas.PACKS):
            seen = {}
            for k, a in items.items():
                name = (a["country"], a["name"])
                self.assertNotIn(name, seen, f"{k} and {seen.get(name)}")
                seen[name] = k
        names = {k: areas.AREAS[k]["name"]
                 for k in ("n59w004", "n59w006", "n60w004")}
        self.assertEqual(names, {"n59w004": "North of Kirkwall",
                                 "n59w006": "West of Kirkwall",
                                 "n60w004": "West of Lerwick"})

    def test_compass(self):
        self.assertEqual(make_grid.compass(0, 10), "North")
        self.assertEqual(make_grid.compass(-10, 0), "West")
        self.assertEqual(make_grid.compass(7, -7), "Southeast")
        self.assertEqual(make_grid.compass(-10, 4), "West")
        self.assertEqual(make_grid.compass(-10, 6), "Northwest")
        self.assertEqual(make_grid.corner((-4, 59, -2, 60)), "59°N 4°W")
        self.assertEqual(make_grid.corner((30.5, -75, 33.5, -74)),
                         "75°S 30.5°E")

    def test_repeated_names_are_told_apart(self):
        def sq(key, w, s, near="", near_dir="", sea="", country="gb"):
            return dict(key=key, bounds=(w, s, w + 2, s + 1),
                        country=country, places=[], near=near,
                        near_dir=near_dir, sea=sea, country_name="X")
        squares = [
            sq("a", -4, 59, "Kirkwall", "North"),
            sq("b", -6, 59, "Kirkwall", "West"),
            sq("c", -6, 60, "Kirkwall", "West"),     # same way twice
            sq("d", -2, 58, "Wick", "East"),          # once: stays "Off"
            sq("e", 10, 70, sea="Weddell Sea"),
            sq("f", 12, 70, sea="Weddell Sea"),
            sq("g", 14, 70, sea="Weddell Sea", country="no"),
        ]
        make_grid.name_squares(squares)
        self.assertEqual([s["name"] for s in squares], [
            "North of Kirkwall", "West of Kirkwall (59°N 6°W)",
            "West of Kirkwall (60°N 6°W)", "Off Wick",
            "Weddell Sea (70°N 10°E)", "Weddell Sea (70°N 12°E)",
            "Weddell Sea"])

    def test_keys(self):
        self.assertEqual(make_grid.square_key(-1.5, 50), "n50w002")
        self.assertEqual(make_grid.square_key(0, 50), "n50e000")
        self.assertEqual(make_grid.square_key(-180, -34), "s34w180")
        self.assertEqual(make_grid.square_key(1.5, -1), "s01e001")

    def test_widths_divide_the_world(self):
        for lat0 in range(-85, 85):
            w = make_grid.width_for(lat0)
            self.assertAlmostEqual(360 / w, round(360 / w))
        self.assertEqual(make_grid.width_for(0), 1)
        self.assertEqual(make_grid.width_for(50), 1.5)
        self.assertEqual(make_grid.width_for(60), 2)
        self.assertEqual(make_grid.width_for(80), 3)    # never wider

    def test_shared_edges(self):
        a = (-1.5, 50, 0, 51)
        self.assertEqual(make_grid.shared_edge(a, (0, 50, 1.5, 51)),
                         ((0, 50), (0, 51)))
        self.assertEqual(make_grid.shared_edge(a, (-1.5, 51, 0, 52)),
                         ((-1.5, 51), (0, 51)))
        self.assertIsNone(make_grid.shared_edge(a, (0, 51, 1.5, 52)))  # corner
        self.assertIsNone(make_grid.shared_edge(a, (3, 50, 4.5, 51)))

    def test_grouping_keeps_to_the_limit_and_the_pairs(self):
        sq = [dict(key=f"s{i}", bounds=(i, 0, i + 1, 1), est_kb=600)
              for i in range(10)]
        pairs = [(i, i + 1) for i in range(9) if i != 4]   # a gap at 4-5
        groups = make_grid.group(sq, pairs, limit_kb=2000)
        for g in groups:
            self.assertLessEqual(sum(s["est_kb"] for s in g), 2000)
            xs = [s["bounds"][0] for s in g]
            self.assertFalse(min(xs) <= 4 and max(xs) >= 5, g)
        self.assertEqual(sum(len(g) for g in groups), 10)

    def test_box_gap_crosses_the_180th_meridian(self):
        self.assertEqual(make_grid.box_gap((0, 0, 1, 1), (1, 0, 2, 1)), 0)
        self.assertEqual(make_grid.box_gap((179, 0, 180, 1),
                                           (-180, 0, -179, 1)), 0)
        self.assertAlmostEqual(make_grid.box_gap((0, 0, 1, 1),
                                                 (0, 3, 1, 4)), 2)

    @staticmethod
    def _country(c, x, kb, continent="europe"):
        return [dict(key=f"{c}{i}", country=c, continent=continent,
                     bounds=(x + i, 0, x + i + 1, 1), est_kb=kb)
                for i in range(2)]

    def test_small_neighbours_join_each_other_first(self):
        # a 2 MB, b 2 MB, c 16 MB in a row: a and b join; then the pack
        # (4 MB, still small) joins c as there is room (20 MB).
        a = self._country("a", 0, 1024)
        b = self._country("b", 2, 1024)
        c = self._country("c", 4, 8 * 1024)
        packs = make_grid.join_small([a, b, c], {("a", "b"), ("b", "c")})
        self.assertEqual(len(packs), 1)
        # Over the limit, c stays alone.
        c = self._country("c", 4, 9 * 1024)
        packs = make_grid.join_small([a, b, c], {("a", "b"), ("b", "c")})
        self.assertEqual(sorted(len(p) for p in packs), [2, 4])

    def test_countries_that_are_not_neighbours_stay_apart(self):
        a = self._country("a", 0, 1024)
        b = self._country("b", 50, 1024)
        packs = make_grid.join_small([a, b], set())
        self.assertEqual(len(packs), 2)

    def test_neighbours_need_the_same_continent_and_to_be_near(self):
        sq = (self._country("a", 0, 1)
              + self._country("b", 2, 1)
              + self._country("c", 4, 1, continent="africa")
              + self._country("d", 9, 1))
        self.assertEqual(make_grid.country_neighbours(sq), {("a", "b")})

    def test_a_small_piece_joins_the_nearest_area_with_room(self):
        sq = [dict(key=f"s{i}", bounds=(x, 0, x + 1, 1), est_kb=kb)
              for i, (x, kb) in enumerate([(0, 9000), (10, 9000),
                                           (12, 1000), (40, 500)])]
        parts = make_grid.fold_pieces([[sq[0]], [sq[1]], [sq[2]], [sq[3]]])
        keys = sorted(sorted(s["key"] for s in p) for p in parts)
        # s2 joins s1 (1 degree away); s3 is too far from all of them.
        self.assertEqual(keys, [["s0"], ["s1", "s2"], ["s3"]])

    def test_expand(self):
        pack = areas.AREAS["n50w002"]["pack"]
        self.assertEqual(areas.expand(["n50w002"]), ["n50w002"])
        self.assertEqual(set(areas.expand([pack])),
                         set(areas.PACKS[pack]["squares"]))
        self.assertEqual(len(areas.expand(["all"])), len(areas.AREAS))
        with self.assertRaises(SystemExit):
            areas.expand(["solent"])


class PlanTest(unittest.TestCase):
    def test_never_more_than_250_jobs(self):
        keys = areas.expand(["all"])
        g = plan.groups(keys)
        self.assertLessEqual(len(g), 250)
        self.assertEqual(sum(len(x.split(",")) for x in g), len(keys))

    def test_small_runs_get_a_job_a_square(self):
        self.assertEqual(plan.groups(["a", "b"]), ["a", "b"])
        self.assertEqual(plan.groups([]), [])

    def test_the_plan_script(self):
        env = dict(os.environ, AREAS="", BRANCH_BUILD="1")
        out = subprocess.run([sys.executable, "area_pack/plan.py"], cwd=ROOT,
                             env=env, capture_output=True, text=True,
                             check=True).stdout
        self.assertEqual(sorted(json.loads(out)), sorted(plan.CHECK_SQUARES))
        env["AREAS"] = "popular"
        out = subprocess.run([sys.executable, "area_pack/plan.py"], cwd=ROOT,
                             env=env, capture_output=True, text=True,
                             check=True).stdout
        self.assertLessEqual(len(json.loads(out)), 250)
        env.update(AREAS="", BRANCH_BUILD="0")
        out = subprocess.run([sys.executable, "area_pack/plan.py"], cwd=ROOT,
                             env=env, capture_output=True, text=True,
                             check=True).stdout
        squares = sum(len(g.split(",")) for g in json.loads(out))
        self.assertLess(squares, len(areas.expand(["all"])) // 5)

    def test_parts_cover_a_batch_once(self):
        coasts = areas.expand(["coasts"])
        got = [k for n in range(1, 5) for k in plan.part(coasts, n, 4)]
        self.assertEqual(sorted(got), sorted(coasts))
        self.assertEqual(plan.select(["coasts:1/4", "coasts:2/4",
                                      "coasts:3/4", "coasts:4/4"]),
                         sorted(coasts))

    def test_six_months_rebuild_every_square(self):
        seen = []
        for month in range(1, 7):
            keys = plan.select([plan.monthly(month)])
            # No more than a few squares a job, so no job runs too long.
            self.assertLessEqual(len(keys) / plan.MAX_JOBS, 5)
            seen += keys
        self.assertEqual(sorted(seen), sorted(areas.expand(["all"])))
        self.assertEqual(plan.monthly(7), plan.monthly(1))

    def test_bad_parts_are_refused(self):
        for bad in ("coasts:0/4", "coasts:5/4", "coasts:half"):
            with self.assertRaises(SystemExit):
                plan.select([bad])


if __name__ == "__main__":
    unittest.main()
