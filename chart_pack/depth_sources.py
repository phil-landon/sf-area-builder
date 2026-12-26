"""Depth sources for chart packs (the "depth provider layer").

Plain English: each place we can get water depths from is one DepthSource.
A source knows who made the data, the credit its licence asks for, how fine
its grid is, and how to turn its numbers into "metres of water at the lowest
astronomical tide (LAT)". The chart pack keeps every source as its own layer,
on that source's own grid, so the app can combine them with a rule (finest
data first, shallowest for safety, ...) or let the user choose, without
rebuilding the pack.

Adding a source = one more class here with a fetch() that returns a grid,
plus its entry in SOURCES (with the boxes it covers, so areas there use it
automatically). Nothing else in the builder changes.

fetch() returns a Grid: west/south/east/north bounds of the outer edges of
its pixels, and depth in metres below the source's datum as a float32 array
with the NORTH row first (as GeoTIFFs store it), or None when the source
has no data in the box. NaN means "no data here". Negative depth means the
ground dries out at low tide.

Datums: depths in the pack are always below the lowest astronomical tide
(LAT), the level charts use, so a sailor never sees more water than there
is. Sources measured from mean sea level (GEBCO) or a land survey datum
close to it (NOAA's NAVD88) have the area's low-water drop taken off:
how far the lowest tide falls below mean sea level there, worked out from
the area's tide constants when it has them (the chart builder passes it
in as low_water_m).
"""

import concurrent.futures
import io
import os
import sqlite3
import tempfile
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import from_bounds as transform_from_bounds
from rasterio.warp import reproject
from rasterio.windows import from_bounds as window_from_bounds

# Whole world, for sources that cover everywhere.
WORLD = [(-180.0, -90.0, 180.0, 90.0)]


@dataclass
class Grid:
    west: float
    south: float
    east: float
    north: float
    depth: np.ndarray  # rows x cols, north row first, metres below LAT


@dataclass
class DepthSource:
    key: str
    name: str
    credit: str
    licence: str
    url: str
    # Typical size of one grid square, in metres. The app's "finest first"
    # rule uses it, so finer sources win where they have data.
    resolution_m: float
    # Year of the release. Breaks ties between equally fine sources.
    year: int
    # What the original numbers are measured from, for people.
    datum: str
    description: str
    # Boxes (west, south, east, north) where the source has data. An area
    # gets every source whose boxes overlap it.
    coverage: list = field(default_factory=lambda: list(WORLD))
    # "lat" if depths are already below LAT; "msl" if measured from mean
    # sea level (or a datum close to it), so the low-water drop is taken off.
    datum_kind: str = "lat"
    extra: dict = field(default_factory=dict)

    def fetch(self, west, south, east, north):
        raise NotImplementedError

    def covers(self, bounds):
        w, s, e, n = bounds
        return any(w < c[2] and e > c[0] and s < c[3] and n > c[1]
                   for c in self.coverage)

    def info(self) -> dict:
        """What goes in the pack's layer header (read by the app)."""
        return {
            "key": self.key,
            "name": self.name,
            "credit": self.credit,
            "licence": self.licence,
            "url": self.url,
            "resolutionMetres": self.resolution_m,
            "year": self.year,
            "datum": self.datum,
            "description": self.description,
        }


def _read_window(src, west, south, east, north):
    """Reads whole pixels covering the box; returns (Grid bounds, array)."""
    win = window_from_bounds(west, south, east, north, src.transform)
    win = win.round_offsets(op="floor").round_lengths(op="ceil")
    a = src.read(1, window=win, masked=True).astype("float32")
    t = src.window_transform(win)
    w, n = t.c, t.f
    e = w + t.a * a.shape[1]
    s = n + t.e * a.shape[0]
    return (w, s, e, n), a


class Gebco(DepthSource):
    """GEBCO global grid: 15 arc-second squares (~460 m x 300 m at 50 N).

    GEBCO is relative to mean sea level, so it is a "msl" source: the chart
    builder takes the area's low-water drop off it.
    """

    COG = ("/vsicurl/https://s3.us-west-2.amazonaws.com/"
           "us-west-2.opendata.source.coop/alexgleith/gebco-2024/GEBCO_2024.tif")

    def fetch(self, west, south, east, north):
        with rasterio.open(self.COG) as src:
            (w, s, e, n), a = _read_window(src, west, south, east, north)
        depth = (-a).filled(np.nan)
        return Grid(w, s, e, n, depth)


