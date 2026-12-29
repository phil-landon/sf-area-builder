"""The list of sea life and the files made from it (photo_model/build.py).

The model itself isn't built here: it needs a 1.7 GB download. The build
checks it, and stops if it isn't good enough.
"""

import base64
import gzip
import json
import os
import re
import sys
import tempfile
import unittest

import yaml

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "photo_model"))
import build  # noqa: E402


class KindsTest(unittest.TestCase):
    def setUp(self):
        self.kinds = build.read_kinds()

    def test_every_kind_is_whole(self):
        for k in self.kinds:
            self.assertRegex(k["name"], r"^[A-Z][a-z]+ [a-z-]+$")
            self.assertTrue(k["common"].strip(), k["name"])
            self.assertIn(k["subject"], build.SUBJECTS, k["name"])
            self.assertIn(k["warning"], build.WARNINGS, k["name"])

    def test_no_name_is_there_twice(self):
        for column in ("name", "common"):
            names = [k[column].lower() for k in self.kinds]
            self.assertEqual(len(names), len(set(names)), column)

    def test_every_subject_has_kinds(self):
        self.assertEqual({k["subject"] for k in self.kinds},
                         set(build.SUBJECTS))

    def test_the_dangerous_ones_say_so(self):
        by_name = {k["name"]: k["warning"] for k in self.kinds}
        for name, warning in (("Echiichthys vipera", "venomous_spines"),
                              ("Trachinus draco", "venomous_spines"),
                              ("Physalia physalis", "stings_badly"),
                              ("Lagocephalus sceleratus", "poisonous")):
            self.assertEqual(by_name[name], warning)

    def test_the_ones_that_can_kill_say_so(self):
        by_name = {k["name"]: k for k in self.kinds}
        for name in ("Chironex fleckeri", "Carukia barnesi",
                     "Chiropsalmus quadrumanus", "Physalia physalis",
                     "Hapalochlaena maculosa", "Hapalochlaena lunulata",
                     "Hapalochlaena fasciata", "Conus geographus",
                     "Synanceia verrucosa", "Hydrophis schistosus",
                     "Zosimus aeneus", "Lagocephalus sceleratus"):
            self.assertEqual(by_name[name]["deadly"], "1", name)
        for k in self.kinds:
            self.assertIn(k["deadly"], ("", "1"), k["name"])
            if k["deadly"]:
                self.assertTrue(k["warning"], k["name"])

    def test_no_name_says_it_is_harmless(self):
        for k in self.kinds:
            self.assertNotRegex(k["common"].lower(),
                                r"\b(safe|harmless|edible)\b")

    def test_seas_are_known_ones(self):
        for k in self.kinds:
            seas = k["seas"].split()
            self.assertEqual(seas, sorted(set(seas)), k["name"])
            self.assertLessEqual(set(seas), set(build.SEAS), k["name"])
        for sea in build.SEAS:
            here = sum(sea in k["seas"].split() for k in self.kinds)
            self.assertGreater(here, 40, sea)


class GroupsTest(unittest.TestCase):
    def setUp(self):
        self.groups = build.read_kinds(build.GROUPS)

    def test_every_group_is_whole(self):
        names = [g["name"] for g in self.groups]
        self.assertEqual(len(names), len(set(names)))
        for g in self.groups:
            for language in build.LANGUAGES:
                self.assertTrue(g[language].strip(), g["name"])
            self.assertIn(g["subject"], build.SUBJECTS)
            self.assertIn(g["warning"], build.WARNINGS)
            self.assertTrue(g["warning"] or not g["deadly"], g["name"])

    def test_kinds_and_groups_fit(self):
        subject = {g["name"]: g["subject"] for g in self.groups}
        kinds = build.read_kinds()
        for k in kinds:
            if k["group"]:
                self.assertEqual(subject[k["group"]], k["subject"], k["name"])
        self.assertEqual({k["group"] for k in kinds} - {""}, set(subject))

    def test_a_group_says_so_when_one_of_it_can_kill(self):
        deadly = {g["name"] for g in self.groups if g["deadly"]}
        for k in build.read_kinds():
            # Sharks: a few can kill, and "It can bite" is said of them all.
            if k["deadly"] and k["group"] != "Selachii":
                self.assertIn(k["group"], deadly, k["name"])


