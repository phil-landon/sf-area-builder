"""Finer surveys from outside the US, for harbour_depths.py.

Plain English: harbour_grids.json lists files of depths that countries give
away: the Dutch waterways, the coasts of New Zealand and two states of
Australia, and the fine grids in EMODnet's European library. This reads the part of each file a
pack needs, as metres below the lowest tide.

What each file says it is measured from is in the list ("drop"):
  0        the lowest astronomical tide already: nothing to take off;
  a number metres to take off, for water behind locks and dams;
  "tide"   about mean sea level: the low-water drop here is taken off (the
           tide constants say how much), and "extra" more where the
           country's height datum is above mean sea level.

A square counts as measured only when the whole of it has survey values
(DENSE in an EMODnet grid, which says how many values each square had).
"""

import concurrent.futures
import io
import json
import math
import os
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "chart_pack"))

import depth_sources  # noqa: E402

LIST = os.path.join(HERE, "harbour_grids.json")
FILLED_STEP = 32    # at most this small a copy says where a file has data
PACKAGES = 4        # French packages fetched at a time
# Sources whose water is water even where the land's outline has land: the
# Dutch one is measured from boats only, and on the coast of New South Wales no
# dry ground is lower than the lowest tide (the outline has all of Sydney
# Harbour as land).
WATER_ANYWHERE = {"rws", "nsw"}
COLUMNS = 13        # in a line of an EMODnet grid
FLAT_RUN = 6        # squares alike in a line that chance doesn't make
FLAT_NEAR = 3       # squares dropped round a filled-in area ("flat" files)
DENSE = 1 / 50      # survey values to a square metre, to call it measured

SOURCES = {
    "emodnet_hr": depth_sources.DepthSource(
        key="emodnet_hr",
        name="EMODnet Bathymetry high resolution grids",
        credit=("Harbour depths: EMODnet Bathymetry Consortium, high "
                "resolution coastal grids."),
        licence="CC BY 4.0",
        url="https://emodnet.ec.europa.eu/en/bathymetry",
        resolution_m=10,
        year=2025,
        datum="Lowest astronomical tide",
        description=("Detailed surveys shared by European countries, in "
                     "squares of 4 to 29 m."),
    ),
    "rws": depth_sources.DepthSource(
        key="rws",
        name="Rijkswaterstaat bed heights of the Dutch waterways",
        credit="Harbour depths: Rijkswaterstaat (Netherlands).",
        licence="CC0 1.0 (public domain)",
        url="https://rijkswaterstaatdata.nl/",
        resolution_m=10,
        year=2026,
        datum="NAP (near mean sea level) or lowest astronomical tide, less "
              "the low water here",
        description=("The latest measured depths of the channels the Dutch "
                     "state looks after, in squares of 1 m."),
    ),
    "shom": depth_sources.DepthSource(
        key="shom",
        name="Shom and IGN Litto3D",
        credit=("Harbour depths in France: Shom and IGN, Litto3D and "
                "coastal surveys, resampled to squares of about 10 m "
                "keeping the shallowest value."),
        licence="Licence Ouverte 2.0",
        url="https://diffusion.shom.fr/",
        resolution_m=10,
        year=2025,
        datum=("The French height datum (near mean sea level), less the "
               "low-tide drop here"),
        description=("The French coast and sea floor together, measured by "
                     "laser from the air and by survey boats, from grids of "
                     "1 m."),
    ),
    "linz": depth_sources.DepthSource(
        key="linz",
        name="New Zealand Coastal LiDAR",
        credit=("Harbour depths: Toitū Te Whenua Land Information New "
                "Zealand, New Zealand Coastal LiDAR 1m DEM, resampled to "
                "squares of about 10 m keeping the shallowest value."),
        licence="CC BY 4.0",
        url="https://registry.opendata.aws/nz-coastal/",
        resolution_m=10,
        year=2026,
        datum="NZVD2016 (near mean sea level), less the low-tide drop here",
        description=("The sea floor to about 25 m deep, measured by laser "
                     "from the air, in squares of 1 m."),
    ),
    "nsw": depth_sources.DepthSource(
        key="nsw",
        name="NSW Marine LiDAR Topo-Bathy 2018",
        credit=("Harbour depths: © State Government of NSW and NSW "
                "Department of Climate Change, Energy, the Environment and "
                "Water 2019, NSW Marine LiDAR Topo-Bathy 2018, resampled to "
                "squares of about 10 m keeping the shallowest value."),
        licence="CC BY 4.0",
        url="https://datasets.seed.nsw.gov.au/dataset/"
            "marine-lidar-topo-bathy-2018",
        resolution_m=10,
        year=2018,
        datum="AHD (near mean sea level), less the low-tide drop here",
        description=("The coast of New South Wales and its "
                     "harbours, by laser from the air in 2018, in squares of 5 "
                     "m. Inside murky harbours it can't all have been seen, "
                     "and the file doesn't say where, so all of it counts "
                     "as estimated."),
    ),
    "vcdem": depth_sources.DepthSource(
        key="vcdem",
        name="Victorian Coastal Digital Elevation Model 2021",
        credit=("Harbour depths: State of Victoria (Department of Energy, "
                "Environment and Climate Action), Victorian Coastal Digital "
                "Elevation Model 2021, resampled keeping the shallowest "
                "value."),
        licence="CC BY 4.0",
        url="https://discover.data.vic.gov.au/dataset/victorian-coastal-"
            "digital-elevation-model-2021-vcdem-10m",
        resolution_m=10,
        year=2021,
        datum="AHD (near mean sea level), less the low-tide drop here",
        description=("Over 150 surveys of Victoria's coast joined into one "
                     "grid of 10 m, with the gaps between them filled in, so "
                     "all of it counts as estimated."),
    ),
}


