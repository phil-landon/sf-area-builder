"""France's coast (Litto3D and the surveys beside it), for harbour_grids.py.

Plain English: France gives away its coast, land and sea floor together, in
packages of 5 km by 5 km. Each is one compressed file of up to 2.5 GB, but
almost all of that is the separate laser points. This reads only the parts
that hold the finished 1 m grids (some tens of MB), and turns them into one
small GeoTIFF of 5 m squares, kept in the bucket's build cache so each
package is only ever read once.

The small file has two bands: the depth below the country's height datum in
centimetres (the shallowest of the 25 squares of 1 m), and 1 where every one
of them is within NEAR_M of a point the survey really measured (the
package's own distance mask says; packages without one count as estimated).
"""

import io
import lzma
import os
import re
import struct
import tempfile

import numpy as np

SITE = "https://services.data.shom.fr/INSPIRE/telechargement/prepackageGroup"
SIDE_M = 5000       # of a package
CELL = 5            # metres of a square of the small file
NEAR_M = 3
EMPTY = -32768      # no depth
VERSION = 2         # of the small files; a new number makes them again
TAIL = 400_000      # bytes at the end of a package that hold its contents list


def package_url(group, name):
    return f"{SITE}/{group}/prepackage/{name}/file/{name}.7z"


class Package:
    """A .7z file read in parts: [read] is a function (first byte, how many)
    to bytes."""

    def __init__(self, read):
        import py7zr
        self.read = read
        start = read(0, 32)
        offset, size = struct.unpack("<QQ", start[12:28])
        first = max(32, 32 + offset - TAIL)
        # Only the contents list is looked at, so the rest can be a hole.
        with tempfile.TemporaryFile() as f:
            f.write(start)
            f.seek(first)
            f.write(read(first, 32 + offset + size - first))
            f.seek(0)
            with py7zr.SevenZipFile(f) as z:
                streams = z.header.main_streams
                files = [(i.filename, i.uncompressed) for i in z.files
                         if not i.is_directory and not i.emptystream]
        sizes = streams.packinfo.packsizes
        at, left = 32 + streams.packinfo.packpos, iter(files)
        self.blocks = []    # (first byte, bytes, coder, [(name, size)])
        counts = streams.substreamsinfo.num_unpackstreams_folders
        for folder, packed, count in zip(streams.unpackinfo.folders, sizes,
                                         counts, strict=True):
            if len(folder.coders) != 1:
                raise ValueError("a package is compressed in a new way")
            self.blocks.append((at, packed, folder.coders[0],
                                [next(left) for _ in range(count)]))
            at += packed

    def files(self, wanted):
        """(name, bytes) of the files [wanted] says yes to."""
        for at, packed, coder, inside in self.blocks:
            last = max((n for n, (name, _) in enumerate(inside)
                        if wanted(name)), default=None)
            if last is None:
                continue
            kind = {b"\x21": lzma.FILTER_LZMA2,
                    b"\x03\x01\x01": lzma.FILTER_LZMA1}[coder["method"]]
            unpack = lzma.LZMADecompressor(lzma.FORMAT_RAW, filters=[
                lzma._decode_filter_properties(kind, coder["properties"])])
            need = sum(size for _, size in inside[:last + 1])
            data = unpack.decompress(self.read(at, packed), need)
            if len(data) < need:
                raise ValueError("a package was cut short")
            p = 0
            for name, size in inside[:last + 1]:
                if wanted(name):
                    yield name, data[p:p + size]
                p += size


def wanted(name):
    """The 1 m grids, their distance masks, and the notes that say when the
    survey was flown."""
    name = name.rsplit("/", 1)[-1]
    return bool(re.search(r"_MNT(_?1M)?_(?!5M).*\.asc$|_DST_.*\.tif$"
                          r"|_MTD_.*\.txt$", name))


def _whole(metres):
    """The edge of a tile, which is on a whole kilometre give or take half a
    metre."""
    return float(round(metres / CELL) * CELL)


