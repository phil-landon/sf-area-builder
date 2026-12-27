"""The checks before the films' music is published (film_music/check.py).

Run from the repo root:  python3 -m unittest discover tests
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
from film_music import check as music  # noqa: E402

WORDS = {"en": "Calm", "fr": "Calme", "de": "Ruhig", "es": "Tranquila"}
SOUND = b"\0\0\0\x1cftypM4A " + b"\0" * 100


class FilmMusicTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.piece = self.folder / "calm-water.m4a"
        self.make()

    def make(self, change=lambda moods: None):
        self.piece.write_bytes(SOUND)
        tune = {"id": "calm-water", "name": WORDS, "about": WORDS,
                "bytes": len(SOUND), "seconds": 120}
        moods = [{"id": "calm", "name": WORDS, "tunes": [tune]}]
        change(moods)
        (self.folder / "list.json").write_text(json.dumps({"moods": moods}))

    def test_good_music_passes(self):
        self.assertEqual(music.check(self.folder), [])
        live = {"calm-water.m4a": len(SOUND)}
        self.assertEqual(music.check(self.folder, live), [])

    def test_what_is_wrong_is_said(self):
        for change, says in [
            (lambda m: m[0]["tunes"][0].update(bytes=5), "the list says 5"),
            (lambda m: m[0]["tunes"][0].update(id="Calm Water"), "not a good ID"),
            (lambda m: m[0]["tunes"][0].update(id="gone"), "no file"),
            (lambda m: m[0]["tunes"][0].update(name={"en": "Calm"}), "needs words"),
            (lambda m: m[0]["tunes"][0].update(seconds=5), "5 seconds"),
            (lambda m: m[0]["tunes"].append(m[0]["tunes"][0]), "twice"),
            (lambda m: m[0].update(tunes=[]), "no pieces"),
            (lambda m: m.clear(), "no moods"),
        ]:
            with self.subTest(says):
                self.make(change)
                self.assertIn(says, " ".join(music.check(self.folder)))

    def test_other_files_are_refused(self):
        notes = self.folder / "notes.txt"
        notes.write_text("x")
        self.assertEqual(music.check(self.folder), ["notes.txt: not in the list"])
        notes.unlink()
        self.piece.write_bytes(b"\0" * len(SOUND))
        self.assertEqual(music.check(self.folder), ["calm-water: not an .m4a file"])

    def test_a_changed_piece_needs_a_new_name(self):
        live = music.live_sizes(
            "2027-01-01 10:00:00       99 calm-water.m4a\n"
            "2027-01-01 10:00:00      300 list.json\n")
        self.assertEqual(live, {"calm-water.m4a": 99})
        self.assertIn("needs a new ID", music.check(self.folder, live)[0])


if __name__ == "__main__":
    unittest.main()