def grids(path=LIST):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def touching(bounds, items=None):
    """The listed files whose box overlaps [bounds]."""
    w, s, e, n = bounds
    return [i for i in (grids() if items is None else items)
            if i["bounds"][0] < e and i["bounds"][2] > w
            and i["bounds"][1] < n and i["bounds"][3] > s]


class WebFile(io.RawIOBase):
    """A file on a web server, read a part at a time."""

    def __init__(self, url, size=None):
        self.url, self.at, self.size = url, 0, size
        if size is not None:
            return
        with self._open(urllib.request.Request(url, method="HEAD")) as r:
            self.size = int(r.headers["Content-Length"])

    @staticmethod
    def _open(request, tries=5):
        for n in range(tries):
            try:
                return urllib.request.urlopen(request, timeout=90)
            except OSError as ex:
                if n == tries - 1 or getattr(ex, "code", 0) == 404:
                    raise
                time.sleep(2 ** n)

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.at

    def seek(self, offset, whence=0):
        self.at = offset + (0, self.at, self.size)[whence]
        return self.at

    def readinto(self, b):
        n = min(len(b), self.size - self.at)
        if n <= 0:
            return 0
        with self._open(urllib.request.Request(self.url, headers={
                "Range": f"bytes={self.at}-{self.at + n - 1}"})) as r:
            if r.status != 206:
                raise OSError(f"{self.url}: the server sent the whole file")
            got = r.read()
        b[:len(got)] = got
        self.at += len(got)
        return len(got)


def lay(depth, sure, transform, crs, to, shape, to_crs):
    """[depth] (metres down, NaN for none) and [sure] (1 where measured) on
    another grid, north row first: the shallowest depth in each square, and
    whether all of it was measured."""
    from rasterio.enums import Resampling
    from rasterio.warp import reproject

    def onto(values, how, fill):
        out = np.full(shape, fill, "float32")
        reproject(values.astype("float32"), out, src_transform=transform,
                  src_crs=crs, src_nodata=np.nan, dst_transform=to,
                  dst_crs=to_crs, dst_nodata=np.nan, resampling=how)
        return out
    d = onto(depth, Resampling.min, np.nan)
    share = onto(np.where(np.isfinite(depth), sure, 0.0),
                 Resampling.average, np.nan)
    return d, np.isfinite(d) & (np.nan_to_num(share) >= 0.999)