class FilesTest(unittest.TestCase):
    kind = {"name": "Mola mola", "common": "Ocean sunfish",
            "subject": "fish", "warning": "", "deadly": "", "group": "",
            "seas": "channel westMed"}

    def test_numbers_survive_the_rounding(self):
        v = [0.5, -0.5, 0.1, 0.0, -0.013]
        k = build.pack_kinds([self.kind], [v])["kinds"][0]
        back = [(b - 256 if b > 127 else b) * k["scale"]
                for b in base64.b64decode(k["numbers"])]
        for a, b in zip(v, back, strict=True):
            self.assertAlmostEqual(a, b, delta=k["scale"])

    def test_an_older_app_still_finds_what_it_reads(self):
        group = {"name": "Conus", "en": "Cone shell", "fr": "f", "de": "d",
                 "es": "e", "subject": "shell", "warning": "stings_badly",
                 "deadly": "1"}
        out = build.pack_kinds([self.kind], [[1.0]], [group])
        self.assertEqual(out["format"], 1)
        k = out["kinds"][0]
        for old in ("name", "common", "subject", "warning", "scale",
                    "numbers"):
            self.assertIn(old, k)
        self.assertIs(k["deadly"], False)
        self.assertEqual(k["areas"], ["channel", "westMed"])
        self.assertIs(out["groups"][0]["deadly"], True)
        self.assertEqual(out["groups"][0]["words"]["en"], "Cone shell")

    def test_a_missing_vector_is_an_error(self):
        with self.assertRaises(ValueError):
            build.pack_kinds([self.kind, self.kind], [[1.0]])

    def test_the_same_data_makes_the_same_file(self):
        with tempfile.TemporaryDirectory() as d:
            a = build.write_gz(d, "kinds", ".json", b"{}")
            b = build.write_gz(d, "kinds", ".json", b"{}")
            c = build.write_gz(d, "kinds", ".json", b"[]")
            self.assertEqual(a, b)
            self.assertNotEqual(a["url"], c["url"])
            path = os.path.join(d, os.path.basename(a["url"]))
            self.assertEqual(os.path.getsize(path), a["size"])
            self.assertEqual(gzip.open(path).read(), b"{}")


class KeepTest(unittest.TestCase):
    model = {"url": "life/model-a.onnx.gz", "version": "a", "size": 1,
             "sha256": "b", "unpacked": 2}

    def live(self, folder, **other):
        path = os.path.join(folder, "live.json")
        with open(path, "w") as f:
            json.dump({"format": build.FORMAT, "size": build.SIZE,
                       "mean": build.MEAN, "std": build.STD,
                       "model": self.model} | other, f)
        return path

    def test_the_published_recogniser_is_kept_as_it_is(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(build.kept_model(self.live(d)), self.model)

    def test_none_published_or_asked_for_builds_one(self):
        self.assertIsNone(build.kept_model(None))
        self.assertIsNone(build.kept_model("no/such/live.json"))

    def test_one_for_other_photo_settings_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(SystemExit):
                build.kept_model(self.live(d, size=336))


class WorkflowTest(unittest.TestCase):
    def test_the_recogniser_only_changes_on_purpose(self):
        with open(os.path.join(ROOT, ".github", "workflows",
                               "photo-model.yml")) as f:
            job = yaml.safe_load(f)
        asked = job[True]["workflow_dispatch"]["inputs"]["new_model"]
        self.assertIs(asked["default"], False)
        steps = job["jobs"]["build"]["steps"]
        get = next(s for s in steps if "live.json --only" in s.get("run", ""))
        self.assertEqual(get["if"], "${{ !inputs.new_model }}")
        self.assertTrue(any("--keep live.json" in s.get("run", "")
                            for s in steps))

    def test_only_main_publishes_and_the_list_goes_last(self):
        with open(os.path.join(ROOT, ".github", "workflows",
                               "photo-model.yml")) as f:
            steps = yaml.safe_load(f)["jobs"]["build"]["steps"]
        # Any step that writes to the bucket: getting the list only reads.
        publish = [s for s in steps if re.search(
            r'aws s3 cp \S+ "s3://', s.get("run", ""))]
        self.assertEqual(len(publish), 1)
        self.assertEqual(publish[0]["if"], "github.ref == 'refs/heads/main'")
        copies = [x for x in publish[0]["run"].split("\n") if "s3 cp" in x]
        self.assertIn("life.json", copies[-1])
        self.assertFalse(any(re.search(r"s3 (rm|sync)", s.get("run", ""))
                             for s in steps))


if __name__ == "__main__":
    unittest.main()
