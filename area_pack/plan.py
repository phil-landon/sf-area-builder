"""Which squares the "Area packs" job builds this time, shared out into
groups, one group a job (for its matrix: GitHub allows 256 jobs).

  by hand ("Run workflow"): the squares, packs or batches named in AREAS,
      comma-separated ("popular", "coasts", "arctic", "all", a pack key
      such as gb_n50e000, or square keys such as n50w002). A batch can be
      built a part at a time: "coasts:2/4" is the second quarter of the
      coasts squares;
  the monthly run, or a run on main with nothing named: one sixth of the
      world ("all:N/6", N from the month), so every square is rebuilt
      twice a year and no job gets more than a few squares;
  a working branch with nothing named: a few squares that between them
      use every kind of source (North West Shelf tides, no tides in the
      Baltic, global tides with NOAA current stations), as a check.

Prints a JSON list of groups, each a comma-separated string of square
keys, at most MAX_JOBS of them.
"""

import datetime
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from areas import expand  # noqa: E402

MAX_JOBS = 250
# The monthly run rebuilds this share of the world.
MONTHLY_PARTS = 6
# A Solent square, Stockholm, Long Island Sound.
CHECK_SQUARES = ["n50w002", "n59e018", "n41w074"]


def groups(keys, max_jobs=MAX_JOBS):
    """[keys] in at most [max_jobs] groups of nearly equal size, keeping
    neighbouring squares together."""
    if not keys:
        return []
    size = math.ceil(len(keys) / max_jobs)
    return [",".join(keys[i:i + size]) for i in range(0, len(keys), size)]


def part(keys, n, m):
    """The [n]th of [m] nearly equal runs of [keys] (sorted, so
    neighbouring squares stay together), n counted from 1."""
    if not 1 <= n <= m:
        raise SystemExit(f"part {n}/{m}: N must be 1 to {m}")
    keys = sorted(keys)
    return keys[(n - 1) * len(keys) // m:n * len(keys) // m]


def select(names):
    """Square keys for [names]; a name may end ":N/M" for a part."""
    keys = []
    for name in names:
        if ":" in name:
            what, frac = name.split(":", 1)
            try:
                n, m = (int(x) for x in frac.split("/"))
            except ValueError:
                raise SystemExit(f"{name}: write a part as NAME:N/M")
            keys += part(expand([what]), n, m)
        else:
            keys += expand([name])
    return list(dict.fromkeys(keys))


def monthly(month):
    """This month's share of the world, such as "all:3/6"."""
    return f"all:{(month - 1) % MONTHLY_PARTS + 1}/{MONTHLY_PARTS}"


def main():
    wanted = os.environ.get("AREAS", "").strip()
    branch = os.environ.get("BRANCH_BUILD") == "1"
    if wanted:
        keys = select([k.strip() for k in wanted.split(",") if k.strip()])
    elif branch:
        keys = expand(CHECK_SQUARES)
    else:
        keys = select([monthly(datetime.date.today().month)])
    print(json.dumps(groups(keys)))


if __name__ == "__main__":
    main()
