"""Build the tide constants for an area pack: tide heights and tidal streams.

Plain English: the tide is the sum of a few dozen regular waves, each
caused by the Moon and Sun moving in a known way (the "constituents": M2,
the main twice-a-day lunar tide, S2 the solar one, and so on). Each wave has
its own size and timing at each place. If we know those two numbers for
each wave at each place (the "harmonic constants"), the phone can add the
waves up for any date, years ahead, with no signal. That is how official
tide tables are made too.

Where the numbers come from: an ocean model gives the sea level and the
current every hour, tides included. We download one year of it for the
area and, for every square, find the size and timing of each wave that best
fit that year (a least-squares fit, the standard "harmonic analysis").
Weather (surges, wind-driven currents) averages out over a year. Which
model depends on where the area is (tide_sources.py): the Copernicus
North West Shelf model (Met Office, 1.5 km) around the UK and the Channel,
the Iberia-Biscay-Ireland model (2.5 km) further south, and the global
FES2014 tide (9 km) everywhere else.

Heights are given above the lowest astronomical tide (LAT): the lowest
level the tide alone reaches in a full 18.6-year cycle, worked out here by
predicting 19 years for every square. Charted depths (EMODnet) are also
above LAT, so depth now = charted depth + tide height.

The Copernicus licence allows free use, including commercial use, with
credit: "Generated using E.U. Copernicus Marine Service Information".
Downloading needs a free Copernicus Marine account, given to this script by
the environment variables COPERNICUSMARINE_SERVICE_USERNAME and
COPERNICUSMARINE_SERVICE_PASSWORD (GitHub repo secrets in the Actions job).

Output format (.sftide version 1, little-endian):
  magic  "SFTIDE01"
  uint32 n, then n bytes of UTF-8 JSON:
         {area, built, builder, areaKey, tideSource, resolutionMetres,
          source, credit, from, to,
          west, south, east, north, cols, rows,      the grid of squares
          constituents: [{name, speed}],             speed in degrees/hour
          nodeStart: "YYYY-MM", nodeMonths}
  node table: for each month from nodeStart, for each constituent:
         float32 f (amplitude factor), float32 vu (degrees): the
         astronomical argument plus nodal correction at 00:00 UTC on the
         1st of that month. At a time t in that month the wave's angle is
         vu + speed * hours since the 1st - g.
  then for each square, south row first, west to east:
         uint8 1 if the square is sea (0: land, nothing follows)
         float32 z0: mean sea level above LAT, metres
         for each constituent: float16 x 6: height amplitude (m), height
           phase g (deg), east current amplitude (m/s), east phase (deg),
           north current amplitude (m/s), north phase (deg)
  Value at time t = z0 (heights only) + sum over constituents of
         f * A * cos(vu + speed * dt - g).
  The area pack builder then appends a finer grid of streams for narrow
  channels and harbours (meta "detail"); narrow_streams.py describes it.

Usage: python3 build_tides.py OUT.sftide [--area n50w002] [--if-stale]
           [--source nws|ibi|global]
       python3 build_tides.py OUT.sftide --from-netcdf ssh.nc cur.nc
--if-stale skips the build when OUT exists and was made by this version of
the builder for the same area and source. --from-netcdf analyses files
already downloaded (for testing). --source overrides the automatic choice.
Areas with tides="none" in areas.py get no constants (the script says so).
Needs: pip install copernicusmarine utide xarray netCDF4 numpy
"""

import argparse
import datetime
import json
import os
import struct
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "area_pack"))
from areas import AREAS, tide_source  # noqa: E402
from tide_sources import TIDE_SOURCES  # noqa: E402

BUILDER = "tides-1"

# One year of hourly data resolves these. Chosen for the English Channel,
# where the shallow-water waves (M4, MS4, M6...) make the Solent's double
# high waters and long stands.
CONSTITUENTS = [
    "SSA", "MM", "MSF", "MF",
    "Q1", "O1", "P1", "K1", "J1", "OO1",
    "2N2", "MU2", "N2", "NU2", "M2", "LDA2", "L2", "S2", "K2", "2SM2",
    "MO3", "M3", "MK3", "SK3",
    "MN4", "M4", "MS4", "MK4", "S4",
    "2MN6", "M6", "2MS6", "2MK6", "2SM6",
    "3MS8", "M8",
]

NODE_START = (2025, 1)
NODE_MONTHS = 12 * 26  # 2025 to 2050
GREGORIAN_EPOCH = 719163  # utide day numbers = unix days + this