class BlueTopo(DepthSource):
    """NOAA BlueTopo (National Bathymetric Source): the best survey data
    NOAA has for US waters, as tiles of 2-16 m squares, free on AWS.

    We read each tile at a coarser overview (the tiles carry them) and
    resample onto one grid of 1/16 arc-minute squares, the same as EMODnet,
    keeping the SHALLOWEST value that falls in each square. Heights are
    above NAVD88, a land survey datum near mean sea level, so it is a
    "msl" source. Many tiles are still being made; where there is no tile
    GEBCO fills in.
    """

    BUCKET = "https://noaa-ocs-nationalbathymetry-pds.s3.amazonaws.com/"
    STEP = 1 / 960  # degrees of latitude per square (1/16 arc-minute)

    def _scheme(self):
        """The tile list (a GeoPackage), downloaded once per run."""
        listing = urllib.request.urlopen(
            self.BUCKET + "?list-type=2&prefix=BlueTopo/_BlueTopo_Tile_Scheme/",
            timeout=60).read().decode()
        key = sorted(k.split("</Key>")[0] for k in listing.split("<Key>")[1:]
                     if k.split("</Key>")[0].endswith(".gpkg"))[-1]
        path = os.path.join(tempfile.gettempdir(), os.path.basename(key))
        if not os.path.exists(path):
            print("BlueTopo: tile list", key)
            urllib.request.urlretrieve(self.BUCKET + key, path)
        return path

    def tiles(self, west, south, east, north):
        """(GeoTIFF URL, resolution) of delivered tiles touching the box."""
        db = sqlite3.connect(self._scheme())
        table = db.execute("select table_name from gpkg_contents").fetchone()[0]
        rows = db.execute(
            f'select t.GeoTIFF_Link, t.Resolution from "{table}" t join '
            f'"rtree_{table}_geom" r on t.fid = r.id where r.minx < ? and '
            "r.maxx > ? and r.miny < ? and r.maxy > ? and t.GeoTIFF_Link "
            "is not null", (east, west, north, south)).fetchall()
        db.close()
        return rows

    def tiles_with_boxes(self, west, south, east, north):
        """As tiles(), each with its box (west, south, east, north)."""
        db = sqlite3.connect(self._scheme())
        table = db.execute("select table_name from gpkg_contents").fetchone()[0]
        rows = db.execute(
            f'select t.GeoTIFF_Link, t.Resolution, r.minx, r.miny, r.maxx, '
            f'r.maxy from "{table}" t join "rtree_{table}_geom" r on '
            "t.fid = r.id where r.minx < ? and r.maxx > ? and r.miny < ? "
            "and r.maxy > ? and t.GeoTIFF_Link is not null",
            (east, west, north, south)).fetchall()
        db.close()
        return [(url, res, tuple(box)) for url, res, *box in rows]

    def fetch(self, west, south, east, north):
        tiles = self.tiles(west, south, east, north)
        if not tiles:
            print("BlueTopo: no tiles here")
            return None
        dlat = self.STEP
        dlon = self.STEP * 1.6  # 1/10 arc-minute east-west, as EMODnet
        cols = int(np.ceil((east - west) / dlon))
        rows = int(np.ceil((north - south) / dlat))
        e, s = west + cols * dlon, north - rows * dlat
        dst_t = transform_from_bounds(west, s, e, north, cols, rows)
        target_m = dlat * 110540

        def one(url_res):
            url, res = url_res
            out = np.full((rows, cols), np.nan, "float32")
            res_m = float(str(res or "4m").rstrip("m") or 4)
            path = "/vsicurl/" + url
            try:
                with rasterio.open(path) as src:
                    factors = src.overviews(1)
                    level = -1
                    for i, f in enumerate(factors):
                        if res_m * f <= target_m / 2:
                            level = i
                if level >= 0:
                    src_ctx = rasterio.open(path, overview_level=level)
                else:
                    src_ctx = rasterio.open(path)
                with src_ctx as src:
                    a = src.read(1).astype("float32")
                    reproject(a, out, src_transform=src.transform,
                              src_crs=_horizontal(src.crs), src_nodata=np.nan,
                              dst_transform=dst_t, dst_crs="EPSG:4269",
                              dst_nodata=np.nan, resampling=Resampling.max)
            except Exception as ex:  # one bad tile shouldn't stop the pack
                print("BlueTopo: skipped", url, ex)
            return out

        print(f"BlueTopo: {len(tiles)} tiles, onto {cols} x {rows} squares")
        elev = np.full((rows, cols), np.nan, "float32")
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            for out in pool.map(one, tiles):
                # Keep the shallowest (highest) value where tiles overlap.
                elev = np.fmax(elev, out)
        if np.isnan(elev).all():
            return None
        print(f"BlueTopo: data in {100 * (~np.isnan(elev)).mean():.0f}% of "
              "the area")
        return Grid(west, s, e, north, -elev)


