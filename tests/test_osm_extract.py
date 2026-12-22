"""The OpenStreetMap extract (area_pack/osm_extract.py): features split
into square files, read back for a build, how old an extract may be, and
the workflow's region list.

The whole path, osmium included, runs on tests/fixtures/places.osm when
osmium-tool is installed (the Tests workflow installs it).

Run from the repo root:  python3 -m unittest discover tests
"""

import datetime
import gzip
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import yaml

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
for sub in ("tide_pack", "chart_pack", "area_pack"):
    sys.path.insert(0, os.path.join(ROOT, sub))

import osm_extract  # noqa: E402
import places  # noqa: E402

FIXTURE = os.path.join(ROOT, "tests", "fixtures", "places.osm")
COWES = "n50w002"
AREAS = {
    COWES: {"bounds": (-1.5, 50.0, 0.0, 51.0)},
    "n49w002": {"bounds": (-1.5, 49.0, 0.0, 50.0)},
    "n50w003": {"bounds": (-3.0, 50.0, -1.5, 51.0)},
}


def line(oid, geometry, **tags):
    return json.dumps({"type": "Feature", "id": oid, "geometry": geometry,
                       "properties": tags})


def point(lon, lat):
    return {"type": "Point", "coordinates": [lon, lat]}


class SplitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def write(self, *lines):
        path = os.path.join(self.tmp, "in.geojsonseq")
        with open(path, "w") as f:
            # osmium may start each line with a record separator.
            f.write("\n".join("\x1e" + l for l in lines) + "\n")
        return path

    def read(self, out, key):
        with open(os.path.join(out, f"{key}.json.gz"), "rb") as f:
            return [json.loads(l) for l in
                    gzip.decompress(f.read()).splitlines()]

    def test_features_go_to_their_square_with_only_the_kept_tags(self):
        src = self.write(
            line("n1", point(-1.3, 50.7), leisure="slipway", note="x",
                 source="survey"),
            line("n2", point(-2.0, 50.5), **{"seamark:type": "buoy_lateral",
                 "seamark:buoy_lateral:category": "port",
                 "seamark:buoy_lateral:colour": "red"}),
            line("n3", point(-1.3, 50.6), amenity="fuel"),  # a road garage
            line("n4", point(-1.3, 50.6), amenity="bench"))
        out = os.path.join(self.tmp, "out")
        counts = osm_extract.split(src, out, "europe", AREAS)
        self.assertEqual(counts, {COWES: 1, "n50w003": 1})
        self.assertEqual(self.read(out, COWES), [
            {"id": "n1", "lon": -1.3, "lat": 50.7,
             "tags": {"leisure": "slipway"}}])
        self.assertEqual(self.read(out, "n50w003")[0]["tags"], {
            "seamark:type": "buoy_lateral",
            "seamark:buoy_lateral:category": "port"})
        with open(os.path.join(out, "_built.json")) as f:
            stamp = json.load(f)
        self.assertEqual(stamp["region"], "europe")
        self.assertEqual(stamp["format"], osm_extract.FORMAT)
        self.assertEqual(stamp["features"], 2)

    def test_a_point_on_an_edge_goes_to_both_squares(self):
        src = self.write(line("n1", point(-1.3, 50.0), leisure="slipway"))
        counts = osm_extract.split(src, os.path.join(self.tmp, "o"),
                                   "europe", AREAS)
        self.assertEqual(counts, {COWES: 1, "n49w002": 1})

    def test_an_outline_becomes_one_point_inside_it(self):
        ring = [[-1.30, 50.70], [-1.28, 50.70], [-1.28, 50.72],
                [-1.30, 50.72], [-1.30, 50.70]]
        src = self.write(
            line("w10", {"type": "LineString", "coordinates": ring},
                 leisure="marina", name="M"),
            line("a20", {"type": "MultiPolygon", "coordinates": [[ring]]},
                 leisure="marina", name="M"),
            line("a41", {"type": "MultiPolygon", "coordinates": [[ring]]},
                 leisure="marina", name="R"))
        out = os.path.join(self.tmp, "o")
        osm_extract.split(src, out, "europe", AREAS)
        got = {f["id"]: f for f in self.read(out, COWES)}
        self.assertEqual(sorted(got), ["r20", "w10"])
        f = got["w10"]
        self.assertTrue(-1.30 < f["lon"] < -1.28 and 50.70 < f["lat"] < 50.72)

    def test_export_ids(self):
        self.assertEqual(osm_extract.object_id("n5"), "n5")
        self.assertEqual(osm_extract.object_id("w5"), "w5")
        self.assertEqual(osm_extract.object_id("a20"), "w10")
        self.assertEqual(osm_extract.object_id("a41"), "r20")


class LoadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def region(self, name, rows, fmt=osm_extract.FORMAT):
        d = os.path.join(self.tmp, name)
        os.makedirs(d)
        with open(os.path.join(d, "_built.json"), "w") as f:
            json.dump({"format": fmt, "region": name, "built": "2026-12-01"},
                      f)
        if rows is not None:
            with open(os.path.join(d, f"{COWES}.json.gz"), "wb") as f:
                f.write(gzip.compress("\n".join(json.dumps(r) for r in rows)
                                      .encode()))

    def test_no_extract_at_all_is_none(self):
        self.assertIsNone(osm_extract.load(COWES, self.tmp))

    def test_an_extract_of_an_old_format_does_not_count(self):
        self.region("europe", [{"id": "n1", "lon": 0, "lat": 0, "tags": {}}],
                    fmt=osm_extract.FORMAT - 1)
        self.assertIsNone(osm_extract.load(COWES, self.tmp))

    def test_an_extract_with_nothing_here_is_empty(self):
        self.region("europe", None)
        self.assertEqual(osm_extract.load(COWES, self.tmp), [])

    def test_two_regions_are_joined_one_copy_each(self):
        a = {"id": "n1", "lon": -1.3, "lat": 50.7, "tags": {}}
        b = {"id": "n2", "lon": -1.2, "lat": 50.7, "tags": {}}
        self.region("europe", [a, b])
        self.region("asia", [b])
        got = osm_extract.load(COWES, self.tmp)
        self.assertEqual(sorted(f["id"] for f in got), ["n1", "n2"])


class FreshTest(unittest.TestCase):
    def stamp(self, **info):
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        json.dump(info, f)
        f.close()
        self.addCleanup(os.remove, f.name)
        return f.name

    def test_age_and_format(self):
        today = datetime.date(2026, 12, 30)
        ok = self.stamp(format=osm_extract.FORMAT, built="2026-12-10")
        self.assertTrue(osm_extract.fresh(ok, 25, today))
        self.assertFalse(osm_extract.fresh(ok, 20, today))
        old = self.stamp(format=osm_extract.FORMAT - 1, built="2026-12-29")
        self.assertFalse(osm_extract.fresh(old, 25, today))
        self.assertFalse(osm_extract.fresh("/no/such/file", 25, today))
        self.assertFalse(osm_extract.fresh(self.stamp(built="soon"), 25,
                                           today))

    def test_an_extract_older_than_an_inland_square_is_stale(self):
        today = datetime.date(2026, 12, 30)
        old = self.stamp(format=osm_extract.FORMAT, built="2026-12-29")
        self.assertTrue(osm_extract.fresh(old, 25, today))
        self.assertFalse(osm_extract.fresh(old, 25, today, ["n52w003"]))
        new = self.stamp(format=osm_extract.FORMAT, built="2026-12-29",
                         inland=["n52w002", "n52w003"])
        self.assertTrue(osm_extract.fresh(new, 25, today, ["n52w003"]))

    def test_inland_squares_belong_to_their_own_region(self):
        self.assertIn("n52w003", osm_extract.inland_squares("europe"))
        self.assertNotIn("n52w003", osm_extract.inland_squares("asia"))
        self.assertEqual(set(osm_extract.CONTINENTS_OF),
                         set(osm_extract.REGIONS))


