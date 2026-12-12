"""Print what each depth layer in a chart pack says at well-known places.

Usage: python3 check_pack.py PACK.sfchart
Depths are metres at the lowest astronomical tide; "-" means no data.
"""

import json
import struct
import sys

import numpy as np

PLACES = {
    "Spithead main channel (off Gilkicker)": (50.7720, -1.1240),
    "Portsmouth harbour entrance": (50.7935, -1.1095),
    "Ryde Sands (dries)": (50.7380, -1.1500),
    "Mid Solent off Cowes": (50.7800, -1.2950),
    "Hurst Narrows": (50.7060, -1.5480),
    "North Channel, west Solent": (50.7110, -1.5800),
    "Needles Channel": (50.6700, -1.6000),
    "Lymington river mouth": (50.7400, -1.5150),
}


def unrle(b, size):
    a = np.frombuffer(b, dtype=np.uint8).reshape(-1, 3)
    counts = a[:, 1].astype(int) | (a[:, 2].astype(int) << 8)
    out = np.repeat(a[:, 0], counts)
    assert out.size == size, (out.size, size)
    return out


def read(path):
    b = open(path, "rb").read()
    assert b[:8] == b"SFCHART2", "not a version 2 chart pack"
    w, s, e, n, cols, rows = struct.unpack_from("<ddddii", b, 8)
    p = 48

    def chunk():
        nonlocal p
        k, = struct.unpack_from("<I", b, p)
        c = b[p + 4:p + 4 + k]
        p += 4 + k
        return c

    meta = json.loads(chunk())
    land = unrle(chunk(), cols * rows).reshape(rows, cols)
    layers = []
    count = b[p]
    p += 1
    for _ in range(count):
        info = json.loads(chunk())
        lw, ls, le, ln, lc, lr = struct.unpack_from("<ddddii", b, p)
        p += 40
        v = unrle(chunk(), lc * lr).reshape(lr, lc)
        layers.append((info, (lw, ls, le, ln), v))
    return meta, (w, s, e, n), land, layers


def main(path):
    meta, (w, s, e, n), land, layers = read(path)
    print("Area:", meta.get("area"), "built", meta.get("built"))
    rows, cols = land.shape
    head = "".join(f"{i['key']:>10}" for i, _, _ in layers)
    print(f"{'place':40} {'land':>5}{head}")
    for name, (lat, lon) in PLACES.items():
        r = int((lat - s) / (n - s) * rows)
        c = int((lon - w) / (e - w) * cols)
        out = f"{name:40} {('yes' if land[r, c] else 'no'):>5}"
        for info, (lw, ls, le, ln), v in layers:
            lr, lc = v.shape
            rr = int((lat - ls) / (ln - ls) * lr)
            cc = int((lon - lw) / (le - lw) * lc)
            x = int(v[rr, cc])
            out += f"{'-' if x == 0 else ('%.1f' % (x / 10)):>10}"
        print(out)


if __name__ == "__main__":
    main(sys.argv[1])
