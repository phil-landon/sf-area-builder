"""Give rivers and harbours a tide of their own.

Plain English: the tide model knows the sea outside, not the river behind the
mouth, where the tide comes later and changes size: at London Bridge it is an
hour and a half after the sea's. So there the tide comes from the gauges along
the river instead. rivers.py draws the rivers, make_river_gauges.py works out
the tide at their gauges, and make_harbour_tides.py what it is along each
stretch, in gauges/rivers_and_harbours.json. This puts the ones in or beside a pack's
area into the header of its tides ("harbours"), where an older reader takes
no notice of them.

Each harbour has a name, the circles that cover it ([latitude, longitude,
metres];
where two overlap, the one a point is deepest inside counts), how far its mean level is
above its lowest astronomical tide ("z0"), and its waves: amplitude in
metres and phase in degrees for each of the pack's constituents, in order.

Usage: python3 tide_pack/harbour_tides.py IN.sftide OUT.sftide
"""

import json
import math
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
# All of them, from make_harbour_tides.py, and the five that packs have had from
# the start. Packs get the five until the readers in use look a harbour up by
# place: an older one tries every circle for every point of a route.
ALL = os.path.join(HERE, "gauges", "rivers_and_harbours.json")
FIVE = os.path.join(HERE, "gauges", "harbours.json")
HARBOURS = FIVE
KM = 111.2  # in a degree of latitude


def touches(circle, meta):
    """Whether a circle reaches into the area the tides are for."""
    lat, lon, metres = circle
    up = metres / 1000 / KM
    across = up / math.cos(math.radians(lat))
    return (meta["south"] - up <= lat <= meta["north"] + up
            and meta["west"] - across <= lon <= meta["east"] + across)


def apply(tides, table=None, verbose=True):
    """The .sftide [tides] with the harbours in its area. Unchanged when
    there are none or they are in already."""
    if table is None:
        with open(HARBOURS) as f:
            table = json.load(f)
    n, = struct.unpack_from("<I", tides, 8)
    meta = json.loads(tides[12:12 + n])
    if "harbours" in meta:
        return tides
    names = [c["name"] for c in meta["constituents"]]
    out = []
    for h in table["harbours"]:
        if not any(touches(c, meta) for c in h["area"]):
            continue
        waves = []
        for name in names:
            waves += h["waves"].get(name, [0, 0])
        out.append({"name": h["name"], "area": h["area"], "z0": h["z0"],
                    "waves": waves})
    if not out:
        return tides
    meta["harbours"] = out
    meta["credit"] += " " + table["credit"]
    if verbose:
        print("harbours with a tide of their own: "
              + ", ".join(h["name"] for h in out))
    m = json.dumps(meta).encode()
    return bytes(tides[:8] + struct.pack("<I", len(m)) + m + tides[12 + n:])


if __name__ == "__main__":
    with open(sys.argv[1], "rb") as f:
        done = apply(f.read())
    with open(sys.argv[2], "wb") as f:
        f.write(done)
