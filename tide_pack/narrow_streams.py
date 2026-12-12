"""Make tidal streams realistic in narrow channels and harbour entrances.

Plain English: the tide model we use (Copernicus, about 1.5 km squares) is
good in open water, but a 1.5 km square can't see a channel 300 m wide. The
same water still has to get through, so where the real channel is narrower
or deeper than the model's squares the stream runs faster than the model
says. Two simple, well-known rules fix most of it:

  1. Water is conserved through a channel (continuity). Across a line drawn
     at right angles to the stream, the model tells us how much water flows
     each second. We spread that same amount over the REAL channel (from the
     chart pack's land and depths), giving more of it to the deeper parts,
     as real streams do (speed grows with depth to the power 2/3, the usual
     rule for flow held back by the seabed). Narrow, deep places like Hurst
     Narrows come out faster; shallow banks beside them slower.

  2. Harbours fill and empty through their entrance (the "tidal prism").
     Most harbours are too small for the model to have any water in them at
     all, so it gives no stream. But every square metre of a harbour rises
     and falls with the tide, and that water must pass through the entrance:
     flow = (harbour area behind this point) x (how fast the tide is rising)
     / (the channel's cross-section). We work out, for each square inside a
     harbour, which way the water drains to the open sea and how much
     harbour lies behind it, much as rainfall is routed down rivers. Drying
     mud and sand count too (half, as they're only covered part of the
     time). The speed then follows the tide-height curve, so the flood runs
     while the tide rises and the ebb while it falls, and the quicker fall
     of the Solent's tide gives the stronger ebb that real harbours have.

Places the model already handles well are left alone. The result is a
finer grid (three chart squares, about 170 m) added to the tide constants
when the area pack is built. Older apps simply ignore it.

Format: the tide constants' JSON gains "detail": {builder, west, south,
east, north, cols, rows, scaled, harbour}, and after the last square come:
  [scaled] records: varint (square index minus the previous record's, the
      first counted from -1), uint8 code. The stream there is the model's
      stream times 2 ** ((code - 128) / 32).
  [harbour] records: varint (index step, as above), float16 ratio,
      uint8 ebb direction (towards, degrees = value * 360 / 256),
      varint model square (row * cols + col) whose tide height is used.
      The stream there is ratio x (rate the tide height rises, m/s),
      flowing against the ebb direction while the tide rises.
Squares are counted south row first, west to east, like the model's.

Usage (for testing; normally build_area_pack.py calls add_detail()):
  python3 narrow_streams.py AREA.sfarea.gz [OUT.sftide]
prints the spring rates at well-known places before and after.
"""

import gzip
import json
import math
import os
import struct
import sys
from collections import deque

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "chart_pack"))
import check_pack  # noqa: E402

BUILDER = "streams-1"
BLOCK = 3            # chart squares per detail square, each way
REACH_M = 3000       # how far each way a cross-section looks for the shore
MIN_SCALE, MAX_SCALE = 0.4, 2.0
MIN_DEPTH = 0.5      # metres at mean sea level, for squares that nearly dry
DRYING_WEIGHT = 0.5  # share of a drying area that fills and empties
OPEN_SEA_M = 3000    # water this far from land counts as open sea
SPREAD = 3           # squares across which harbour flow is shared out
THROUGH_FLOW = 0.75  # m/s: a model spring stream this strong is a channel
MODEL_WET_POWER = 0.5  # see continuity_scale
KNOTS = 1.9438444924406

# Spring rates (knots) to check the result against. Portsmouth: Royal Navy
# notice to mariners; Chichester: Chichester Harbour Conservancy; Hurst:
# sailors' usual figure. The others are rough pilot-book figures. All are
# approximate: rates vary with the exact spot.
REFERENCE = {
    "Hurst Narrows": ((50.7055, -1.5455), "4-4.5 (ebb)"),
    "Needles Channel": ((50.6640, -1.5950), "3-3.5"),
    "Off Yarmouth": ((50.7150, -1.4900), "2.5-3"),
    "Off Cowes": ((50.7720, -1.3000), "2.5-3"),
    "Calshot": ((50.8150, -1.3050), "1.5-2"),
    "Spithead": ((50.7720, -1.1240), "1.5-2"),
    "Portsmouth entrance": ((50.7930, -1.1110), "up to 5"),
    "Langstone entrance": ((50.7870, -1.0270), "4-5"),
    "Chichester entrance": ((50.7880, -0.9260), "ebb 6.4, flood 2.8"),
    "Lymington river": ((50.7520, -1.5310), "1.5-2.5"),
    "Poole entrance": ((50.6810, -1.9480), "4-5"),
    "St Catherine's Point": ((50.5650, -1.2950), "4-5"),
}


