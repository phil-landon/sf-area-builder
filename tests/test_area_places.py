"""Every area pack says its continent and country, for the app's groups.

Run from the repo root:  python3 -m unittest discover tests
"""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
for sub in ("tide_pack", "chart_pack", "area_pack"):
    sys.path.insert(0, os.path.join(ROOT, sub))

import areas  # noqa: E402


def _builder():
    """build_area_pack, with the map tools it imports stood in for."""
    stubs = {}
    for name in ("pyarrow", "pyarrow.compute", "pyarrow.dataset",
                 "pyarrow.fs", "shapely", "shapely.geometry", "shapely.ops",
                 "rasterio", "rasterio.enums", "rasterio.features",
                 "rasterio.transform", "rasterio.warp", "rasterio.windows",
                 "scipy", "scipy.ndimage", "utide", "utide._ut_constants",
                 "utide.harmonics", "copernicusmarine", "xarray"):
        try:
            __import__(name)
        except ImportError:
            stubs[name] = mock.MagicMock()
    with mock.patch.dict(sys.modules, stubs):
        import build_area_pack
    return build_area_pack


class AreaPlacesTest(unittest.TestCase):
    def test_every_area_has_a_known_country_and_continent(self):
        self.assertEqual(areas.check(), [])
        for key in areas.AREAS:
            p = areas.place(key)
            self.assertIn(p["continent"], areas.CONTINENTS, key)
            self.assertTrue(p["countryName"], key)
            self.assertTrue(p["continentName"], key)

    def test_check_finds_an_unknown_country(self):
        bad = dict(areas.AREAS)
        bad["nowhere"] = areas.area("Nowhere", "Test.", "Test", "zz",
                                    (0, 0, 1, 1))
        with mock.patch.object(areas, "AREAS", bad):
            problems = areas.check()
        self.assertTrue(any("'zz' is not in COUNTRIES" in p
                            for p in problems), problems)

    @unittest.skipUnless(os.environ.get("APP_DIR"),
                         "set APP_DIR to the app's folder to check its keys")
    def test_country_keys_match_the_app(self):
        # The app translates these keys (lib/areas/places.dart); a key it
        # doesn't know still shows the English name, but every key here
        # should have its translation before release.
        places = open(os.path.join(os.environ["APP_DIR"], "lib", "areas",
                                   "places.dart")).read()
        for key in list(areas.COUNTRIES) + list(areas.CONTINENTS):
            self.assertIn(f"'{key}'", places, key)

    def test_island_groups_follow_the_united_nations(self):
        self.assertEqual(areas.COUNTRIES["um"][0], "oceania")
        self.assertEqual(areas.COUNTRIES["io"][0], "africa")
        self.assertEqual(areas.COUNTRIES["ru"][0], "europe")

    def test_the_list_carries_each_area_place(self):
        bap = _builder()
        with tempfile.TemporaryDirectory() as out:
            os.makedirs(os.path.join(out, "areas"))
            for key in ("n50w002", "n59e018", "n47w123"):
                with open(os.path.join(out, "areas", f"{key}.json"), "w") as f:
                    json.dump({"key": key, "url": f"xx/{key}-v.sfarea.gz"},
                              f)
            bap.write_index(out)
            listing = json.load(open(os.path.join(out, "areas.json")))
        got = {e["key"]: (e["continent"], e["country"], e["countryName"])
               for e in listing["areas"]}
        self.assertEqual(got, {
            "n50w002": ("europe", "gb", "United Kingdom"),
            "n59e018": ("europe", "se", "Sweden"),
            "n47w123": ("north_america", "us", "United States"),
        })
        # Each square names its pack, and the packs list their squares.
        packs = {p["key"]: p for p in listing["packs"]}
        for e in listing["areas"]:
            self.assertIn(e["key"], packs[e["pack"]]["areas"])
        self.assertEqual(packs[areas.AREAS["n50w002"]["pack"]]["country"],
                         "gb")


if __name__ == "__main__":
    unittest.main()
