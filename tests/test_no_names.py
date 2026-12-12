"""This repository is public and holds only the builder: no file may
name the app it serves, the people behind it or the tools used to write
it. The words are kept here in rot13 so this file passes its own test.

Run from the repo root:  python3 -m unittest discover tests
"""

import codecs
import gzip
import os
import re
import subprocess
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
WORDS = [re.compile(r"\b%s" % codecs.decode(w, "rot13")) for w in
         ("fnygsvaqre", "cuvy\\o", "pynhqr", "nageubcvp")]


def _files():
    try:
        out = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"],
                             cwd=ROOT, capture_output=True, text=True,
                             check=True).stdout.split("\n")
        return [f for f in out if f]
    except (OSError, subprocess.CalledProcessError):
        found = []
        for d, dirs, fs in os.walk(ROOT):
            dirs[:] = [x for x in dirs if not x.startswith(".git")
                       and x != "__pycache__"]
            found += [os.path.relpath(os.path.join(d, f), ROOT) for f in fs]
        return found


class NoNamesTest(unittest.TestCase):
    def test_no_file_names_them(self):
        hits = []
        for name in _files():
            path = os.path.join(ROOT, name)
            if not os.path.isfile(path):
                continue
            data = open(path, "rb").read()
            if name.endswith(".gz"):
                data = gzip.decompress(data)
            text = data.decode("latin-1").lower()
            hits += [f"{name}: {w.pattern}" for w in WORDS
                     if w.search(text)]
            hits += [f"{name} (file name): {w.pattern}" for w in WORDS
                     if w.search(name.lower())]
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main()
