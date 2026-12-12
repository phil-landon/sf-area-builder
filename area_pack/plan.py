"""Which areas the "Area packs" job builds this time (for its matrix).

  main, the monthly run, or "all" by hand: every area.
  a working branch: the packs built into the app (so the pull request has
      the fresh built-in pack), plus areas whose tide constants are missing
      or out of date (so they are worked out once and committed), plus
      US areas whose NOAA current stations haven't been fetched yet, plus any
      areas named in AREA_PACKS_ALSO (comma-separated).

Prints a JSON list of keys.
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tide_pack"))

from areas import AREAS, tide_source  # noqa: E402


def tides_stale(key):
    import build_tides
    src = tide_source(key)
    if src is None:
        return False
    path = os.path.join(HERE, "..", "tide_pack", "constants", f"{key}.sftide")
    return build_tides.stale(path, key, src)


def currents_missing(key):
    from areas import currents_source
    if not currents_source(key):
        return False
    return not os.path.exists(os.path.join(
        HERE, "..", "tide_pack", "currents", f"{key}.json"))


def main():
    wanted = os.environ.get("AREAS", "").strip()
    branch = os.environ.get("BRANCH_BUILD") == "1"
    if wanted and wanted != "all":
        keys = [k.strip() for k in wanted.split(",") if k.strip()]
        unknown = [k for k in keys if k not in AREAS]
        if unknown:
            raise SystemExit(f"unknown areas: {', '.join(unknown)}")
    elif branch:
        also = {k.strip() for k in os.environ.get("AREA_PACKS_ALSO", "")
                .split(",") if k.strip()}
        keys = [k for k in AREAS if AREAS[k].get("built_in")
                or tides_stale(k) or currents_missing(k) or k in also]
    else:
        keys = list(AREAS)
    print(json.dumps(keys))


if __name__ == "__main__":
    main()