# ------------------------------------------------------------- reading

def read_tides(b):
    """(meta, cells end offset, z0 grid, constants (rows, cols, nc, 6))."""
    n, = struct.unpack_from("<I", b, 8)
    meta = json.loads(b[12:12 + n])
    p = 12 + n
    nc = len(meta["constituents"])
    p += meta["nodeMonths"] * nc * 8
    rows, cols = meta["rows"], meta["cols"]
    z0 = np.full(rows * cols, np.nan)
    per = np.full((rows * cols, nc, 6), np.nan)
    for i in range(rows * cols):
        if b[p] == 0:
            p += 1
            continue
        z0[i], = struct.unpack_from("<f", b, p + 1)
        per[i] = np.frombuffer(b, "<f2", nc * 6, p + 5).reshape(nc, 6)
        p += 5 + nc * 12
    return meta, p, z0.reshape(rows, cols), per.reshape(rows, cols, nc, 6)


def _zz(n):
    return (n >> 1) ^ -(n & 1)


def map_areas(b, names):
    """Polygons (lists of (lon, lat) rings) of the zoomed-out copy of each
    named area layer in an .sfmap."""
    n, = struct.unpack_from("<I", b, 8)
    meta = json.loads(b[12:12 + n])
    x0, y0 = meta["bounds"][0], meta["bounds"][1]
    p = 12 + n
    out = {k: [] for k in names}

    def varint():
        nonlocal p
        v = s = 0
        while True:
            c = b[p]
            p += 1
            v |= (c & 0x7F) << s
            s += 7
            if c < 0x80:
                return v

    for layer in meta["layers"]:
        want = layer["name"] in names and layer["minZoom"] == 0 \
            and layer["kind"] == "area"
        for _ in range(layer["count"]):
            p += 1
            label = varint()
            p += label
            rings = []
            px = py = 0
            for _ in range(varint()):
                ring = []
                for _ in range(varint()):
                    px += _zz(varint())
                    py += _zz(varint())
                    ring.append((x0 + px * 1e-5, y0 + py * 1e-5))
                rings.append(ring)
            if want:
                out[layer["name"]].append(rings)
    return out


def rasterize(polys, bounds, cols, rows):
    """South-row-first boolean grid of where [polys] cover square centres."""
    from rasterio.features import rasterize as rz
    from rasterio.transform import from_bounds
    from shapely import make_valid
    from shapely.geometry import Polygon
    shapes = []
    for rings in polys:
        if len(rings[0]) >= 3:
            # Simplified outlines can cross themselves; mend them first.
            shapes.append((make_valid(Polygon(
                rings[0], [r for r in rings[1:] if len(r) >= 3])), 1))
    if not shapes:
        return np.zeros((rows, cols), bool)
    g = rz(shapes, out_shape=(rows, cols),
           transform=from_bounds(*bounds, cols, rows), dtype="uint8")
    return g[::-1].astype(bool)


# ------------------------------------------------------------- the grid

