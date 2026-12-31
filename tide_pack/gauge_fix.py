"""Put the North West Shelf model's tides right from tide gauges.

Plain English: the model behind the tides round the UK, Ireland and the
North Sea is good everywhere but a little early: its main lunar tide (M2)
comes about 4 degrees, 8 minutes, too soon at most gauges (its makers' own
quality document says the same, CMEMS-NWS-QUID-004-013), it is some 10 %
too big down the North Sea coast, and one smaller wave (NU2) is nearly
missing, which costs most at weak tides. Tide gauges know the right answer,
but only where they stand. So at each gauge we work out how far the model is
out, wave by wave, and spread that over the sea around it: strongly near a
gauge, gently further off, and measured round the land, by water, so that a
gauge on one side of a headland doesn't speak for the other side.

  * The big waves (RATIO) are multiplied: "7 degrees later, 0.9 times as big".
  * The small ones the model lacks or gets badly wrong (RELATIVE) are worked
    out from a bigger neighbour, as gauges show them: NU2 is about a fifth
    of N2 round the UK.
  * Shallow-water waves (ADDED) differ too much from place to place for a
    ratio, so the difference itself is spread, over a shorter distance.

Between gauges the values come from kriging (Gaussian process regression):
the best estimate when nearby gauges agree more than distant ones. Far from
any gauge it settles on the middle value of all of them.

Streams: there are no free stream measurements to go by, so they only get
the heights' change of TIMING, to keep slack water where it belongs beside
high water, and the RELATIVE waves. How fast the model's streams run is left
alone.

The heights' zero, the lowest astronomical tide, is worked out again from
the corrected waves. The file keeps its format (SFTIDE01), with "gaugeFix"
in its header. The constants kept in the bucket stay the model's own: this
runs each time a pack is built, so new gauges need no new download.

The numbers are in gauges/nws_gauges.json, and the sea they are measured
over in gauges/nws_sea.npz: make_gauge_fix.py makes both and checks them.

Usage: python3 tide_pack/gauge_fix.py IN.sftide OUT.sftide
"""

import json
import os
import struct
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build_tides  # noqa: E402
import narrow_streams  # noqa: E402

GAUGES = os.path.join(HERE, "gauges", "nws_gauges.json")
SEA = os.path.join(HERE, "gauges", "nws_sea.npz")
VERSION = 1
CREDIT = ("Tide gauges: TICON-4 (Hart-Davis, Dettmering and Seitz, 2025, "
          "doi.org/10.17882/109129), CC BY 4.0, changed for this pack.")

RATIO = ("M2", "S2", "N2", "K2", "O1", "K1", "P1", "Q1")
# Each of these from the wave beside it, which must be in RATIO.
RELATIVE = {"NU2": "N2", "MU2": "N2", "2N2": "N2", "L2": "M2", "LDA2": "M2"}
ADDED = ("M4", "MS4", "MN4", "MK4", "S4", "M6", "2MS6", "2MN6", "M3", "MK3",
         "MO3", "SK3", "2SM2", "2SM6", "2MK6", "J1", "OO1")

# How far a gauge's word carries, in km by water: 0.6 of it over the first
# distance and 0.4 over the second; then how much two gauges side by side may
# differ. Chosen by leaving each gauge out in turn (make_gauge_fix.py check).
REACH = {"ratio": (400, 30, 0.03), "relative": (400, 50, 0.1),
         "added": (150, 30, 0.05)}
KM = 111.2  # in a degree of latitude


class Sea:
    """The model's squares that are sea, and distances over them."""

    def __init__(self, south, west, dlat, dlon, sea):
        self.south, self.west = float(south), float(west)
        self.dlat, self.dlon, self.sea = float(dlat), float(dlon), sea

    @classmethod
    def load(cls, path=SEA):
        with np.load(path) as f:
            south, west, dlat, dlon = f["grid"]
            rows, cols = f["shape"]
            sea = np.unpackbits(f["sea"], count=rows * cols).astype(bool)
        return cls(south, west, dlat, dlon, sea.reshape(rows, cols))

    def nodes(self, lat, lon):
        """Each point's square, or -1 where that is off the grid or land."""
        rows, cols = self.sea.shape
        r = np.round((np.asarray(lat) - self.south) / self.dlat).astype(int)
        c = np.round((np.asarray(lon) - self.west) / self.dlon).astype(int)
        ok = (r >= 0) & (r < rows) & (c >= 0) & (c < cols)
        ok[ok] = self.sea[r[ok], c[ok]]
        return np.where(ok, r * cols + c, -1)

    def distances(self, start, end):
        """km by water from each node of [start] to each of [end]."""
        from scipy.sparse import csr_matrix
        from scipy.sparse.csgraph import dijkstra
        rows, cols = self.sea.shape
        at = np.arange(rows * cols).reshape(rows, cols)
        squeeze = np.cos(np.radians(self.south + np.arange(rows) * self.dlat))
        a, b, km = [], [], []
        for dr, dc in ((0, 1), (1, 0), (1, 1), (1, -1)):
            one = np.s_[:rows - dr, max(0, -dc):cols - max(0, dc)]
            two = np.s_[dr:, max(0, dc):cols - max(0, -dc)]
            both = self.sea[one] & self.sea[two]
            step = KM * np.hypot(dr * self.dlat,
                                 dc * self.dlon * squeeze[:rows - dr])
            a.append(at[one][both])
            b.append(at[two][both])
            km.append(np.broadcast_to(step[:, None], both.shape)[both])
        graph = csr_matrix((np.concatenate(km),
                            (np.concatenate(a), np.concatenate(b))),
                           shape=(rows * cols, rows * cols))
        out = np.empty((len(start), len(end)))
        for i, s in enumerate(start):
            out[i] = dijkstra(graph, directed=False, indices=s)[end]
        return out


