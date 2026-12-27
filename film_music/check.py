"""Checks a folder of music for short films before it is published.

    python3 film_music/check.py FOLDER [LIVE_FOLDER_LISTING]

FOLDER holds list.json, which names every piece by mood, and one ID.m4a for
each. The listing is what `aws s3 ls` says of the pieces already online: phones
and caches keep a piece for good, so a changed one needs a new ID.
"""

import json
import re
import sys
from pathlib import Path

LANGUAGES = {"en", "fr", "de", "es"}
ID = re.compile(r"[a-z0-9-]{1,40}")
BIGGEST = 4_000_000


def _words(problems, where, words):
    if not isinstance(words, dict) or set(words) != LANGUAGES or not all(
        isinstance(w, str) and w.strip() for w in words.values()
    ):
        problems.append(f"{where}: needs words in {', '.join(sorted(LANGUAGES))}")


def live_sizes(listing: str) -> dict[str, int]:
    """The size of each file in the lines of `aws s3 ls`."""
    sizes = {}
    for line in listing.splitlines():
        parts = line.split()
        if len(parts) == 4 and parts[3].endswith(".m4a"):
            sizes[parts[3]] = int(parts[2])
    return sizes


def check(folder: Path, live: dict[str, int] | None = None) -> list[str]:
    """What is wrong with the music in [folder], in words; nothing if all is well."""
    problems, seen = [], set()
    moods = json.loads((folder / "list.json").read_text(encoding="utf-8"))["moods"]
    if not moods:
        problems.append("list.json: no moods")
    for mood in moods:
        if not ID.fullmatch(mood["id"]):
            problems.append(f"{mood['id']}: not a good ID")
        _words(problems, mood["id"], mood["name"])
        if not mood["tunes"]:
            problems.append(f"{mood['id']}: no pieces")
        for tune in mood["tunes"]:
            name = tune["id"]
            if not ID.fullmatch(name):
                problems.append(f"{name}: not a good ID")
                continue
            if name in seen:
                problems.append(f"{name}: twice in the list")
            seen.add(name)
            _words(problems, name, tune["name"])
            _words(problems, name, tune["about"])
            if not 30 <= tune["seconds"] <= 300:
                problems.append(f"{name}: {tune['seconds']} seconds long")
            file = folder / f"{name}.m4a"
            if not file.is_file():
                problems.append(f"{name}: no file")
                continue
            size = file.stat().st_size
            if size != tune["bytes"] or size > BIGGEST:
                problems.append(f"{name}: {size} bytes, the list says {tune['bytes']}")
            with file.open("rb") as f:
                if f.read(8)[4:] != b"ftyp":
                    problems.append(f"{name}: not an .m4a file")
            if (live or {}).get(file.name, size) != size:
                problems.append(f"{name}: changed since it went online, so it needs a new ID")
    for file in sorted(folder.iterdir()):
        if file.name != "list.json" and not (file.suffix == ".m4a" and file.stem in seen):
            problems.append(f"{file.name}: not in the list")
    return problems


def main(args: list[str]) -> int:
    live = live_sizes(Path(args[1]).read_text()) if len(args) > 1 else None
    problems = check(Path(args[0]), live)
    print("\n".join(problems) or "The music is ready to publish.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