class Grid:
    """The detail grid: BLOCK x BLOCK chart squares per square."""

    def __init__(self, chart, tide_meta, z0):
        _, (w, s, e, n), land, layers = chart
        crows, ccols = land.shape
        self.cols = -(-ccols // BLOCK)
        self.rows = -(-crows // BLOCK)
        dlon, dlat = (e - w) / ccols, (n - s) / crows
        self.w, self.s = w, s
        self.dlon, self.dlat = dlon * BLOCK, dlat * BLOCK
        self.e = w + self.cols * self.dlon
        self.n = s + self.rows * self.dlat
        mid = math.radians((s + n) / 2)
        self.dx = self.dlon * 111320 * math.cos(mid)  # metres
        self.dy = self.dlat * 110540
        pad = np.ones((self.rows * BLOCK, self.cols * BLOCK), np.uint8)
        pad[:crows, :ccols] = land
        blocks = pad.reshape(self.rows, BLOCK, self.cols, BLOCK)
        self.wet_share = 1 - blocks.mean(axis=(1, 3))
        self.water = self.wet_share > 0
        self.lat = s + (np.arange(self.rows) + 0.5) * self.dlat
        self.lon = w + (np.arange(self.cols) + 0.5) * self.dlon
        lat2, lon2 = np.meshgrid(self.lat, self.lon, indexing="ij")
        # Depth at the lowest tide: finest layer with data wins.
        depth = np.zeros((self.rows, self.cols))
        for info, (lw, ls, le, ln), v in sorted(
                layers, key=lambda l: (l[1][2] - l[1][0]) / l[2].shape[1]):
            lr, lc = v.shape
            rr = np.clip(((lat2 - ls) / (ln - ls) * lr).astype(int), 0, lr - 1)
            cc = np.clip(((lon2 - lw) / (le - lw) * lc).astype(int), 0, lc - 1)
            d = v[rr, cc] / 10.0
            depth = np.where((depth == 0) & (d > 0), d, depth)
        # The model's mean sea level above the lowest tide, nearest square.
        t = tide_meta
        tr = np.clip(((lat2 - t["south"]) / (t["north"] - t["south"])
                      * t["rows"]).astype(int), 0, t["rows"] - 1)
        tc = np.clip(((lon2 - t["west"]) / (t["east"] - t["west"])
                      * t["cols"]).astype(int), 0, t["cols"] - 1)
        self.model_cell = tr * t["cols"] + tc
        self.model_wet = ~np.isnan(z0[tr, tc])
        mean_level = np.nanmean(z0)
        zl = np.where(np.isnan(z0[tr, tc]), mean_level, z0[tr, tc])
        self.h = np.where(self.water, np.maximum(depth + zl, MIN_DEPTH), 0)

    def bilinear(self, field, tide_meta):
        """[field] (model rows, cols, ...) at every detail square, weighting
        only model sea squares (NaN where none of the four is sea)."""
        t = tide_meta
        lat2, lon2 = np.meshgrid(self.lat, self.lon, indexing="ij")
        x = (lon2 - t["west"]) / (t["east"] - t["west"]) * t["cols"] - 0.5
        y = (lat2 - t["south"]) / (t["north"] - t["south"]) * t["rows"] - 0.5
        c0, r0 = np.floor(x).astype(int), np.floor(y).astype(int)
        fx, fy = x - c0, y - r0
        tot = np.zeros(lat2.shape)
        acc = np.zeros(lat2.shape + field.shape[2:], field.dtype)
        for dr, dc, wt in ((0, 0, (1 - fx) * (1 - fy)), (0, 1, fx * (1 - fy)),
                           (1, 0, (1 - fx) * fy), (1, 1, fx * fy)):
            r = np.clip(r0 + dr, 0, t["rows"] - 1)
            c = np.clip(c0 + dc, 0, t["cols"] - 1)
            v = field[r, c]
            ok = ~np.isnan(v.real if np.iscomplexobj(v) else v)
            if ok.ndim > 2:
                ok = ok.all(axis=tuple(range(2, ok.ndim)))
            wt = np.where(ok & (wt > 0), wt, 0)
            tot += wt
            vv = np.nan_to_num(v)
            acc += vv * (wt[..., None] if vv.ndim > 2 else wt)
        with np.errstate(invalid="ignore", divide="ignore"):
            out = acc / (tot[..., None] if acc.ndim > 2 else tot)
        out[tot == 0] = np.nan
        return out


def ellipse(per, k):
    """Major-axis amplitude (m/s) and direction (radians from east,
    0..pi) of constituent k's current ellipse, per model square."""
    ue = per[..., k, 2] * np.exp(1j * np.radians(per[..., k, 3]))
    vn = per[..., k, 4] * np.exp(1j * np.radians(per[..., k, 5]))
    # Velocity over the cycle is Re((ue, vn) e^{-i phase}); sample it.
    ph = np.linspace(0, np.pi, 36, endpoint=False)
    rot = np.exp(-1j * ph)
    u = (ue[..., None] * rot).real
    v = (vn[..., None] * rot).real
    sp = np.hypot(u, v)
    i = np.nanargmax(np.nan_to_num(sp, nan=-1), axis=-1)[..., None]
    amp = np.take_along_axis(sp, i, -1)[..., 0]
    ang = np.mod(np.arctan2(np.take_along_axis(v, i, -1)[..., 0],
                            np.take_along_axis(u, i, -1)[..., 0]), np.pi)
    amp[np.isnan(per[..., k, 2])] = np.nan
    return amp, ang


# ------------------------------------------------------------- rule 1

def continuity_scale(g, tide_meta, per, names):
    """Speed factor per detail square from spreading the model's flow over
    the real channel (1 where the model needs no help)."""
    k = names.index("M2")
    amp_c, ang_c = ellipse(per, k)
    # Interpolate the axis as a doubled angle so 179 and 1 degrees agree.
    axis = amp_c * np.exp(2j * ang_c)
    field = np.stack([amp_c, axis.real, axis.imag], axis=-1)
    f = g.bilinear(field, tide_meta)
    um = f[..., 0]
    ang = np.angle(f[..., 1] + 1j * f[..., 2]) / 2
    model = g.model_wet & ~np.isnan(um)
    # The model's own depth isn't in the data; take it to be the real wet
    # depth averaged over one model square, as models are built.
    from scipy.ndimage import uniform_filter
    t = tide_meta
    wy = max(1, round((t["north"] - t["south"]) / t["rows"] / g.dlat))
    wx = max(1, round((t["east"] - t["west"]) / t["cols"] / g.dlon))
    # Averaged the way flow sees it (depth ** 5/3, as below), so that over
    # an uneven seabed the total flow stays the model's.
    wet = g.water.astype(float)
    share = np.maximum(uniform_filter(wet, (wy, wx), mode="nearest"), 1e-6)
    hm = uniform_filter(g.h ** (5 / 3) * wet, (wy, wx), mode="nearest") / share
    # Where a model square is partly land, the model's depth there is
    # somewhere between the depth of the water part and that depth spread
    # over the whole square. MODEL_WET_POWER picks the point in between
    # (0: water part only, 1: spread over the square); 0.5 matched the
    # published rates best (see check()).
    hm = np.maximum(np.maximum(hm, 0) ** 0.6 * share ** MODEL_WET_POWER,
                    MIN_DEPTH)

    scale = np.ones((g.rows, g.cols))
    rr, cc = np.nonzero(g.water & model)
    step = min(g.dx, g.dy)
    K = int(REACH_M / step)
    for a in range(0, rr.size, 20000):
        r, c = rr[a:a + 20000], cc[a:a + 20000]
        th = ang[r, c]
        # At right angles to the stream, in squares.
        nx = -np.sin(th) * step / g.dx
        ny = np.cos(th) * step / g.dy
        q = np.zeros(r.size)      # model flow across the line, per second
        cap = np.zeros(r.size)    # real channel's capacity
        for sign in (1, -1):
            real_open = np.ones(r.size, bool)
            model_open = np.ones(r.size, bool)
            for i in range(0 if sign == 1 else 1, K + 1):
                yr = np.rint(r + sign * i * ny).astype(int)
                xc = np.rint(c + sign * i * nx).astype(int)
                inside = (yr >= 0) & (yr < g.rows) & (xc >= 0) & (xc < g.cols)
                yr, xc = np.clip(yr, 0, g.rows - 1), np.clip(xc, 0, g.cols - 1)
                is_water = g.water[yr, xc] & inside
                # The model's flow over what is really land must squeeze
                # into this channel, but water beyond that land is another
                # channel with its own flow.
                model_open &= model[yr, xc] & inside & (real_open | ~is_water)
                real_open &= is_water
                h = g.h[yr, xc]
                cap += np.where(real_open, h ** (5 / 3) * step, 0)
                u = np.nan_to_num(um[yr, xc]) * np.abs(np.cos(ang[yr, xc] - th))
                q += np.where(model_open, u * hm[yr, xc] * step, 0)
                if not (real_open | model_open).any():
                    break
        with np.errstate(invalid="ignore", divide="ignore"):
            speed = q / cap * g.h[r, c] ** (2 / 3)
            fac = speed / um[r, c]
        fac = np.where(np.isfinite(fac), fac, 1.0)
        # Water much shallower than the model square around it (a lagoon
        # behind a spit, a bank) is never faster than the model's stream,
        # only slower, however the cross-section works out.
        shallow = (g.h[r, c] / hm[r, c]) ** (2 / 3)
        fac = np.where(shallow < 1, np.minimum(fac, shallow), fac)
        scale[r, c] = np.clip(fac, MIN_SCALE, MAX_SCALE)
    # Smooth out single-square noise (median of the 3 x 3 water squares).
    from scipy.ndimage import generic_filter
    import warnings
    s = np.where(g.water & model, scale, np.nan)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # all-land 3 x 3s
        sm = generic_filter(s, np.nanmedian, size=3, mode="nearest")
    return np.where(g.water & model, np.nan_to_num(sm, nan=1.0), 1.0)


# ------------------------------------------------------------- rule 2

def harbour_flow(g, flats_extra, width_share, sea):
    """For detail squares the model has no water in: (ratio, ebb direction
    in radians from north, model square for heights), or ratio 0."""
    rows, cols = g.rows, g.cols
    area_sq = g.dx * g.dy
    # Open sea: water the model handles well ([sea]: its square and all
    # eight around it are sea, or it has a real stream), or far from land.
    # Everything else (harbours, creeks, the shallow edges) drains to it.
    from scipy.ndimage import distance_transform_edt
    shore_m = distance_transform_edt(g.water, sampling=(g.dy, g.dx))
    open_sea = g.water & ((shore_m >= OPEN_SEA_M)
                          | sea)
    inner = g.water & ~open_sea
    INF = 1e18
    dist = np.full((rows, cols), INF)
    seed = np.full((rows, cols), -1)
    dq = []
    nbrs = [(-1, 0, 1.0), (1, 0, 1.0), (0, -1, 1.0), (0, 1, 1.0),
            (-1, -1, 1.414), (-1, 1, 1.414), (1, -1, 1.414), (1, 1, 1.414)]
    for r, c in zip(*np.nonzero(open_sea)):
        dist[r, c] = 0
        seed[r, c] = g.model_cell[r, c] if g.model_wet[r, c] else -1
        dq.append((r, c))
    import heapq
    heap = [(0.0, r, c) for r, c in dq]
    heapq.heapify(heap)
    while heap:
        d, r, c = heapq.heappop(heap)
        if d > dist[r, c]:
            continue
        for dr, dc, w in nbrs:
            rr, cc = r + dr, c + dc
            if 0 <= rr < rows and 0 <= cc < cols and inner[rr, cc] \
                    and d + w < dist[rr, cc]:
                dist[rr, cc] = d + w
                # Tide heights from the square's own model square, else
                # from the nearest one on the way out to sea.
                seed[rr, cc] = g.model_cell[rr, cc] if g.model_wet[rr, cc] \
                    else seed[r, c]
                heapq.heappush(heap, (d + w, rr, cc))

    # Each square's own share of the harbour: its water, plus drying areas
    # and creeks the chart counts as land, given to the nearest water.
    own = np.where(inner, g.wet_share * area_sq, 0.0)
    extra = flats_extra * area_sq
    owner = np.full((rows, cols, 2), -1)
    dq = deque()
    for r, c in zip(*np.nonzero(g.water)):
        owner[r, c] = (r, c)
        dq.append((r, c))
    reach = 15  # squares (~2.5 km) a drying area can be from a channel
    hops = np.zeros((rows, cols), int)
    while dq:
        r, c = dq.popleft()
        if hops[r, c] >= reach:
            continue
        for dr, dc, _ in nbrs[:4]:
            rr, cc = r + dr, c + dc
            if 0 <= rr < rows and 0 <= cc < cols and owner[rr, cc, 0] < 0 \
                    and extra[rr, cc] > 0:
                owner[rr, cc] = owner[r, c]
                hops[rr, cc] = hops[r, c] + 1
                dq.append((rr, cc))
    has = (owner[..., 0] >= 0) & (extra > 0) & ~g.water
    np.add.at(own, (owner[has][:, 0], owner[has][:, 1]), extra[has])

    # Route each square's area towards the sea, nearest-to-sea last,
    # sharing it between lower neighbours by how easily water flows there.
    acc = own.copy()
    ebb = np.zeros((rows, cols, 2))
    order = np.argsort(-dist, axis=None)
    for idx in order:
        r, c = divmod(int(idx), cols)
        if not inner[r, c] or dist[r, c] >= INF:
            continue
        wts, tgt = [], []
        for dr, dc, w in nbrs:
            rr, cc = r + dr, c + dc
            if 0 <= rr < rows and 0 <= cc < cols and dist[rr, cc] < dist[r, c]:
                wts.append((dist[r, c] - dist[rr, cc]) / w
                           * g.h[rr, cc] ** (5 / 3))
                tgt.append((rr, cc, dr, dc, w))
        tot = sum(wts)
        if tot <= 0:
            continue
        for wt, (rr, cc, dr, dc, w) in zip(wts, tgt):
            share = wt / tot
            if inner[rr, cc]:
                acc[rr, cc] += acc[r, c] * share
            ebb[r, c] += share * np.array([dc * g.dx, dr * g.dy]) / (w * step_len(g))
    # Flow per metre of channel width. Then spread it across the channel
    # the same way as rule 1 (deeper water runs faster), over a few squares
    # either side, so one shallow or narrow square doesn't get it all.
    from scipy.ndimage import uniform_filter
    ok = inner & (dist < INF) & (seed >= 0)
    width = np.sqrt(g.dx * g.dy) * np.maximum(width_share, 0.34)
    flow = np.where(ok, acc, 0.0)  # m2 of harbour behind, per square
    conv = np.where(g.water, width * g.h ** (5 / 3), 0.0)
    flow_s = uniform_filter(flow, SPREAD, mode="constant")
    conv_s = uniform_filter(np.where(ok, conv, 0.0), SPREAD, mode="constant")
    ratio = np.zeros((rows, cols))
    with np.errstate(invalid="ignore", divide="ignore"):
        r_ = flow_s / conv_s * g.h ** (2 / 3)
    ratio[ok] = np.nan_to_num(r_[ok])
    direction = np.mod(np.arctan2(ebb[..., 0], ebb[..., 1]), 2 * np.pi)
    return ratio, direction, seed, acc


def step_len(g):
    return math.sqrt(g.dx * g.dy)


# ------------------------------------------------------------- writing

def _varint(n, out):
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return


def add_detail(tides, chart, basemap, verbose=True):
    """The tide constants [tides] (bytes) with the detail grid added (or
    replaced), worked out from the area's chart pack ([chart], as read by
    check_pack.read()) and offline map ([basemap], .sfmap bytes)."""
    meta, end, z0, per = read_tides(tides)
    meta.pop("detail", None)
    # Anything after the detail grid (NOAA stations) is dropped with it;
    # build_area_pack.py adds the stations again afterwards.
    meta.pop("stations", None)
    names = [c["name"] for c in meta["constituents"]]
    g = Grid(chart, meta, z0)
    scale = continuity_scale(g, meta, per, names)

    # The map's coastline is the true one (the chart's land is widened by a
    # square for safety, and counts sand and mud as land), so the map gives
    # channel widths and the drying areas that fill and empty.
    bounds = (g.w, g.s, g.e, g.n)
    areas = map_areas(basemap, {"land", "drying"})
    fine = (g.rows * BLOCK, g.cols * BLOCK)

    def share(polys):
        a = rasterize(polys, bounds, fine[1], fine[0]).astype(float)
        return a.reshape(g.rows, BLOCK, g.cols, BLOCK).mean(axis=(1, 3))

    land_share = share(areas["land"])
    dry_share = np.minimum(share(areas["drying"]), 1 - land_share)
    sea_share = np.clip(1 - land_share - dry_share, 0, 1)
    flats = np.where(g.water, 0.0, sea_share + DRYING_WEIGHT * dry_share)
    width_share = np.where(g.water, np.maximum(sea_share, g.wet_share), 0)
    # Where the model already has a real stream, the water is part of a
    # through-channel, not a harbour, so rule 2 doesn't apply there.
    spring_model = np.zeros((g.rows, g.cols))
    for k in ("M2", "S2"):
        amp, _ = ellipse(per, names.index(k))
        spring_model += np.nan_to_num(g.bilinear(amp[..., None], meta)[..., 0])
    from scipy.ndimage import minimum_filter
    model_open = minimum_filter((~np.isnan(z0)).astype(np.uint8), size=3,
                                mode="constant", cval=1).astype(bool)
    sea = model_open.ravel()[g.model_cell] | \
        (g.model_wet & (spring_model >= THROUGH_FLOW))
    ratio, direction, seed, _ = harbour_flow(g, flats, width_share, sea)

    # Keep whichever rule gives the stronger spring stream: in harbours the
    # filling and emptying wins, in through-channels the model's own flow.
    spring_model *= scale
    speed = {c["name"]: math.radians(c["speed"]) / 3600
             for c in meta["constituents"]}
    rise = np.zeros(z0.shape)  # spring rate of rise, m/s, per model square
    for k in ("M2", "S2"):
        rise += per[..., names.index(k), 0] * speed[k]
    rise = np.nan_to_num(rise).ravel()
    spring_harbour = np.where(seed >= 0, ratio * rise[np.maximum(seed, 0)], 0)
    ratio = np.where(spring_harbour > spring_model, ratio, 0)

    code = np.clip(np.rint(np.log2(np.maximum(scale, 1e-6)) * 32 + 128),
                   1, 255).astype(int)
    scaled = bytearray()
    harb = bytearray()
    ns = nh = 0
    prev_s = prev_h = -1
    for i in range(g.rows * g.cols):
        r, c = divmod(i, g.cols)
        if ratio[r, c] > 0:
            _varint(i - prev_h, harb)
            prev_h = i
            harb += struct.pack("<e", min(ratio[r, c], 60000.0))
            harb.append(int(round(direction[r, c] / (2 * math.pi) * 256)) % 256)
            _varint(int(seed[r, c]), harb)
            nh += 1
        elif g.water[r, c] and abs(code[r, c] - 128) > 1:
            _varint(i - prev_s, scaled)
            prev_s = i
            scaled.append(code[r, c])
            ns += 1
    meta["detail"] = {
        "builder": BUILDER,
        "west": g.w, "south": g.s, "east": g.e, "north": g.n,
        "cols": g.cols, "rows": g.rows, "scaled": ns, "harbour": nh,
    }
    m = json.dumps(meta).encode()
    old_n, = struct.unpack_from("<I", tides, 8)
    out = b"SFTIDE01" + struct.pack("<I", len(m)) + m \
        + tides[12 + old_n:end] + bytes(scaled) + bytes(harb)
    if verbose:
        print(f"narrow streams: {ns} squares scaled, {nh} harbour squares, "
              f"{(len(scaled) + len(harb)) // 1024} KB")
        check(out)
    return out


# ------------------------------------------------------------- checking

def spring_rates(tides):
    """For each reference place: (model-only, with detail) peak stream in
    knots over a month of tides (June 2026), so at ordinary springs."""
    meta, end, z0, per = read_tides(tides)
    names = [c["name"] for c in meta["constituents"]]
    speeds = np.radians([c["speed"] for c in meta["constituents"]])
    nc = len(names)
    nodes = np.frombuffer(tides, "<f4", meta["nodeMonths"] * nc * 2,
                          12 + struct.unpack_from("<I", tides, 8)[0]) \
        .reshape(-1, nc, 2)
    month = (2026 - 2025) * 12 + 5
    f, vu = nodes[month, :, 0], np.radians(nodes[month, :, 1])
    hours = np.arange(0, 30 * 24, 0.1)  # June 2026
    ang = vu[None, :] + speeds[None, :] * hours[:, None]
    F = f[None, :]
    det = meta.get("detail")
    recs = {}
    if det:
        p = end
        b = tides

        def varint():
            nonlocal p
            v = s = 0
            while True:
                x = b[p]
                p += 1
                v |= (x & 0x7F) << s
                s += 7
                if x < 0x80:
                    return v
        i = -1
        for _ in range(det["scaled"]):
            i += varint()
            recs[i] = ("s", 2 ** ((b[p] - 128) / 32))
            p += 1
        i = -1
        for _ in range(det["harbour"]):
            i += varint()
            ratio, = struct.unpack_from("<e", b, p)
            d = b[p + 2] * 2 * math.pi / 256
            p += 3
            recs[i] = ("h", ratio, d, varint())

    def model_vel(lat, lon):
        x = (lon - meta["west"]) / (meta["east"] - meta["west"]) * meta["cols"] - .5
        y = (lat - meta["south"]) / (meta["north"] - meta["south"]) * meta["rows"] - .5
        c0, r0 = math.floor(x), math.floor(y)
        fx, fy = x - c0, y - r0
        e = n_ = tot = 0
        for dr, dc, w in ((0, 0, (1 - fx) * (1 - fy)), (0, 1, fx * (1 - fy)),
                          (1, 0, (1 - fx) * fy), (1, 1, fx * fy)):
            r = min(max(r0 + dr, 0), meta["rows"] - 1)
            c = min(max(c0 + dc, 0), meta["cols"] - 1)
            k = per[r, c]
            if np.isnan(k[0, 0]) or w <= 0:
                continue
            e = e + w * (F * k[:, 2] * np.cos(ang - np.radians(k[:, 3]))).sum(1)
            n_ = n_ + w * (F * k[:, 4] * np.cos(ang - np.radians(k[:, 5]))).sum(1)
            tot += w
        if tot == 0:
            return None
        return e / tot, n_ / tot

    out = {}
    for name, ((lat, lon), _) in REFERENCE.items():
        # Only places inside this area (the reference list is the Solent's).
        if not (meta["west"] <= lon <= meta["east"]
                and meta["south"] <= lat <= meta["north"]):
            continue
        mv = model_vel(lat, lon)
        before = 0.0 if mv is None else float(np.hypot(*mv).max() * KNOTS)
        after = before
        ebb = flood = None
        if det:
            # The strongest stream within a square or so of the spot, as
            # published rates are for the strongest part of the channel.
            r0 = int((lat - det["south"]) / (det["north"] - det["south"]) * det["rows"])
            c0 = int((lon - det["west"]) / (det["east"] - det["west"]) * det["cols"])
            after = 0.0
            for r in range(r0 - 1, r0 + 2):
                for c in range(c0 - 1, c0 + 2):
                    rec = recs.get(r * det["cols"] + c)
                    if rec is None:
                        continue
                    if rec[0] == "s":
                        after = max(after, before * rec[1])
                        continue
                    _, ratio, d, cell = rec
                    k = per[cell // meta["cols"], cell % meta["cols"]]
                    dh = (F * k[:, 0] * speeds / 3600
                          * -np.sin(ang - np.radians(k[:, 1]))).sum(1)
                    sp = ratio * dh * KNOTS
                    if sp.max() > (flood or 0) or -sp.min() > (ebb or 0):
                        flood, ebb = float(sp.max()), float(-sp.min())
                    after = max(after, flood, ebb)
            if after == 0.0:
                after = before
        out[name] = (before, after, flood, ebb)
    return out


def check(tides):
    rates = spring_rates(tides)
    if not rates:
        return
    print(f"{'spring rates (knots)':24}{'model':>7}{'now':>7}   published")
    for name, (b, a, fl, eb) in rates.items():
        extra = f"  (flood {fl:.1f}, ebb {eb:.1f})" if fl is not None else ""
        print(f"{name:24}{b:7.1f}{a:7.1f}   {REFERENCE[name][1]}{extra}")


def main():
    pack = gzip.open(sys.argv[1]).read()
    n, = struct.unpack_from("<I", pack, 8)
    m = json.loads(pack[12:12 + n])
    p = 12 + n
    sec = {}
    for s in m["sections"]:
        sec[s["kind"]] = pack[p:p + s["bytes"]]
        p += s["bytes"]
    tmp = os.path.join(os.environ.get("TMPDIR", "/tmp"), "sf_chart.tmp")
    with open(tmp, "wb") as f:
        f.write(sec["chart"])
    out = add_detail(sec["tides"], check_pack.read(tmp), sec["map"])
    if len(sys.argv) > 2:
        with open(sys.argv[2], "wb") as f:
            f.write(out)


if __name__ == "__main__":
    main()