def spread(values, between, to_cells, reach):
    """One wave's correction in every square. [values] (complex, one for
    each gauge, NaN where it has none), distances [between] the gauges and
    from gauges [to_cells]."""
    far, near, noise = reach
    has = np.isfinite(values)
    if not has.any():
        return None
    v = values[has]
    middle = np.median(v.real) + 1j * np.median(v.imag)

    def alike(d):
        return 0.6 * np.exp(-d / far) + 0.4 * np.exp(-d / near)

    k = alike(between[np.ix_(has, has)]) + noise * np.eye(len(v))
    return middle + alike(to_cells[has]).T @ np.linalg.solve(k, v - middle)


def corrections(gauges, between, to_cells):
    """{wave: (kind, complex value for each square)}."""
    out = {}
    for kind, waves in (("ratio", RATIO), ("relative", RELATIVE),
                        ("added", ADDED)):
        for w in waves:
            v = np.array([complex(*g["fix"][w]) if w in g["fix"]
                          else complex(np.nan) for g in gauges])
            c = spread(v, between, to_cells, REACH[kind])
            if c is not None:
                out[w] = (kind, c)
    return out


def correct(names, per, fixes):
    """[per] (squares, waves, 6: amplitude and phase of height, east and
    north stream), corrected."""
    z = per[:, :, 0::2] * np.exp(-1j * np.radians(per[:, :, 1::2]))
    at = {n: i for i, n in enumerate(names)}
    for kind in ("ratio", "relative", "added"):  # parents first
        for w, (k, c) in fixes.items():
            if k != kind or w not in at:
                continue
            i = at[w]
            if kind == "ratio":
                z[:, i, 0] *= c
                z[:, i, 1:] *= (c / np.abs(c))[:, None]
            elif kind == "relative":
                z[:, i] = z[:, at[RELATIVE[w]]] * c[:, None]
            else:
                z[:, i, 0] += c
    out = np.empty_like(per)
    out[:, :, 0::2] = np.abs(z)
    out[:, :, 1::2] = np.mod(-np.degrees(np.angle(z)), 360)
    return out


def apply(tides, gauges=None, sea=None, verbose=True):
    """The .sftide [tides] put right. Unchanged when they come from another
    model or are corrected already."""
    meta, end, z0, per = narrow_streams.read_tides(tides)
    if meta.get("tideSource", "nws") != "nws" or "gaugeFix" in meta:
        return tides
    if gauges is None:
        with open(GAUGES) as f:
            gauges = json.load(f)["gauges"]
    sea = sea or Sea.load()
    rows, cols, nc, _ = per.shape
    wet = np.flatnonzero(~np.isnan(z0.reshape(-1)))
    if not len(wet):
        return tides
    dlat = (meta["north"] - meta["south"]) / rows
    dlon = (meta["east"] - meta["west"]) / cols
    nodes = sea.nodes(meta["south"] + (wet // cols + 0.5) * dlat,
                      meta["west"] + (wet % cols + 0.5) * dlon)
    stands = sea.nodes([g["at"][0] for g in gauges],
                       [g["at"][1] for g in gauges])
    if (stands < 0).any():
        raise ValueError("a gauge's square is not sea in " + SEA)
    known = nodes >= 0
    d = sea.distances(stands, np.concatenate([stands, nodes[known]]))
    between = d[:, :len(stands)]
    to_cells = np.full((len(stands), len(wet)), np.inf)  # inf: no way there
    to_cells[:, known] = d[:, len(stands):]
    names = [c["name"] for c in meta["constituents"]]
    old = per.reshape(-1, nc, 6)[wet]
    new = correct(names, old, corrections(gauges, between, to_cells))
    above = -build_tides.lowest_astronomical_tide(
        np.zeros(len(wet)), new[:, :, 0].T, new[:, :, 1].T, names,
        (meta["south"] + meta["north"]) / 2)
    if verbose:
        i = names.index("M2")
        later = (new[:, i, 1] - old[:, i, 1] + 180) % 360 - 180
        speed = meta["constituents"][i]["speed"]
        print(f"tide gauges: main tide {np.median(later) / speed * 60:.0f} min"
              " later and "
              f"{np.median(new[:, i, 0] / np.maximum(old[:, i, 0], 1e-3)):.2f}"
              " times as big in the middle square; mean level above LAT "
              f"{np.nanmedian(z0):.2f} -> {np.median(above):.2f} m")
    meta["gaugeFix"] = {"version": VERSION, "gauges": len(gauges)}
    meta["source"] += " Put right from tide gauges (TICON-4)."
    meta["credit"] += " " + CREDIT
    n, = struct.unpack_from("<I", tides, 8)
    nodes_end = 12 + n + meta["nodeMonths"] * nc * 8
    m = json.dumps(meta).encode()
    out = bytearray(tides[:8]) + struct.pack("<I", len(m)) + m
    out += tides[12 + n:nodes_end]
    place = np.full(rows * cols, -1)
    place[wet] = np.arange(len(wet))
    for i in place:
        if i < 0:
            out += b"\x00"
        else:
            out += b"\x01" + struct.pack("<f", above[i])
            out += new[i].astype("<f2").tobytes()
    return bytes(out + tides[end:])


if __name__ == "__main__":
    with open(sys.argv[1], "rb") as f:
        fixed = apply(f.read())
    with open(sys.argv[2], "wb") as f:
        f.write(fixed)
