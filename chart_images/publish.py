"""Which squares' chart images to make, and the list of those published.

  plan     prints a JSON list of squares: those in AREAS (comma separated, or
           "missing": the ones not published yet, or "before:2027-01-01":
           those and the ones made before that day; PER_RUN at a time), else
           today's share, so each square is made again once every DAYS days
  list     writes charts.json: the published list with this run's squares in
           place of their old entries
  stale    prints the published files no list names, two days old or more
  room     fails when the charts in the bucket would come to more than
           MOST_BYTES, so that a fault can't fill it

Usage:
  python3 chart_images/publish.py plan --live charts.json
  python3 chart_images/publish.py list --live charts.json --entries DIR
      --out charts.json
  python3 chart_images/publish.py stale --live charts.json --objects FILE
  python3 chart_images/publish.py room --objects FILE --add DIR
"""

import argparse
import datetime
import glob
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "area_pack"))

from areas import AREAS  # noqa: E402

# area_pack has a publish.py too.
_spec = importlib.util.spec_from_file_location(
    "pack_publish", os.path.join(HERE, "..", "area_pack", "publish.py"))
_packs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_packs)

SUFFIX = ".sfchartimg"
DAYS = 28                   # every month has them all
PER_RUN = 40                # a day or so of work for the chart service
MOST_BYTES = 4_000_000_000  # all the squares come to about 1.5 GB
# NOAA's own waters. Arctic Alaska is left out: few boats, few surveys.
BATCHES = ("popular", "coasts")


def squares():
    return sorted(k for k, a in AREAS.items()
                  if a["country"] == "us" and not a.get("inland")
                  and a["batch"] in BATCHES)


def plan(wanted, live, day):
    """The squares to make: see the top of this file."""
    known = squares()
    if wanted == "missing":
        have = {e["key"] for e in live}
        return [k for k in known if k not in have][:PER_RUN]
    if wanted.startswith("before:"):
        day = datetime.date.fromisoformat(wanted[7:].strip()).isoformat()
        have = {e["key"] for e in live if e["made"][:10] >= day}
        return [k for k in known if k not in have][:PER_RUN]
    if wanted:
        keys = [k.strip() for k in wanted.split(",") if k.strip()]
        wrong = [k for k in keys if k not in known]
        if wrong:
            raise SystemExit(f"not squares with US charts: {wrong}")
        return keys
    return [k for i, k in enumerate(known) if i % DAYS == day - 1]


def merge(live, entries):
    """The new list's entries, by key."""
    out = {e["key"]: e for e in live}
    out.update({e["key"]: e for e in entries})
    return [out[k] for k in sorted(out)]


def stale(live, objects, now, days=2):
    """The chart files in [objects] that [live] doesn't name. None when the
    list is empty: that would be every file."""
    named = {e["url"] for e in live if "url" in e}
    if not named:
        return []
    cutoff = now - datetime.timedelta(days=days)
    return sorted(n for n, (when, _) in objects.items()
                  if n.startswith("charts/") and n.endswith(SUFFIX)
                  and n not in named and when < cutoff)


def read_list(path):
    """The entries of a list; none when there is no list yet. A list that
    can't be read stops the run: a new one would drop every square."""
    if not path or not os.path.exists(path):
        return []
    with open(path) as f:
        return json.load(f)["charts"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("plan", "list", "stale", "room"))
    for o in ("live", "entries", "out", "objects", "add"):
        ap.add_argument("--" + o)
    a = ap.parse_args()
    today = datetime.datetime.now(datetime.timezone.utc)
    if a.cmd == "plan":
        print(json.dumps(plan(os.environ.get("AREAS", "").strip(),
                              read_list(a.live), today.day)))
    elif a.cmd == "list":
        entries = []
        for path in glob.glob(os.path.join(a.entries, "**", "*.json"),
                              recursive=True):
            with open(path) as f:
                entries.append(json.load(f))
        merged = merge(read_list(a.live), entries)
        if not merged:
            raise SystemExit("::error::no squares to list")
        with open(a.out, "w") as f:
            json.dump({"format": 1, "charts": merged}, f,
                      separators=(",", ":"))
        print(f"{len(entries)} squares new, {len(merged)} listed, "
              f"{sum(e.get('bytes', 0) for e in merged) / 1e9:.2f} GB")
    elif a.cmd == "stale":
        for name in stale(read_list(a.live), _packs.read_objects(a.objects),
                          today):
            print(name)
    else:
        held = sum(b for n, (_, b) in _packs.read_objects(a.objects).items()
                   if n.startswith("charts/"))
        new = sum(os.path.getsize(p) for p in glob.glob(
            os.path.join(a.add, "**", "*" + SUFFIX), recursive=True))
        print(f"{held / 1e9:.2f} GB of charts in the bucket, {new / 1e6:.0f} MB more")
        if held + new > MOST_BYTES:
            raise SystemExit("::error::more charts than there should be: "
                             "not published")


if __name__ == "__main__":
    main()
