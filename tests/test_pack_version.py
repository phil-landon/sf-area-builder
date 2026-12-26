"""A pack built again from the same data keeps its version and its published
file, so phones don't download it again; any change in the data gives it a
new one.

The version used to leave out only the day's own date. The chart's date was
added back, and tide constants kept from an earlier build carry the date
they were worked out, so every rebuild had a new version.

Run from the repo root:  python3 -m unittest discover tests
"""

import gzip
import hashlib
import json
import os
import shutil
import struct
import sys
import tempfile
import unittest
from unittest import mock

from test_area_places import _builder

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "area_pack"))

import build_group  # noqa: E402
import publish  # noqa: E402

KEY = "n50w002"


def _section(magic, meta, body=b"", tight=False):
    m = json.dumps(meta, separators=(",", ":") if tight else None).encode()
    return magic + struct.pack("<I", len(m)) + m + body


def _sections(day="2026-12-01", tides="2026-11-01", stations="2026-10-01",
              surveyed="2024-05-06", body=b"\x01\x02"):
    """A pack's sections, each with its dates as the builders write them."""
    return [
        ("chart", "SFCHART2", _section(b"SFCHART2", {"built": day}, body)),
        ("map", "SFMAP001", _section(b"SFMAP001", {"built": day})),
        ("places", "SFPLACE1",
         _section(b"SFPLACE1", {"format": 1, "built": day}, tight=True)),
        ("harbours", "SFHARB01",
         _section(b"SFHARB01", {"built": day, "surveys": [
             {"date": surveyed}]}, tight=True)),
        ("tides", "SFTIDE01",
         _section(b"SFTIDE01", {"built": tides, "from": "2025-01-01T00:00",
                                "stations": {"fetched": stations}})),
    ]


MANIFEST = {"credits": ["A"], "licences": ["L"], "tides": {"source": "nws"},
            "tidesNote": None, "name": "Here", "built": "2026-12-01"}


class ContentVersionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bap = _builder()

    def version(self, manifest=None, **kw):
        return self.bap.content_version(_sections(**kw),
                                        {**MANIFEST, **(manifest or {})})

    def test_builds_on_different_days_have_the_same_version(self):
        first = self.version()
        self.assertEqual(self.version(day="2027-01-01"), first)
        self.assertEqual(self.version(tides="2027-01-01"), first)
        self.assertEqual(self.version(stations="2027-01-01"), first)
        self.assertEqual(self.version({"built": "2027-01-01"}), first)

    def test_a_change_in_the_data_has_a_new_version(self):
        first = self.version()
        self.assertNotEqual(self.version(body=b"\x01\x03"), first)
        self.assertNotEqual(self.version(surveyed="2026-12-01"), first)

    def test_a_survey_dated_the_day_of_the_build_counts(self):
        # The day's own date used to be taken out wherever it stood.
        import datetime
        today = datetime.date.today().isoformat()
        self.assertNotEqual(self.version(surveyed=today),
                            self.version(surveyed="2024-05-06"))

    def test_credits_and_licences_count_but_not_the_name(self):
        first = self.version()
        self.assertNotEqual(self.version({"credits": ["A", "B"]}), first)
        self.assertNotEqual(self.version({"licences": ["M"]}), first)
        self.assertNotEqual(self.version({"tidesNote": "None yet."}), first)
        self.assertEqual(self.version({"name": "There"}), first)

    def test_a_whole_build_on_another_day_keeps_its_version(self):
        """build() itself, its parts made by stand-ins, on two days."""
        bap = self.bap
        got = []
        for day in ("2026-12-01", "2027-01-01"):
            chart, basemap, places, harbours, _ = (
                b for _, _, b in _sections(day=day))
            when = mock.Mock(wraps=bap.datetime)
            when.date.today.return_value = bap.datetime.date.fromisoformat(day)
            basemap = _section(b"SFMAP001", {"built": day, "credits": ["B"]})
            with mock.patch.object(bap, "datetime", when), \
                    mock.patch.object(bap, "tide_source", return_value=None), \
                    mock.patch.object(bap.build_chart_pack, "build",
                                      return_value=chart), \
                    mock.patch.object(bap, "_read_chart", return_value=(
                        {"built": day, "coastlineCredit": "C"}, None, None,
                        [])), \
                    mock.patch.object(bap.osm_extract, "load",
                                      return_value=[]), \
                    mock.patch.object(bap.build_basemap, "build",
                                      return_value=basemap), \
                    mock.patch.object(bap.places, "build",
                                      return_value=(places, [])), \
                    mock.patch.object(bap.harbour_depths, "build",
                                      return_value=harbours), \
                    mock.patch.object(bap.harbour_depths, "read",
                                      return_value=({"sources": [],
                                                     "credits": []}, {})):
                got.append(bap.build(KEY))
        (first, _), (second, pack) = got
        self.assertEqual((first["built"], second["built"]),
                         ("2026-12-01", "2027-01-01"))
        self.assertEqual(first["version"], second["version"])
        self.assertRegex(first["version"], "^[0-9a-f]{16}$")
        # The version is in the pack too, not only in the list.
        n, = struct.unpack_from("<I", pack, 8)
        self.assertEqual(json.loads(pack[12:12 + n]), second)


