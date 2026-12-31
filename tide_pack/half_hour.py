"""Put the half hour right in the tides outside the North West Shelf.

Plain English: the Copernicus files for Iberia and for the whole world give
one value for each hour, marked with the time that hour BEGINS, while the
value belongs to the middle of it. The tide constants were worked out as if
the time was exact, so high water, low water and the streams all came 30
minutes early. The North West Shelf's files hold the value at the very time
they are marked with, and are right.

How we know: against 979 tide gauges in 51 countries the main tide of the
world's model was early by 31 minutes in the middle, and Iberia's by 28 at 53
gauges. The other waves, slow and quick, were early by the same time, not the
same angle, and only a clock does that. The streams go with the heights: the
slope of the sea and the streams it drives fit each other as they are, so
both move together.

apply() turns every wave by what it moves in half an hour and marks the
tides with "minutesAdded", so they are never moved twice. A reader that finds
no mark on tides from these two models can do the same itself.

The constants in the bucket (build/tides/) stay as they were worked out:
this runs each time a pack is built, as gauge_fix.py does.
"""

import json
import struct

import numpy as np

MINUTES = 30
SOURCES = ("ibi", "global")
MARK = "minutesAdded"


def apply(tides, verbose=True):
    """The same tides with the half hour put right, or as they were for
    another source or where it is done already."""
    n, = struct.unpack_from("<I", tides, 8)
    meta = json.loads(tides[12:12 + n])
    if meta.get("tideSource") not in SOURCES or MARK in meta:
        return tides
    if "detail" in meta or "stations" in meta:
        raise ValueError("the half hour goes in before the finer streams")
    turn = np.array([c["speed"] for c in meta["constituents"]]) * MINUTES / 60
    nc = len(turn)
    body = bytearray(tides[12 + n:])
    p = meta["nodeMonths"] * nc * 8
    for _ in range(meta["rows"] * meta["cols"]):
        if body[p] == 0:
            p += 1
            continue
        waves = np.frombuffer(bytes(body[p + 5:p + 5 + nc * 12]),
                              "<f2").astype(float).reshape(nc, 6)
        # Height, east and north: size, then degrees behind the moon.
        waves[:, 1::2] = (waves[:, 1::2] + turn[:, None]) % 360
        body[p + 5:p + 5 + nc * 12] = waves.astype("<f2").tobytes()
        p += 5 + nc * 12
    meta[MARK] = MINUTES
    head = json.dumps(meta).encode()
    if verbose:
        print(f"tides moved {MINUTES} minutes later: the model's hours are "
              "marked with their beginning")
    return b"SFTIDE01" + struct.pack("<I", len(head)) + head + bytes(body)
