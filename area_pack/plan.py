"""Which squares the "Area packs" job builds this time, shared out into
groups, one group a job (for its matrix: GitHub allows 256 jobs).

  by hand ("Run workflow"): the squares, packs or batches named in AREAS,
      comma-separated ("popular", "coasts", "arctic", "all", a pack key
      such as gb_n50e000, or square keys such as n50w002);
  the monthly run: every square ("all");
  a working branch with nothing named: a few squares that between them
      use every kind of source (North West Shelf tides, no tides in the
      Baltic, global tides with NOAA current stations), as a check.

Prints a JSON list of groups, each a comma-separated string of square
keys, at most MAX_JOBS of them.
"""

import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from areas import expand  # noqa: E402

MAX_JOBS = 250
# A Solent square, Stockholm, Long Island Sound.
CHECK_SQUARES = ["n50w002", "n59e018", "n41w074"]


def groups(keys, max_jobs=MAX_JOBS):
    """[keys] in at most [max_jobs] groups of nearly equal size, keeping
    neighbouring squares together."""
    if not keys:
        return []
    size = math.ceil(len(keys) / max_jobs)
    return [",".join(keys[i:i + size]) for i in range(0, len(keys), size)]


def main():
    wanted = os.environ.get("AREAS", "").strip()
    branch = os.environ.get("BRANCH_BUILD") == "1"
    if wanted:
        keys = expand([k.strip() for k in wanted.split(",") if k.strip()])
    elif branch:
        keys = expand(CHECK_SQUARES)
    else:
        keys = expand(["all"])
    print(json.dumps(groups(keys)))


if __name__ == "__main__":
    main()