def _pack(built, version="v1", key=KEY):
    pack = _section(b"SFAREA01", {"key": key, "version": version,
                                  "built": built}, b"the data")
    return gzip.compress(pack, mtime=0), len(pack)


class SameVersionTest(unittest.TestCase):
    """build_group.upload_pack with a folder standing in for the bucket."""

    def setUp(self):
        self.out, self.bucket = tempfile.mkdtemp(), tempfile.mkdtemp()
        for d in (self.out, self.bucket):
            self.addCleanup(shutil.rmtree, d)
            os.makedirs(os.path.join(d, "gb"))
        os.makedirs(os.path.join(self.out, "areas"))
        self.url = f"gb/{KEY}-v1.sfarea.gz"
        self.new, size = _pack("2027-01-01")
        self.put(self.out, self.new)
        self.write_entry({
            "key": KEY, "version": "v1", "url": self.url,
            "built": "2027-01-01", "bytes": size,
            "downloadBytes": len(self.new),
            "sha256": hashlib.sha256(self.new).hexdigest()})

        def aws(cmd, src, to, *_, quiet=False):
            src, to = (p.replace("s3://b", self.bucket) for p in (src, to))
            if not os.path.exists(src):
                return False
            shutil.copy(src, to)
            return True
        for name, stand_in in (("aws", aws), ("bucket", lambda: "b")):
            p = mock.patch.object(build_group, name, stand_in)
            p.start()
            self.addCleanup(p.stop)

    def put(self, where, data):
        with open(os.path.join(where, self.url), "wb") as f:
            f.write(data)

    def write_entry(self, entry):
        with open(os.path.join(self.out, "areas", f"{KEY}.json"), "w") as f:
            json.dump(entry, f)

    def upload(self):
        self.assertTrue(build_group.upload_pack(self.out, KEY))
        with open(os.path.join(self.bucket, self.url), "rb") as f:
            published = f.read()
        with open(os.path.join(self.out, "areas", f"{KEY}.json")) as f:
            entry = json.load(f)
        # Whatever happens, the list describes the file that is there.
        self.assertEqual(entry["sha256"],
                         hashlib.sha256(published).hexdigest())
        self.assertEqual(entry["downloadBytes"], len(published))
        self.assertEqual(entry["bytes"], len(gzip.decompress(published)))
        self.assertEqual(os.listdir(os.path.join(self.out, "gb")),
                         [os.path.basename(self.url)])
        return published, entry

    def test_a_new_version_is_uploaded(self):
        published, entry = self.upload()
        self.assertEqual(published, self.new)
        self.assertEqual(entry["built"], "2027-01-01")

    def test_a_version_already_there_is_left_alone(self):
        old, _ = _pack("2026-12-01")
        self.put(self.bucket, old)
        published, entry = self.upload()
        self.assertEqual(published, old)
        self.assertEqual(entry["built"], "2026-12-01")

    def test_a_damaged_file_there_is_replaced(self):
        old, _ = _pack("2026-12-01")
        for bad in (old[:-9], b"not a pack", b"",
                    _pack("2026-12-01", version="v2")[0]):
            self.put(self.bucket, bad)
            self.assertEqual(self.upload()[0], self.new)


if __name__ == "__main__":
    unittest.main()