# ------------------------------------------------------------------ astronomy

def _lind(names):
    from utide._ut_constants import ut_constants
    all_names = [str(n).strip() for n in ut_constants.const.name]
    return np.array([all_names.index(n) for n in names])


def _days(times):
    """numpy datetime64 -> utide day numbers."""
    t = np.asarray(times).astype("datetime64[s]").astype("int64") / 86400.0
    return t + GREGORIAN_EPOCH


def speeds(names):
    """Speed of each constituent in degrees per hour."""
    from utide._ut_constants import ut_constants
    return ut_constants.const.freq[_lind(names)] * 360.0


def fuv(times, names, lat):
    """Nodal factor f, and astronomical argument + nodal phase (degrees),
    at each time, for each constituent: arrays (nt, nc)."""
    from utide.harmonics import FUV
    t = _days(times)
    F, U, V = FUV(t, t[0], _lind(names), lat, [0, 0, 0, 0])
    return F, (U + V) * 360.0


def node_table(names, lat):
    y, m = NODE_START
    months = []
    for i in range(NODE_MONTHS):
        yy, mm = y + (m - 1 + i) // 12, (m - 1 + i) % 12 + 1
        months.append(np.datetime64(f"{yy:04d}-{mm:02d}-01T00:00"))
    F, VU = fuv(np.array(months), names, lat)
    return F, np.mod(VU, 360.0)


# ------------------------------------------------------------------ analysis

def analyse(times, values, names, lat):
    """Least-squares harmonic fit of [values] (nt, npoints) at hourly
    [times]. Returns (mean (npoints,), amplitude (nc, npoints),
    phase g in degrees (nc, npoints)). NaN columns give NaN."""
    F, VU = fuv(times, names, lat)
    ang = np.deg2rad(VU)
    # value = z0 + sum f*A*cos(VU - g) = z0 + sum (a f cos VU + b f sin VU)
    # with a = A cos g, b = A sin g.
    X = np.hstack([np.ones((len(times), 1)), F * np.cos(ang), F * np.sin(ang)])
    good = ~np.isnan(values).any(axis=0)
    coef = np.full((X.shape[1], values.shape[1]), np.nan)
    if good.any():
        coef[:, good] = np.linalg.lstsq(X, values[:, good], rcond=None)[0]
    nc = len(names)
    a, b = coef[1:1 + nc], coef[1 + nc:]
    return coef[0], np.hypot(a, b), np.mod(np.degrees(np.arctan2(b, a)), 360)


def predict(times, z0, amp, g, names, lat):
    """Values at [times] (nt,) for one or more points: (nt, npoints)."""
    F, VU = fuv(times, names, lat)
    out = np.zeros((len(times), np.atleast_1d(z0).size)) + z0
    for k in range(len(names)):
        out += F[:, k:k + 1] * amp[k] * np.cos(np.deg2rad(VU[:, k:k + 1] - g[k]))
    return out


def lowest_astronomical_tide(z0, amp, g, names, lat):
    """Lowest predicted level over 19 years (hourly), per point."""
    low = np.full(np.shape(z0), np.inf)
    start = np.datetime64("2025-01-01T00:00")
    for year in range(19):
        times = start + np.arange(year * 8766, (year + 1) * 8766) \
            .astype("timedelta64[h]")
        F, VU = fuv(times, names, lat)
        ang = np.deg2rad(VU)
        nc = len(names)
        # (nt, 2nc) @ (2nc, npoints)
        basis = np.hstack([F * np.cos(ang), F * np.sin(ang)])
        gr = np.deg2rad(g)
        coef = np.vstack([amp * np.cos(gr), amp * np.sin(gr)])
        coef = np.nan_to_num(coef)
        for i in range(0, len(times), 2000):
            low = np.minimum(low, (basis[i:i + 2000] @ coef).min(axis=0))
    return z0 + low


# ------------------------------------------------------------------ data