class RulesTest(unittest.TestCase):
    def test_every_seamark_the_map_draws_is_kept(self):
        """is_seamark() must keep everything build_basemap draws."""
        stubs = {}
        for name in ("pyarrow", "pyarrow.compute", "pyarrow.dataset",
                     "pyarrow.fs", "rasterio", "rasterio.features",
                     "rasterio.transform", "scipy", "scipy.ndimage"):
            try:
                __import__(name)
            except ImportError:
                stubs[name] = mock.MagicMock()
        with mock.patch.dict(sys.modules, stubs):
            import build_basemap
        types = ["buoy_lateral", "beacon_lateral", "buoy_cardinal",
                 "beacon_cardinal", "buoy_isolated_danger",
                 "beacon_isolated_danger", "buoy_safe_water",
                 "buoy_special_purpose", "beacon_special_purpose",
                 "light_major", "light_minor", "landmark", "light_float",
                 "light_vessel", "buoy_installation", "beacon_other",
                 "harbour", "mooring", "anchorage", "small_craft_facility",
                 "wreck", "rock", "bridge"]
        for t in types:
            for tags in ({"seamark:type": t},
                         {"seamark:type": t,
                          "seamark:light:character": "Fl"}):
                if build_basemap._seamark_kind(tags) is not None:
                    self.assertTrue(osm_extract.is_seamark(tags), t)
                    self.assertTrue(osm_extract.wanted(tags), t)
        feats = [{"id": "n1", "lon": -1.3, "lat": 50.7,
                  "tags": {"seamark:type": "buoy_lateral",
                           "seamark:buoy_lateral:category": "starboard",
                           "seamark:name": "No 2"}},
                 {"id": "n2", "lon": -1.3, "lat": 50.7,
                  "tags": {"leisure": "slipway"}}]
        got = build_basemap.seamarks_from(feats)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0][1:], (build_basemap.SEAMARK["starboard"],
                                      "No 2"))

    def test_every_place_kind_is_kept_by_the_filters(self):
        """Each place kind's tags pass osmium's filter (by its key)."""
        keys = {f.split("/")[1].split("=")[0] for f in osm_extract.FILTERS}
        for tags in ({"leisure": "marina"}, {"harbour": "yes"},
                     {"seamark:type": "anchorage"}, {"waterway": "fuel"},
                     {"amenity": "fuel", "boat": "yes"},
                     {"leisure": "slipway"}, {"mooring": "guest"},
                     {"waterway": "water_point"},
                     {"shop": "ship_chandler"}):
            self.assertTrue(set(tags) & keys, tags)
            self.assertIsNotNone(places.classify(tags), tags)
            self.assertTrue(all(osm_extract.keep_tag(k) for k in tags), tags)

    def test_the_workflow_extracts_every_region(self):
        with open(os.path.join(ROOT, ".github", "workflows",
                               "area-packs.yml")) as f:
            flow = yaml.safe_load(f)
        regions = flow["jobs"]["osm"]["strategy"]["matrix"]["region"]
        self.assertEqual(tuple(regions), osm_extract.REGIONS)
        self.assertIn("osm_last", flow["jobs"]["area"]["needs"])

    def test_a_refused_region_is_tried_on_other_machines(self):
        # The server refuses some machines however often they ask:
        # australia-oceania failed so twice on 2026-12-22, seven tries each.
        with open(os.path.join(ROOT, ".github", "workflows",
                               "area-packs.yml")) as f:
            jobs = yaml.safe_load(f)["jobs"]
        tries = ["osm", "osm_again", "osm_last"]
        for before, name in zip(tries, tries[1:]):
            self.assertIn(before, jobs[name]["needs"])
            self.assertIn("always()", jobs[name]["if"])
            for part in ("strategy", "env", "steps"):
                self.assertEqual(jobs[name][part], jobs["osm"][part])
        # Only the last try decides whether the run failed.
        self.assertEqual([bool(jobs[n].get("continue-on-error"))
                          for n in tries], [True, True, False])


@unittest.skipUnless(shutil.which("osmium"), "osmium-tool not installed")
class OsmiumTest(unittest.TestCase):
    """The real thing on a small made-up file: osmium filter and export,
    split, load, and the places a pack gets."""

    def test_fixture_end_to_end(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        pbf = os.path.join(tmp, "in.osm.pbf")
        # Geofabrik's files are sorted; the hand-written fixture isn't.
        subprocess.run(["osmium", "sort", "-o", pbf, FIXTURE], check=True)
        geo = os.path.join(tmp, "f.geojsonseq")
        osm_extract.filter_pbf(pbf, geo)
        cache = os.path.join(tmp, "cache")
        osm_extract.split(geo, os.path.join(cache, "europe"), "europe",
                          AREAS)
        feats = osm_extract.load(COWES, cache)
        ids = {f["id"] for f in feats}
        # The road garage (n4) and the ship-only tanker anchorage (n7)
        # and mooring dolphin (n9) are dropped; the marina outline (w10)
        # and multipolygon (r20) are kept as single points.
        self.assertEqual(ids, {"n1", "n2", "n3", "n5", "n6", "n8", "n11",
                               "n12", "n13", "n14", "n15", "w10", "r20"})
        found = places.places(AREAS[COWES], feats)
        by_id = {p["id"]: p for p in found}
        self.assertNotIn("n1", by_id)   # merged into the marina outline
        self.assertEqual(by_id["w10"]["kind"], "marina")
        self.assertEqual(by_id["w10"]["name"], "Town Quay Marina")
        self.assertEqual(by_id["w10"]["tags"]["vhf"], "80")
        self.assertEqual(by_id["r20"]["name"], "River Marina")
        self.assertEqual(by_id["n6"]["name"], "Osborne Bay")
        self.assertNotIn("note", by_id["n14"]["tags"])
        kinds = sorted({p["kind"] for p in found})
        self.assertEqual(kinds, sorted(places.KINDS))


if __name__ == "__main__":
    unittest.main()