def _horizontal(crs):
    """The horizontal part of a compound (horizontal + vertical) CRS, such
    as BlueTopo's "NAD83 / UTM zone 18N + NAVD88"."""
    wkt = crs.to_wkt()
    for tag in ("PROJCS[", "PROJCRS["):
        i = wkt.find(tag)
        if i > 0:  # inside a compound CRS: cut out the bracketed part
            depth = 0
            for j in range(i, len(wkt)):
                depth += {"[": 1, "]": -1}.get(wkt[j], 0)
                if depth == 0 and wkt[j] == "]":
                    return rasterio.crs.CRS.from_wkt(wkt[i:j + 1])
    return crs


class Emodnet(DepthSource):
    """EMODnet Digital Bathymetry DTM: 1/16 arc-minute squares (~115 m).

    Downloaded through EMODnet's WCS map service at full resolution. The DTM
    is already referenced to LAT, so no tide correction is needed.
    """

    WCS = "https://ows.emodnet-bathymetry.eu/wcs"
    COVERAGE = "emodnet__mean"

    def fetch(self, west, south, east, north):
        q = [
            ("service", "WCS"), ("version", "2.0.1"),
            ("request", "GetCoverage"), ("coverageId", self.COVERAGE),
            ("subset", f"Lat({south:.6f},{north:.6f})"),
            ("subset", f"Long({west:.6f},{east:.6f})"),
            ("format", "image/tiff"),
        ]
        url = self.WCS + "?" + urllib.parse.urlencode(q)
        print("EMODnet:", url)
        req = urllib.request.Request(url, headers={"User-Agent": "chart-pack-builder"})
        with urllib.request.urlopen(req, timeout=300) as r:
            body = r.read()
        if not body.startswith((b"II*\x00", b"MM\x00*")):
            raise RuntimeError("EMODnet did not send a GeoTIFF: " + body[:400].decode("utf8", "replace"))
        with rasterio.MemoryFile(io.BytesIO(body)) as mem, mem.open() as src:
            (w, s, e, n), a = _read_window(src, west, south, east, north)
        values = a.compressed()
        # The WCS serves elevation: negative under water, positive on land.
        # (This once guessed from the median value, assuming most of the
        # box was sea; on squares that are mostly land the guess turned the
        # whole sea into "dries" and the land into deep water. The chart
        # builder now checks the result against the land instead.)
        if values.size:
            print(f"EMODnet: {a.shape[1]} x {a.shape[0]} squares, "
                  f"elevation {values.min():.1f}..{values.max():.1f} m")
        depth = (-a).filled(np.nan)
        return Grid(w, s, e, n, depth)


SOURCES = {
    "emodnet": Emodnet(
        key="emodnet",
        name="EMODnet Bathymetry DTM 2024",
        credit=("Depths: EMODnet Bathymetry Consortium (2024), EMODnet "
                "Digital Bathymetry (DTM 2024)."),
        licence="CC BY 4.0",
        url="https://emodnet.ec.europa.eu/en/bathymetry",
        resolution_m=115,
        year=2024,
        datum="Lowest astronomical tide",
        description=("European seabed model built from thousands of surveys, "
                     "including UK Hydrographic Office data near the coast. "
                     "Squares about 115 m across."),
        # European seas: the North-East Atlantic, Baltic, Mediterranean,
        # Black Sea and the Arctic north of Europe.
        coverage=[(-36.0, 15.0, 43.0, 90.0)],
    ),
    "bluetopo": BlueTopo(
        key="bluetopo",
        name="NOAA BlueTopo",
        credit=("Depths: NOAA Office of Coast Survey, National Bathymetric "
                "Source (BlueTopo)."),
        licence="US public domain (credit requested)",
        url="https://nauticalcharts.noaa.gov/data/bluetopo.html",
        resolution_m=110,
        year=2026,
        datum="NAVD88 (near mean sea level), less the low-tide drop here",
        description=("NOAA's best survey depths for US waters, resampled to "
                     "squares about 115 m across keeping the shallowest "
                     "value. Not yet complete everywhere."),
        # The US and its territories.
        coverage=[(-125.5, 24.0, -66.5, 49.5),     # lower 48
                  (-180.0, 51.0, -129.0, 72.0),    # Alaska
                  (-161.0, 18.5, -154.5, 22.5),    # Hawaii
                  (-68.0, 17.5, -64.0, 18.8)],     # Puerto Rico, Virgin Is.
        datum_kind="msl",
    ),
    "gebco": Gebco(
        key="gebco",
        name="GEBCO 2024",
        credit="Depths: GEBCO Compilation Group (2024) GEBCO 2024 Grid.",
        licence="Public domain (credit requested)",
        url="https://www.gebco.net/",
        resolution_m=460,
        year=2024,
        datum="Mean sea level, less the low-tide drop here",
        description=("Worldwide seabed model. Coarse near the coast "
                     "(squares about 460 m across), so narrow channels can "
                     "look too shallow."),
        datum_kind="msl",
    ),
}