def download(area, source, start, end, workdir):
    """Downloads a year of the [source] model for [area]: (heights file,
    currents file), which may be the same file."""
    import copernicusmarine
    w, s, e, n = area["bounds"]
    # Pad by a square or two so squares on the edge still get their tide.
    pad = 2 * source.resolution_m / 111000
    w, s, e, n = w - pad, s - pad, e + pad, n + pad
    wanted = {}
    for dataset, names in ((source.height_dataset, source.height_vars),
                           (source.current_dataset, source.east_vars),
                           (source.current_dataset, source.north_vars)):
        wanted.setdefault(dataset, []).append(names[0])
    files = {}
    for i, (dataset, variables) in enumerate(wanted.items()):
        out = f"tide_{source.key}_{i}.nc"
        print("downloading", dataset, variables, start, "to", end, flush=True)
        copernicusmarine.subset(
            dataset_id=dataset,
            # The North West Shelf files are small enough to take whole;
            # elsewhere only the tide variables (the datasets hold more).
            variables=None if source.key == "nws" else variables,
            minimum_longitude=w, maximum_longitude=e,
            minimum_latitude=s, maximum_latitude=n,
            start_datetime=start, end_datetime=end,
            output_directory=workdir, output_filename=out,
            overwrite=True, disable_progress_bar=True,
        )
        files[dataset] = os.path.join(workdir, out)
    return files[source.height_dataset], files[source.current_dataset]


def _pick(ds, wanted):
    """The variable whose name or standard name matches one of [wanted]."""
    for want in wanted:
        for name, v in ds.data_vars.items():
            if name == want or v.attrs.get("standard_name") == want:
                return v
    raise KeyError(f"none of {wanted} in {list(ds.data_vars)}")


def read(ssh_path, cur_path, source):
    import xarray as xr
    ssh = xr.open_dataset(ssh_path)
    cur = xr.open_dataset(cur_path)
    print("ssh variables:", list(ssh.data_vars), "cur variables:",
          list(cur.data_vars))
    z = _pick(ssh, source.height_vars)
    u = _pick(cur, source.east_vars)
    v = _pick(cur, source.north_vars)

    def grid(a):
        a = a.squeeze(drop=True)  # drop a single depth level, if any
        a = a.sortby("latitude").sortby("longitude")
        return a.transpose("time", "latitude", "longitude")

    z, u, v = grid(z), grid(u), grid(v)
    times = z["time"].values
    u = u.sel(time=times, method="nearest")
    v = v.sel(time=times, method="nearest")
    lat = z["latitude"].values
    lon = z["longitude"].values
    return (times, lat, lon, z.values.astype("float64"),
            u.values.astype("float64"), v.values.astype("float64"))


# ------------------------------------------------------------------ writing

def averaging_gain(names, hours):
    """How much averaging over [hours] shrinks each wave (1 = not at all):
    the mean of a cosine over a window is sin(x)/x of the full wave, with
    x = half the window in radians of that wave."""
    if not hours:
        return np.ones(len(names))
    x = np.deg2rad(speeds(names)) * hours / 2
    return np.where(x > 0, np.sin(x) / np.where(x > 0, x, 1), 1.0)


