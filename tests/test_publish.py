"""Publishing to the bucket: a failed area keeps its live pack, a list
that can't be read stops the publish, and old packs are only deleted
when no list names them and they are a week old.

On 2026-12-09 an unreadable live list dropped six areas from every
phone; these tests check areas.json never loses an area silently.

Run from the repo root:  python3 -m unittest discover tests
"""

import datetime
import json
import os
import sys
import tempfile
import unittest

from test_area_places import _builder

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "area_pack"))

import publish  # noqa: E402

UTC = datetime.timezone.utc
NOW = datetime.datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def _ls(*rows):
    """Text as `aws s3 ls --recursive` prints it."""
    return "\n".join(f"{d} 10:00:00 {n:10d} {name}" for d, n, name in rows)


def _site_dir(out, built):
    os.makedirs(os.path.join(out, "areas"))
    for key in built:
        with open(os.path.join(out, "areas", f"{key}.json"), "w") as f:
            json.dump({"key": key, "url": f"xx/{key}-new.sfarea.gz"}, f)


class ParseObjectsTest(unittest.TestCase):
    def test_reads_names_dates_and_sizes(self):
        got = publish.parse_objects(
            "2026-12-12 10:00:00     123456 gb/n50w002-abc.sfarea.gz\n"
            "                           PRE gb/\n"
            "2026-12-12 10:05:00        900 areas.json\n")
        self.assertEqual(set(got), {"gb/n50w002-abc.sfarea.gz", "areas.json"})
        when, size = got["gb/n50w002-abc.sfarea.gz"]
        self.assertEqual(size, 123456)
        self.assertEqual(when, datetime.datetime(2026, 12, 12, 10, 0,
                                                 tzinfo=UTC))

    def test_names_with_spaces_are_kept_whole(self):
        got = publish.parse_objects(
            "2026-12-12 10:00:00 5 notes/a b.txt")
        self.assertIn("notes/a b.txt", got)


class KeepLiveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bap = _builder()  # import once: numpy can't be imported twice

    def _publish(self, built, objects, live):
        out = tempfile.mkdtemp()
        _site_dir(out, built)
        objects_path = os.path.join(out, "objects.txt")
        with open(objects_path, "w") as f:
            f.write(objects)
        live_path = None
        if live is not None:
            live_path = os.path.join(out, "live.json")
            with open(live_path, "w") as f:
                f.write(live if isinstance(live, str) else json.dumps(live))
        self.bap.write_index(out, objects_path, live_path)
        return json.load(open(os.path.join(out, "areas.json")))["areas"]

    def test_a_failed_area_keeps_the_live_entry(self):
        live = {"areas": [{"key": "n50w002", "version": "abc",
                           "url": "gb/n50w002-abc.sfarea.gz"}]}
        objects = _ls(("2026-12-01", 900, "areas.json"),
                      ("2026-12-01", 5, "gb/n50w002-abc.sfarea.gz"))
        listing = self._publish(["n59e018"], objects, live)
        by_key = {e["key"]: e for e in listing}
        self.assertEqual(by_key["n50w002"]["url"], "gb/n50w002-abc.sfarea.gz")
        self.assertIn("n59e018", by_key)
        # The place comes from areas.py, not the old entry.
        self.assertEqual(by_key["n50w002"]["country"], "gb")

    def test_a_renamed_area_is_listed_by_its_new_name(self):
        import areas
        live = {"areas": [{"key": "n59w004", "version": "abc",
                           "name": "Off Kirkwall", "description": "Old.",
                           "url": "gb/n59w004-abc.sfarea.gz"}]}
        objects = _ls(("2026-12-01", 900, "areas.json"),
                      ("2026-12-01", 5, "gb/n59w004-abc.sfarea.gz"))
        listing = self._publish(["n59e018"], objects, live)
        by_key = {e["key"]: e for e in listing}
        self.assertEqual(by_key["n59w004"]["name"],
                         areas.AREAS["n59w004"]["name"])
        self.assertEqual(by_key["n59w004"]["description"],
                         areas.AREAS["n59w004"]["description"])
        self.assertEqual(by_key["n59w004"]["version"], "abc")

    def test_an_unreadable_live_list_stops_the_publish(self):
        objects = _ls(("2026-12-01", 900, "areas.json"))
        for live in (None, "not json"):
            with self.assertRaises(SystemExit) as ctx:
                self._publish(["n59e018"], objects, live)
            self.assertIn("not publishing", str(ctx.exception.code))

    def test_a_live_pack_missing_from_the_bucket_stops_the_publish(self):
        live = {"areas": [{"key": "n50w002",
                           "url": "gb/n50w002-abc.sfarea.gz"}]}
        objects = _ls(("2026-12-01", 900, "areas.json"))
        with self.assertRaises(SystemExit) as ctx:
            self._publish(["n59e018"], objects, live)
        self.assertIn("n50w002", str(ctx.exception.code))

    def test_a_brand_new_bucket_publishes_what_was_built(self):
        listing = self._publish(["n59e018"], "", None)
        self.assertEqual([e["key"] for e in listing], ["n59e018"])

    def test_nothing_missing_needs_no_live_list(self):
        import areas
        objects = _ls(("2026-12-01", 900, "areas.json"))
        listing = self._publish(list(areas.AREAS), objects, None)
        self.assertEqual(len(listing), len(areas.AREAS))


class StaleObjectsTest(unittest.TestCase):
    def test_only_old_unlisted_packs_go(self):
        listing = {"areas": [{"key": "n50w002",
                              "url": "gb/solent-new.sfarea.gz"}]}
        objects = publish.parse_objects(_ls(
            ("2026-12-01", 5, "gb/solent-old.sfarea.gz"),    # old, unlisted
            ("2026-12-18", 5, "gb/solent-mid.sfarea.gz"),    # too recent
            ("2026-12-01", 5, "gb/solent-new.sfarea.gz"),    # listed
            ("2026-12-01", 5, "areas.json"),                 # never
            ("2026-12-01", 5, "odbl.html"),                  # never
        ))
        self.assertEqual(publish.stale_objects(listing, objects, NOW),
                         ["gb/solent-old.sfarea.gz"])

    def test_an_empty_new_list_deletes_nothing(self):
        out = tempfile.mkdtemp()
        lst, objs = (os.path.join(out, n) for n in ("a.json", "o.txt"))
        with open(lst, "w") as f:
            json.dump({"areas": []}, f)
        with open(objs, "w") as f:
            f.write(_ls(("2026-12-01", 5, "gb/solent-old.sfarea.gz")))
        argv = sys.argv
        sys.argv = ["publish.py", "stale", "--list", lst, "--objects", objs]
        try:
            with self.assertRaises(SystemExit) as ctx:
                publish.main()
        finally:
            sys.argv = argv
        self.assertIn("empty", str(ctx.exception.code))


if __name__ == "__main__":
    unittest.main()
