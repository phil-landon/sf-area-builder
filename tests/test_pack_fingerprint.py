"""The area pack list gives each pack's SHA-256, which the app checks.

Run from the repo root:  python3 -m unittest discover tests
"""

import hashlib
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
for sub in ("tide_pack", "chart_pack", "area_pack"):
    sys.path.insert(0, os.path.join(ROOT, sub))


class PackFingerprintTest(unittest.TestCase):
    def test_list_entry_has_the_sha256_of_the_published_file(self):
        # The builder imports the map tools at the top; write_pack needs none
        # of them, so stand in for any that aren't installed.
        stubs = {}
        for name in ("pyarrow", "pyarrow.compute", "pyarrow.dataset",
                     "pyarrow.fs", "shapely", "shapely.geometry",
                     "shapely.ops", "rasterio", "rasterio.enums",
                     "rasterio.features", "rasterio.transform",
                     "rasterio.warp", "rasterio.windows", "scipy",
                     "scipy.ndimage", "utide", "utide._ut_constants",
                     "utide.harmonics", "copernicusmarine", "xarray"):
            top = name.split(".")[0]
            if top in stubs:
                stubs[name] = mock.MagicMock()
                continue
            try:
                __import__(name)
            except ImportError:
                stubs[name] = mock.MagicMock()
        with mock.patch.dict(sys.modules, stubs):
            import build_area_pack as bap
        manifest = {k: "" for k in bap.LISTED}
        manifest.update({"key": "n50w002", "version": "v1"})
        with tempfile.TemporaryDirectory() as out, \
                mock.patch.object(bap, "build",
                                  return_value=(manifest, b"SFAREA01 pack")):
            os.makedirs(os.path.join(out, "areas"))
            bap.write_pack(out, "n50w002", None, None, None)
            entry = json.load(open(os.path.join(out, "areas",
                                                "n50w002.json")))
            # A folder per country, the version in the name.
            self.assertEqual(entry["url"], "gb/n50w002-v1.sfarea.gz")
            with open(os.path.join(out, entry["url"]), "rb") as f:
                published = f.read()
        self.assertEqual(entry["sha256"], hashlib.sha256(published).hexdigest())
        self.assertEqual(entry["downloadBytes"], len(published))


if __name__ == "__main__":
    unittest.main()
