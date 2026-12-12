"""Tests for the NOAA current stations.

(The ICON-EU builder tests moved with the forecast builders to the
sf-forecast-builder repository, ADR-060.)

Run from the repo root:  python3 -m unittest discover tests
Needs numpy, scipy and eccodes (pip install numpy scipy eccodes eccodeslib); the
subordinate-station test also needs utide and is skipped without it.
"""

import datetime as dt
import gzip
import json
import math
import os
import struct
import sys
import tempfile
import unittest

import numpy as np

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
for sub in ("tide_pack", "chart_pack", "area_pack"):
    sys.path.insert(0, os.path.join(ROOT, sub))

import noaa_currents as nc  # noqa: E402


class HarconTest(unittest.TestCase):
    def reply(self, units="feet, knots"):
        rows = []
        for b in (1, 2):
            rows += [
                {"binNbr": b, "constituentName": "M2", "majorAmplitude": 2.0 * b,
                 "majorPhaseGMT": 370.0, "azi": 45.0},
                {"binNbr": b, "constituentName": "LAM2", "majorAmplitude": 0.1,
                 "majorPhaseGMT": 10.0, "azi": 45.0},
                {"binNbr": b, "constituentName": "S2", "majorAmplitude": 0,
                 "majorPhaseGMT": 0, "azi": 45.0},
            ]
        return {"units": units, "HarmonicConstituents": rows}

    def test_knots_names_and_one_bin(self):
        cons, azi = nc.parse_harcon(self.reply(), 2)
        self.assertEqual(azi, 45.0)
        self.assertAlmostEqual(cons["M2"][0], 4.0 * nc.KNOT)  # bin 2 only
        self.assertAlmostEqual(cons["M2"][1], 10.0)            # 370 -> 10
        self.assertIn("LDA2", cons)                            # LAM2 renamed
        self.assertNotIn("S2", cons)                           # zero dropped

    def test_unknown_bin_uses_the_first(self):
        cons, _ = nc.parse_harcon(self.reply(), 7)
        self.assertAlmostEqual(cons["M2"][0], 2.0 * nc.KNOT)

    def test_units(self):
        cons, _ = nc.parse_harcon(self.reply("cm/s"), 1)
        self.assertAlmostEqual(cons["M2"][0], 0.02)
        with self.assertRaises(ValueError):
            nc.parse_harcon(self.reply("furlongs"), 1)

    def test_units_as_noaa_writes_them(self):
        # Seen in the Actions run: depth unit first, then the speed unit.
        self.assertEqual(nc.speed_factor("meters, centimeters/second"), 0.01)
        self.assertEqual(nc.speed_factor("feet, knots"), nc.KNOT)
        self.assertEqual(nc.speed_factor("meters, meters/second"), 1.0)
        self.assertEqual(nc.speed_factor("centimeters per second"), 0.01)

    def test_offsets_found_when_wrapped(self):
        off = {"refStationId": "ACT1616", "refStationBin": 3, "mfcAmpAdj": 0.8}
        self.assertEqual(nc._find_key(off, "refStationId"), off)
        self.assertEqual(nc._find_key({"currentPredictionOffsets": [off]},
                                      "refStationId"), off)
        self.assertIsNone(nc._find_key({"error": {"message": "x"}}, "refStationId"))
        self.assertIsNone(nc._find_key(None, "refStationId"))
        self.assertIn("currentPredictionOffsets", nc._shape({"currentPredictionOffsets": [off]}))

    def test_offset_addresses(self):
        st = {"currentpredictionoffsets": {"self": "https://x.test/off.json"}}
        urls = nc._offset_urls(st, "ACT4996", 2)
        self.assertEqual(urls[0], "https://x.test/off.json")
        self.assertTrue(urls[1].endswith("/stations/ACT4996/currentpredictionoffsets.json?bin=2"))
        self.assertTrue(urls[2].endswith("/stations/ACT4996/currentpredictionoffsets.json"))
        self.assertEqual(len(nc._offset_urls({}, "A", None)), 1)

    def test_no_file_written_without_stations(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(nc, "FOLDER", d), \
                mock.patch.object(nc, "path_for", lambda k: os.path.join(d, k + ".json")), \
                mock.patch.object(nc, "fetch_area", lambda k, c: {"stations": []}), \
                mock.patch.object(sys, "argv", ["noaa_currents.py", "fetch", "chesapeake"]):
            with self.assertRaises(SystemExit):
                nc.main()
            self.assertEqual(os.listdir(d), [])

    def test_empty(self):
        self.assertIsNone(nc.parse_harcon({"HarmonicConstituents": []}))
        self.assertIsNone(nc.parse_harcon(None))

    def test_subordinate(self):
        try:
            import utide  # noqa: F401
        except ImportError:
            self.skipTest("utide not installed")
        ref = ({"M2": (1.0, 100.0)}, 45.0)
        out, towards = nc.subordinate(ref, {
            "mfcAmpAdj": 0.8, "mecAmpAdj": 1.2, "meanFloodDir": 300,
            "mfcTimeAdjMin": 60, "sbeTimeAdjMin": 60, "mecTimeAdjMin": 60,
            "sbfTimeAdjMin": 60})
        self.assertEqual(towards, 300.0)
        self.assertAlmostEqual(out["M2"][0], 1.0)
        # One hour later: M2 turns 28.98 degrees an hour.
        self.assertAlmostEqual(out["M2"][1], 100 + 28.984, places=2)
        # NOAA lists M1 and RHO, which our tide maths doesn't know: the
        # Actions run skipped whole stations over it. They're left out.
        out, _ = nc.subordinate(({"M2": (1.0, 100.0), "M1": (0.01, 5.0),
                                  "RHO": (0.01, 9.0)}, 45.0), {"mfcAmpAdj": 1})
        self.assertEqual(sorted(out), ["M2"])


class PackingTest(unittest.TestCase):
    def test_east_north_parts(self):
        st = {"towards": 90.0, "constituents": {"M2": [1.0, 30.0]}}
        k = nc.station_constants(st, ["M2", "S2"])
        self.assertAlmostEqual(k[0, 0], 1.0)  # all east
        self.assertAlmostEqual(k[0, 1], 30.0)
        self.assertAlmostEqual(k[0, 2], 0.0, places=9)
        self.assertEqual(list(k[1]), [0, 0, 0, 0])
        west = nc.station_constants({"towards": 270.0, "constituents":
                                     {"M2": [1.0, 30.0]}}, ["M2"])
        self.assertAlmostEqual(west[0, 1], 210.0)  # negative part: +180

    def test_distances_go_round_land(self):
        water = np.ones((5, 11), bool)
        water[0:4, 5] = False  # a wall with a gap at the bottom row
        d1, s1, d2, s2 = nc.water_distances(water, 100.0, 100.0, [(0, 4)], 5000)
        straight = 2 * 100.0
        self.assertGreater(d1[0, 6], straight * 2)  # had to go round
        self.assertEqual(s1[0, 6], 0)
        self.assertTrue(np.isinf(d1[~water]).all())
        near, _, _, _ = nc.water_distances(water, 100.0, 100.0, [(0, 4)], 250)
        self.assertTrue(np.isinf(near[0, 6]))  # out of reach

    def test_weights_fade_and_share(self):
        d1 = np.array([0.0, 1500.0, 3750.0, 6000.0, np.inf])
        d2 = np.array([np.inf, 1500.0, np.inf, np.inf, np.inf])
        w1, w2 = nc.weights(d1, d2)
        self.assertAlmostEqual(w1[0], 1.0)
        self.assertAlmostEqual(w1[1] + w2[1], 1.0)
        self.assertAlmostEqual(w1[1], w2[1])         # equally near: halves
        self.assertAlmostEqual(w1[2], 0.5)           # half way through fade
        self.assertAlmostEqual(w1[3], 0.0)
        self.assertEqual(w1[4], 0.0)

    def test_added_to_the_solent_pack(self):
        import check_pack
        import narrow_streams
        path = os.path.join(ROOT, "tests", "fixtures", "solent.sfarea.gz")
        pack = gzip.open(path).read()
        n, = struct.unpack_from("<I", pack, 8)
        m = json.loads(pack[12:12 + n])
        p, sec = 12 + n, {}
        for s in m["sections"]:
            sec[s["kind"]] = pack[p:p + s["bytes"]]
            p += s["bytes"]
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(sec["chart"])
        chart = check_pack.read(f.name)
        os.remove(f.name)
        data = {"credit": "c", "fetched": "2026-12-08", "stations": [
            {"id": "A", "name": "Hurst", "lat": 50.7055, "lon": -1.5455,
             "towards": 70.0, "constituents": {"M2": [1.5, 100.0], "S2": [0.5, 140.0]}},
            {"id": "L", "name": "Inland", "lat": 50.69, "lon": -1.30,
             "towards": 0.0, "constituents": {"M2": [1.0, 0.0]}},
        ]}
        out = nc.add_stations(sec["tides"], chart, data, verbose=False)
        meta, end, _, _ = narrow_streams.read_tides(out)
        st = meta["stations"]
        self.assertEqual(st["count"], 1)  # the inland one is left out
        self.assertGreater(st["cells"], 100)
        names = [c["name"] for c in meta["constituents"]]
        self.assertEqual([names[k] for k in st["constituents"]], ["M2", "S2"])
        with self.assertRaises(ValueError):
            nc.add_stations(out, chart, data, verbose=False)
        # Adding the narrow-streams grid again drops the stations cleanly.
        again = narrow_streams.add_detail(out, chart, sec["map"], verbose=False)
        self.assertEqual(len(again), len(sec["tides"]))
        self.assertNotIn("stations", narrow_streams.read_tides(again)[0])


if __name__ == "__main__":
    unittest.main()