def web_env():
    """Settings for reading GeoTIFFs over the web."""
    import rasterio
    return rasterio.Env(GDAL_HTTP_MAX_RETRY=4, GDAL_HTTP_RETRY_DELAY=2,
                        GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR")


def patiently(what, tries=4):
    """Runs [what], trying again when a server stumbles."""
    from rasterio.errors import RasterioError
    for n in range(tries):
        try:
            return what()
        except (RasterioError, OSError):
            if n == tries - 1:
                raise
            time.sleep(2 ** n)


def open_tif(url):
    import rasterio
    with web_env():
        return patiently(lambda: rasterio.open(
            "/vsicurl/" + url if url.startswith("http") else url))


class TifGrid:
    """A GeoTIFF of heights or depths, read over the web."""

    year = None     # when the file itself says when it was surveyed

    def __init__(self, item):
        self.item, self.src = item, open_tif(item["url"])

    def filled(self, boxes, crs):
        """The keys of [boxes] ({key: bounds}) the file may have depths in,
        from one of its own small copies: most of these files are mostly
        empty, and each empty read costs a trip to the server."""
        from rasterio.warp import transform_bounds
        src = self.src
        small = [f for f in src.overviews(1) if f <= FILLED_STEP]
        if not small or not boxes:
            return list(boxes)
        step = small[-1]
        high, wide = math.ceil(src.height / step), math.ceil(src.width / step)
        with web_env():
            a = patiently(lambda: src.read(1, out_shape=(high, wide),
                                           masked=True))
        there = ~np.ma.getmaskarray(a) & (np.abs(a.data) <= 12000)
        out = []
        for key, box in boxes.items():
            x0, y1, x1, y0 = transform_bounds(crs, src.crs, *box)
            c0, r0 = ~src.transform * (x0, y0)
            c1, r1 = ~src.transform * (x1, y1)
            # A little wider, for channels the small copy has thinned.
            if there[max(0, int(r0 / step) - 3):max(0, int(r1 / step) + 4),
                     max(0, int(c0 / step) - 3):max(0, int(c1 / step) + 4)
                     ].any():
                out.append(key)
        return out

    def onto(self, to, shape, crs, box):
        """(depth, measured) on the grid [to], [shape], or None where the
        file has nothing there. [box] is that grid's bounds."""
        from rasterio.warp import transform_bounds
        from rasterio.windows import Window
        from rasterio.windows import from_bounds as window
        src = self.src
        w = window(*transform_bounds(crs, src.crs, *box), src.transform)
        x0, y0 = max(0, math.floor(w.col_off) - 2), \
            max(0, math.floor(w.row_off) - 2)
        x1 = min(src.width, math.ceil(w.col_off + w.width) + 2)
        y1 = min(src.height, math.ceil(w.row_off + w.height) + 2)
        if x0 >= x1 or y0 >= y1:
            return None
        win = Window(x0, y0, x1 - x0, y1 - y0)
        a, sure = self.pixels(win)
        if not np.isfinite(a).any():
            return None
        return lay(a, sure, src.window_transform(win), src.crs, to, shape,
                   crs)

    def pixels(self, win):
        """(depth, 1 where measured) of a window of the file."""
        with web_env():
            a = patiently(lambda: self.src.read(1, window=win, masked=True)
                          .astype("float32"))
        a = np.ma.filled(a, np.nan)
        a[np.abs(a) > 12000] = np.nan
        sure = self.item.get("measured") is not False
        return a * self.item["sign"], np.full(a.shape, float(sure))


def flat(a):
    """Where [a] was filled in with one value, and the squares close by,
    which only slope between that value and the bank: a square exactly like
    its four neighbours, or in a line of FLAT_RUN alike. (Two or three alike
    side by side happen by chance on a level bed.)"""
    down, across = a[1:] == a[:-1], a[:, 1:] == a[:, :-1]
    out = np.zeros(a.shape, bool)
    out[1:-1, 1:-1] = down[1:, 1:-1] & down[:-1, 1:-1] \
        & across[1:-1, 1:] & across[1:-1, :-1]
    for same, line in ((down, out), (across.T, out.T)):
        steps = FLAT_RUN - 1
        if len(same) < steps:
            continue
        run = np.all([same[n:len(same) - steps + 1 + n]
                      for n in range(steps)], axis=0)
        for n in range(FLAT_RUN):
            line[n:n + len(run)] |= run
    for _ in range(FLAT_NEAR):
        grown = out.copy()
        grown[1:] |= out[:-1]
        grown[:-1] |= out[1:]
        grown[:, 1:] |= out[:, :-1]
        grown[:, :-1] |= out[:, 1:]
        out = grown
    return out


class FlatTifGrid(TifGrid):
    """A GeoTIFF whose gaps were filled in with one value each ("flat"),
    which are left out: some are far deeper than the real water."""

    def pixels(self, win):
        from rasterio.windows import Window
        more = FLAT_NEAR + FLAT_RUN
        x0, y0 = max(0, win.col_off - more), max(0, win.row_off - more)
        x1 = min(self.src.width, win.col_off + win.width + more)
        y1 = min(self.src.height, win.row_off + win.height + more)
        a, sure = super().pixels(Window(x0, y0, x1 - x0, y1 - y0))
        a[flat(a)] = np.nan
        cut = np.s_[win.row_off - y0:win.row_off - y0 + win.height,
                    win.col_off - x0:win.col_off - x0 + win.width]
        return a[cut], sure[cut]


class EmoGrid:
    """One of EMODnet's fine grids: a text file inside a zip file, a line to
    each square: longitude; latitude; least and greatest depth (in either
    order); mean depth; spread; how many survey values; 1 where filled in
    from its neighbours. Depths are positive down (unless the list says "sign":
    -1, for the few that hold heights), and all but the place and
    the mean may be blank. (The netCDF copy beside it has neither the least
    depth nor the count, and some store heights where others store depths.)

    [bounds], when given, keeps only the squares inside it; [most], when
    given, stops after about that many lines."""

    crs = "EPSG:4326"

    def __init__(self, item, bounds=None, most=None):
        import pyarrow.csv
        from rasterio.transform import Affine
        self.item = item
        step = self.step = 1 / 60 / item["squares"]
        enough = max(1, (1852 / item["squares"]) ** 2 * DENSE)
        url = item["url"]
        z = zipfile.ZipFile(
            io.BufferedReader(WebFile(url), 4 << 20)
            if url.startswith("http") else url)
        names = [str(n) for n in range(COLUMNS)]
        wanted = [names[n] for n in (0, 1, 2, 3, 4, 6, 7)]
        parts = []
        with z.open(item["member"]) as f:
            for batch in pyarrow.csv.open_csv(
                    f, pyarrow.csv.ReadOptions(column_names=names,
                                               block_size=16 << 20),
                    pyarrow.csv.ParseOptions(delimiter=";"),
                    pyarrow.csv.ConvertOptions(
                        include_columns=wanted,
                        column_types={n: "float64" for n in wanted},
                        null_values=[""])):
                lon, lat, one, other, mean, count, filled = (
                    c.to_numpy(zero_copy_only=False) for c in batch.columns)
                keep = np.isfinite(mean)
                if bounds is not None:
                    keep &= (lon > bounds[0] - step) \
                        & (lon < bounds[2] + step) \
                        & (lat > bounds[1] - step) & (lat < bounds[3] + step)
                if not keep.any():
                    continue
                if item.get("sign") == -1:
                    one, other, mean = -one, -other, -mean
                if not parts:
                    west, north = lon[keep][0], lat[keep][0]
                # Kept small: some of these have tens of millions of lines.
                parts.append((
                    np.round((lon[keep] - west) / step).astype("int32"),
                    np.round((north - lat[keep]) / step).astype("int32"),
                    np.fmin(np.fmin(one, other), mean)[keep]
                    .astype("float32"),
                    ((np.nan_to_num(count) >= enough)
                     & ~(np.nan_to_num(filled) > 0))[keep]))
                if most and sum(len(q[0]) for q in parts) >= most:
                    break
        self.depth = None
        if not parts:
            return
        x, y, depth, sure = (np.concatenate([p[n] for p in parts])
                             for n in range(4))
        del parts
        west, north = west + x.min() * step, north - y.min() * step
        x -= x.min()
        y -= y.min()
        shape = y.max() + 1, x.max() + 1
        self.depth = np.full(shape, np.nan, "float32")
        self.depth[y, x] = depth
        self.sure = np.zeros(shape, bool)
        if item.get("measured") is not False:
            self.sure[y, x] = sure
        self.transform = Affine(step, 0, west - step / 2,
                                0, -step, north + step / 2)

    def filled(self, boxes, crs):
        return list(boxes)      # in memory, so an empty read costs nothing

    def onto(self, to, shape, crs, box):
        if self.depth is None:
            return None
        from rasterio.warp import transform_bounds
        if self.crs != crs:
            box = transform_bounds(crs, self.crs, *box)
        high, wide = self.depth.shape
        c0, r0 = ~self.transform * (box[0], box[3])
        c1, r1 = ~self.transform * (box[2], box[1])
        c0, r0 = max(0, int(c0) - 2), max(0, int(r0) - 2)
        c1, r1 = min(wide, int(c1) + 3), min(high, int(r1) + 3)
        if c0 >= c1 or r0 >= r1:
            return None
        a = self.depth[r0:r1, c0:c1]
        if not np.isfinite(a).any():
            return None
        return lay(a, self.sure[r0:r1, c0:c1],
                   self.transform * self.transform.translation(c0, r0),
                   self.crs, to, shape, crs)


class XyzGrid(EmoGrid):
    """A text file of heights inside a zip file, a line to each square:
    east, north, height, in metres of the map grid "epsg"; "step" metres to a
    square."""

    def __init__(self, item, bounds=None):
        import pyarrow.csv
        from rasterio.transform import Affine
        from rasterio.warp import transform_bounds
        self.item, self.crs, self.depth = item, item["epsg"], None
        step = item["step"]
        url = item["url"]
        z = zipfile.ZipFile(
            io.BufferedReader(WebFile(url), 4 << 20)
            if url.startswith("http") else url)
        names = ["x", "y", "z"]
        # Some of the files have commas between the numbers, some spaces.
        with z.open(item["member"]) as f:
            between = "," if b"," in f.readline() else " "
        with z.open(item["member"]) as f:
            table = pyarrow.csv.read_csv(
                f, pyarrow.csv.ReadOptions(column_names=names),
                pyarrow.csv.ParseOptions(delimiter=between),
                convert_options=pyarrow.csv.ConvertOptions(
                    column_types={n: "float64" for n in names}))
        x, y, h = (table[n].to_numpy() for n in names)
        keep = np.isfinite(h) & (np.abs(h) <= 12000)
        if bounds is not None:
            w, s, e, n = transform_bounds("EPSG:4326", self.crs, *bounds)
            keep &= (x > w - step) & (x < e + step) \
                & (y > s - step) & (y < n + step)
        if not keep.any():
            return
        x, y, h = x[keep], y[keep], h[keep]
        west, north = x.min(), y.max()
        col = np.round((x - west) / step).astype("int64")
        row = np.round((north - y) / step).astype("int64")
        self.depth = np.full((row.max() + 1, col.max() + 1), np.nan,
                             "float32")
        self.depth[row, col] = -h
        self.sure = np.isfinite(self.depth) \
            & (item.get("measured") is not False)
        self.transform = Affine(step, 0, west - step / 2,
                                0, -step, north + step / 2)


class NoGrid:
    """A file with nothing in it."""

    def filled(self, boxes, crs):
        return []


class PackageGrid(TifGrid):
    """The small copy of a French package (litto3d.py)."""

    def __init__(self, item, path):
        import rasterio
        self.item, self.src = item, rasterio.open(path)
        self.year = int(self.src.tags().get("SURVEYED", 0)) or None

    def pixels(self, win):
        a, sure = self.src.read(window=win).astype("float32")
        a[a == self.src.nodata] = np.nan
        return a / 100, sure


def open_grid(item, bounds=None):
    """The reader for a line of the list; [bounds] is all that is wanted."""
    if "crs" in item:
        import litto3d
        try:
            path = litto3d.local_copy(item)
        except urllib.error.HTTPError as ex:
            if ex.code != 404:
                raise
            # Listed by its owner but not there to download.
            print(f"::warning::harbours: {item['id']} is missing")
            return NoGrid()
        return PackageGrid(item, path) if os.path.getsize(path) else NoGrid()
    if "epsg" in item:
        return XyzGrid(item, bounds)
    if "member" in item:
        return EmoGrid(item, bounds)
    return FlatTifGrid(item) if item.get("flat") else TifGrid(item)


class GridReader:
    """Reads one source's listed files onto a section's tiles, with the low
    water already taken off. [drop] is harbour_depths.drop_finder's
    function."""

    def __init__(self, items, drop):
        self.items, self.drop = items, drop

    def read(self, wanted, surveys, west, south, dlon, dlat, tile):
        from rasterio.transform import from_bounds
        out = {}
        packages = [i for i in self.items if "crs" in i]
        with concurrent.futures.ThreadPoolExecutor(PACKAGES) as pool:
            # Several at a time; from here on they are on this machine.
            list(pool.map(open_grid, packages))
        for item in self.items:
            b, boxes = item["bounds"], {}
            for key in wanted:
                w, s = west + key[0] * tile * dlon, \
                    south + key[1] * tile * dlat
                box = (w, s, w + tile * dlon, s + tile * dlat)
                if box[0] < b[2] and box[2] > b[0] and box[1] < b[3] \
                        and box[3] > b[1]:
                    boxes[key] = box
            # A GeoTIFF is read by several threads, each with its own copy
            # open; an EMODnet grid is in memory.
            if not boxes:
                continue
            own = threading.local()
            every = list(boxes.values())
            first = open_grid(item, (
                min(q[0] for q in every), min(q[1] for q in every),
                max(q[2] for q in every), max(q[3] for q in every)))

            def one(key):
                if not hasattr(own, "grid"):
                    own.grid = first if "member" in item \
                        else open_grid(item)
                box = boxes[key]
                return key, own.grid.onto(
                    from_bounds(*box, tile, tile), (tile, tile), "EPSG:4326",
                    box)
            with concurrent.futures.ThreadPoolExecutor(
                    4 if "member" in item else 12) as pool:
                got = list(pool.map(one, first.filled(
                    boxes, "EPSG:4326")))
            year = getattr(first, "year", None) or item.get("year")
            for key, laid in got:
                if laid is None or not np.isfinite(laid[0]).any():
                    continue
                # South row first from here on.
                d, sure = laid[0][::-1], laid[1][::-1]
                box, take = boxes[key], item["drop"]
                if take == "tide":
                    take = self.drop((box[0] + box[2]) / 2,
                                     (box[1] + box[3]) / 2)
                d = d - take - item.get("extra", 0.0)
                n = np.zeros(d.shape, "uint16")
                for yes in (True, False):
                    here = np.isfinite(d) & (sure == yes)
                    if here.any():
                        n[here] = surveys(yes, year,
                                          item.get("by"))
                out.setdefault(key, []).append((d, n))
        return out