def _numbers(text):
    """The numbers in [text]. A few that were typed wrongly ("8.00.000", in
    a tile of the Vilaine) count as empty; many mean a file we can't read."""
    try:
        return np.fromstring(text, "float32", sep=" ")
    except ValueError:
        out, wrong = [], 0
        for part in text.split():
            try:
                out.append(float(part))
            except ValueError:
                out.append(np.nan)
                wrong += 1
        if wrong > max(1, len(out) // 1000):
            raise ValueError(f"{wrong} heights are not numbers")
        return np.array(out, "float32")


def read_asc(data):
    """(heights, west, south, cell) of an ESRI text grid, north row first,
    NaN where empty."""
    head, at = {}, 0
    while True:
        end = data.index(b"\n", at)
        parts = data[at:end].split()
        if len(parts) != 2 or not parts[0][:1].isalpha():
            break
        head[parts[0].lower().decode()] = float(parts[1])
        at = end + 1
    a = _numbers(data[at:]).reshape(int(head["nrows"]), int(head["ncols"]))
    a[a == np.float32(head.get("nodata_value", -9999))] = np.nan
    a[a < -9000] = np.nan
    half = 0 if "xllcorner" in head else head["cellsize"] / 2
    # Some have the middles of the squares on whole metres, some the edges;
    # half a metre is not worth a second grid.
    return (a, _whole(head.get("xllcorner", head.get("xllcenter")) - half),
            _whole(head.get("yllcorner", head.get("yllcenter")) - half),
            head["cellsize"])


def survey_year(text):
    """The last year the laser over water flew, from a tile's notes."""
    years = re.findall(r"LIDAR_BATHY_FIN\s+\d\d/\d\d/(\d{4}|\d\d)\b",
                       text.decode("latin-1"))
    return max((int(y) + (2000 if len(y) == 2 else 0) for y in years),
               default=None)


def small_copy(files, crs):
    """The GeoTIFF bytes for a package's [files] ((name, bytes) pairs), or
    None when it has no sea floor."""
    import rasterio
    from rasterio.io import MemoryFile
    from rasterio.transform import from_origin
    heights, masks, years = [], [], []
    for name, data in files:
        if name.endswith(".asc"):
            heights.append(read_asc(data))
        elif name.endswith(".tif"):
            with MemoryFile(data) as m, m.open() as src:
                if round(src.res[0], 3) != 1:
                    continue
                masks.append((src.read(1), _whole(src.bounds.left),
                              _whole(src.bounds.bottom)))
        else:
            years.append(survey_year(data))
    if not heights:
        raise ValueError("a package has no heights: are they named in a new "
                         "way?")
    heights = [h for h in heights if h[3] == 1 and np.nanmin(
        np.where(np.isnan(h[0]), np.inf, h[0])) < 0]
    if not heights:
        return None
    west = min(h[1] for h in heights) // CELL * CELL
    south = min(h[2] for h in heights) // CELL * CELL
    east = max(h[1] + h[0].shape[1] for h in heights)
    north = max(h[2] + h[0].shape[0] for h in heights)
    wide = int(-(-(east - west) // CELL))
    high = int(-(-(north - south) // CELL))

    def whole(fill):
        return np.full((high * CELL, wide * CELL), fill, "float32")

    def put(out, a, x, y):
        c = int(round(x - west))
        r = high * CELL - int(round(y - south)) - a.shape[0]
        r0, c0 = max(0, -r), max(0, -c)
        a = a[r0:high * CELL - r, c0:wide * CELL - c]
        part = out[r + r0:r + r0 + a.shape[0], c + c0:c + c0 + a.shape[1]]
        np.copyto(part, a, where=~np.isnan(a))
    height, near = whole(np.nan), whole(255)
    for a, x, y, _ in heights:
        put(height, a, x, y)
    for a, x, y in masks:
        put(near, a.astype("float32"), x, y)

    def squares(a, how):
        return how(how(a.reshape(high, CELL, wide, CELL), axis=3), axis=1)
    # The highest of the 25 is the shallowest; empty ones don't count.
    top = squares(np.where(np.isnan(height), -np.inf, height), np.max)
    sure = squares((near <= NEAR_M) & ~np.isnan(height), np.min)
    depth = np.where(np.isfinite(top) & (top > -300) & (top < 300),
                     np.round(-top * 100), EMPTY).astype("int16")
    with MemoryFile() as m:
        with m.open(driver="GTiff", width=wide, height=high, count=2,
                    dtype="int16", crs=crs, nodata=EMPTY, tiled=True,
                    blockxsize=256, blockysize=256, compress="deflate",
                    predictor=2, zlevel=9,
                    transform=from_origin(west, south + high * CELL,
                                          CELL, CELL)) as out:
            out.write(depth, 1)
            out.write(sure.astype("int16"), 2)
            years = [y for y in years if y]
            if years:
                out.update_tags(SURVEYED=str(max(years)))
        return bytes(m.read())


def local_copy(item, folder=None):
    """The path of [item]'s small copy, from this machine, the bucket's
    cache, or made now. An empty file means the package has no sea floor."""
    import build_group
    import harbour_grids
    folder = folder or os.path.join(tempfile.gettempdir(), "litto3d")
    name = f"v{VERSION}-{item['id'].replace('/', '-')}.tif"
    path = os.path.join(folder, name)
    if build_group.fetch_cached("harbours", name, path):
        return path
    os.makedirs(folder, exist_ok=True)

    def read(at, size):
        f = harbour_grids.WebFile(item["url"], size=at + size)
        f.seek(at)
        out = io.BytesIO()
        while size:
            part = f.read(min(size, 8 << 20))
            if not part:
                raise OSError(f"{item['url']}: cut short")
            out.write(part)
            size -= len(part)
        return out.getvalue()
    data = small_copy(Package(read).files(wanted), item["crs"]) or b""
    # Whole or not at all, should the job stop half way.
    with open(path + ".part", "wb") as f:
        f.write(data)
    os.replace(path + ".part", path)
    build_group.store_cached("harbours", name, path)
    print(f"harbours: read {item['id']}, {len(data) // 1024} KB kept",
          flush=True)
    return path
