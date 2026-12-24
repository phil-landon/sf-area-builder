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


class FilesTest(unittest.TestCase):
    kind = {"name": "Mola mola", "common": "Ocean sunfish",
            "subject": "fish", "warning": ""}

    def test_numbers_survive_the_rounding(self):
        v = [0.5, -0.5, 0.1, 0.0, -0.013]
        k = build.pack_kinds([self.kind], [v])["kinds"][0]
        back = [(b - 256 if b > 127 else b) * k["scale"]
                for b in base64.b64decode(k["numbers"])]
        for a, b in zip(v, back, strict=True):
            self.assertAlmostEqual(a, b, delta=k["scale"])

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


class WorkflowTest(unittest.TestCase):
    def test_only_main_publishes_and_the_list_goes_last(self):
        with open(os.path.join(ROOT, ".github", "workflows",
                               "photo-model.yml")) as f:
            steps = yaml.safe_load(f)["jobs"]["build"]["steps"]
        publish = [s for s in steps if "aws s3 cp" in s.get("run", "")]
        self.assertEqual(len(publish), 1)
        self.assertEqual(publish[0]["if"], "github.ref == 'refs/heads/main'")
        copies = [x for x in publish[0]["run"].split("\n") if "s3 cp" in x]
        self.assertIn("life.json", copies[-1])
        self.assertFalse(any(re.search(r"s3 (rm|sync)", s.get("run", ""))
                             for s in steps))


if __name__ == "__main__":
    unittest.main()
