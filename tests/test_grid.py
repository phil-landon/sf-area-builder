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

    def test_about_five_thousand_squares_in_about_1400_packs(self):
        self.assertGreater(len(areas.AREAS), 4500)
        self.assertLess(len(areas.AREAS), 5500)
        self.assertGreater(len(areas.PACKS), 700)
        self.assertLess(len(areas.PACKS), 1600)

    def test_every_square_is_in_exactly_one_pack(self):
        seen = {}
        for p, info in areas.PACKS.items():
            for k in info["squares"]:
                self.assertNotIn(k, seen, f"{k} in {p} and {seen.get(k)}")
                seen[k] = p
        self.assertEqual(set(seen), set(areas.AREAS))

    def test_packs_are_at_most_about_twenty_megabytes(self):
        # Estimated sizes; the estimate can be 30% out, so the grouping
        # stops at 16 MB.
        for p, info in areas.PACKS.items():
            self.assertLessEqual(info["est_kb"], make_grid.GROUP_KB, p)
            self.assertEqual(info["est_kb"],
                             sum(areas.AREAS[k]["est_kb"]
                                 for k in info["squares"]), p)

    def test_a_pack_is_one_country_and_one_batch(self):
        for p, info in areas.PACKS.items():
            for k in info["squares"]:
                self.assertEqual(areas.AREAS[k]["country"], info["country"], p)
                self.assertEqual(areas.AREAS[k]["batch"], info["batch"], p)

    def test_a_pack_stays_within_its_box(self):
        for p, info in areas.PACKS.items():
            w, s, e, n = info["bounds"]
            self.assertLessEqual(e - w, make_grid.GROUP_MAX_W + 1e-9, p)
            self.assertLessEqual(n - s, make_grid.GROUP_MAX_H + 1e-9, p)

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
            self.assertLessEqual(len(keys) / plan.MAX_JOBS, 4)
            seen += keys
        self.assertEqual(sorted(seen), sorted(areas.expand(["all"])))
        self.assertEqual(plan.monthly(7), plan.monthly(1))

    def test_bad_parts_are_refused(self):
        for bad in ("coasts:0/4", "coasts:5/4", "coasts:half"):
            with self.assertRaises(SystemExit):
                plan.select([bad])


if __name__ == "__main__":
    unittest.main()