def build(area_key, ssh_path, cur_path, source):
    area = AREAS[area_key]
    times, lat, lon, z, u, v = read(ssh_path, cur_path, source)
    nt, rows, cols = z.shape
    hours = (times[-1] - times[0]) / np.timedelta64(1, "h")
    print(f"{nt} hours ({hours / 24:.0f} days), grid {cols} x {rows}")
    if hours < 360 * 24:
        print("WARNING: less than a year of data; long-period waves and "
              "close pairs (S2/K2, K1/P1) will be poor.")
    mid_lat = float(np.mean(lat))
    names = CONSTITUENTS
    flat = lambda a: a.reshape(nt, rows * cols)  # noqa: E731
    z0, zA, zG = analyse(times, flat(z), names, mid_lat)
    _, uA, uG = analyse(times, flat(u), names, mid_lat)
    _, vA, vG = analyse(times, flat(v), names, mid_lat)
    if source.averaged_hours:
        # Hourly means: put back what the averaging took off quick waves.
        gain = averaging_gain(names, source.averaged_hours)[:, None]
        zA, uA, vA = zA / gain, uA / gain, vA / gain
        print(f"hourly means: wave sizes corrected (M2 x"
              f"{1 / gain[names.index('M2'), 0]:.3f}, M4 x"
              f"{1 / gain[names.index('M4'), 0]:.3f})")
    sea = ~np.isnan(z0) & ~np.isnan(uA[0]) & ~np.isnan(vA[0])
    print(f"sea squares: {sea.sum()} of {sea.size}")

    # How well the fit explains the data: the share of the variance left.
    fit = predict(times, z0[sea], zA[:, sea], zG[:, sea], names, mid_lat)
    resid = flat(z)[:, sea] - fit
    print(f"height fit: typical tide range {np.nanmean(2 * zA[names.index('M2'), sea]):.2f} m (M2), "
          f"unexplained {100 * np.nanvar(resid) / np.nanvar(flat(z)[:, sea]):.1f}% of variance "
          "(mostly weather surges)")

    lat_level = np.full(z0.shape, np.nan)
    lat_level[sea] = lowest_astronomical_tide(
        z0[sea], zA[:, sea], zG[:, sea], names, mid_lat)
    above_lat = z0 - lat_level  # mean level above LAT

    F, VU = node_table(names, mid_lat)
    dlat = (lat[-1] - lat[0]) / (rows - 1)
    dlon = (lon[-1] - lon[0]) / (cols - 1)
    meta = {
        "area": area["name"],
        "built": datetime.date.today().isoformat(),
        "builder": BUILDER,
        "areaKey": area_key,
        "tideSource": source.key,
        "resolutionMetres": source.resolution_m,
        "source": source.source,
        "credit": source.credit,
        "from": str(times[0])[:16],
        "to": str(times[-1])[:16],
        # Squares are centred on the model's points.
        "west": float(lon[0] - dlon / 2), "south": float(lat[0] - dlat / 2),
        "east": float(lon[-1] + dlon / 2), "north": float(lat[-1] + dlat / 2),
        "cols": int(cols), "rows": int(rows),
        "constituents": [{"name": nm, "speed": float(sp)}
                         for nm, sp in zip(names, speeds(names))],
        "nodeStart": f"{NODE_START[0]:04d}-{NODE_START[1]:02d}",
        "nodeMonths": NODE_MONTHS,
    }
    out = bytearray(b"SFTIDE01")
    m = json.dumps(meta).encode()
    out += struct.pack("<I", len(m)) + m
    nodes = np.empty((NODE_MONTHS, len(names), 2), dtype="<f4")
    nodes[:, :, 0], nodes[:, :, 1] = F, VU
    out += nodes.tobytes()
    per = np.stack([zA, zG, uA, uG, vA, vG], axis=-1)  # (nc, npoints, 6)
    for i in range(rows * cols):
        if not sea[i]:
            out += b"\x00"
            continue
        out += b"\x01" + struct.pack("<f", above_lat[i])
        out += per[:, i, :].astype("<f2").tobytes()
    print(f"tide constants: {len(out) // 1024} KB, {len(names)} waves; "
          f"mean level above LAT {np.nanmin(above_lat):.2f}-"
          f"{np.nanmax(above_lat):.2f} m")
    return bytes(out)


def stale(path, area_key, source_key):
    if not os.path.exists(path):
        return True
    b = open(path, "rb").read()
    if b[:8] != b"SFTIDE01":
        return True
    n, = struct.unpack_from("<I", b, 8)
    meta = json.loads(b[12:12 + n])
    # Constants made before there was a choice of source are North West
    # Shelf ones.
    return (meta.get("builder") != BUILDER or meta.get("areaKey") != area_key
            or meta.get("tideSource", "nws") != source_key)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--area", default="n50w002")
    ap.add_argument("--if-stale", action="store_true")
    ap.add_argument("--source", choices=sorted(TIDE_SOURCES))
    ap.add_argument("--from-netcdf", nargs=2, metavar=("SSH", "CUR"))
    ap.add_argument("--start", default="2025-01-01T00:00:00")
    ap.add_argument("--end", default="2025-12-31T23:00:00")
    ap.add_argument("--workdir", default=os.environ.get("RUNNER_TEMP", "/tmp"))
    a = ap.parse_args()
    key = a.source or tide_source(a.area)
    if key is None:
        print(f"{a.area}: no tides for this area (tides=\"none\" in "
              "areas.py), so no tide constants.")
        if os.path.exists(a.out):
            os.remove(a.out)
        return
    source = TIDE_SOURCES[key]
    print(f"{a.area}: tides from {source.name}")
    if a.if_stale and not stale(a.out, a.area, key):
        print("tide constants up to date:", a.out)
        return
    if a.from_netcdf:
        ssh, cur = a.from_netcdf
    else:
        if not os.environ.get("COPERNICUSMARINE_SERVICE_USERNAME"):
            print("::warning::No Copernicus Marine account set "
                  "(COPERNICUSMARINE_SERVICE_USERNAME), so no tide constants "
                  "were built.")
            return
        ssh, cur = download(AREAS[a.area], source, a.start, a.end, a.workdir)
    data = build(a.area, ssh, cur, source)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "wb") as f:
        f.write(data)
    print("wrote", a.out)


if __name__ == "__main__":
    main()
