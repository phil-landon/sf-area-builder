# Area pack builder

An area pack is one file holding everything the app needs for one sailing
area, so nothing needs a signal once it's on the phone:

- the **chart pack** (land grid and depth layers, for the router), from
  `../chart_pack/build_chart_pack.py`;
- the **offline map** drawn under the route, from `build_basemap.py`: land,
  rivers and harbours, built-up areas, marinas, drying areas, depth shading
  (under 10, 5 and 2 m at low tide, from the chart pack's depth layers),
  coastline, piers, place and water names, and OpenSeaMap buoys, beacons and
  lights;
- the area's **tide constants** (heights and streams), when there is tide
  data for it.

The areas are the squares of the worldwide grid (`grid.csv`, grouped into
the packs people download in `grid_packs.csv`), made by `make_grid.py`
from Natural Earth; `areas.py` reads them. Which data a square gets is
worked out from where it is:

| | Europe | USA | Elsewhere |
|---|---|---|---|
| Depths | EMODnet (~115 m) + GEBCO | NOAA BlueTopo (resampled to ~115 m) + GEBCO | GEBCO (~460 m) |
| Tides | Copernicus North West Shelf (1.5 km) or Iberia-Biscay-Ireland (2.5 km) | Copernicus global FES2014 tide (9 km), with NOAA tidal current stations for streams in the bays | Copernicus global tide (9 km) |

`python3 areas.py` lists every area with the sources it gets. An area can
say tides "none" in `grid.csv` (the Baltic), and routes there say "No
tidal streams here". US squares say currents "noaa": the job downloads
NOAA's tidal current stations for them once (`../tide_pack/noaa_currents.py`,
kept in the bucket's `build/currents/`) and blends them into the streams
near each station. Depths measured from mean sea level (GEBCO, BlueTopo)
have the area's low-tide drop taken off, worked out from its tide constants.

The formats are described at the top of `build_area_pack.py` and
`build_basemap.py`. The OpenStreetMap-derived layers are offered under the
ODbL on the pack site (`site/odbl.html`, published with the packs).

## Building

The "Area packs" GitHub Actions job (`.github/workflows/area-packs.yml`)
builds them, because a sandboxed development machine can't reach EMODnet or the
OpenStreetMap server. By hand:

    pip install -r ../requirements.txt
    python3 build_area_pack.py site --areas n50w002

`site/` then holds `areas.json` (each area's version, a fingerprint of its
contents, so phones skip unchanged packs) and `COUNTRY/KEY-VERSION.sfarea.gz`
(a folder per country, the version in the name so a published file never
changes). The job publishes them to a Cloudflare R2 bucket (`publish.py`).
`--chart-from PACK.sfchart` reuses an existing chart pack instead of
downloading depths; without the OpenStreetMap server the map is built
without buoys and lights.

A square is about 0.5 to 5 MB to download.

## Coverage table for the app

The app's coverage map needs every area's box and the tide and depth
sources picked for it, offline. After changing `areas.py`,
`../tide_pack/tide_sources.py` or `../chart_pack/depth_sources.py`, run

    python3 export_coverage.py APP_DIR

with the app's folder; it rewrites `APP_DIR/lib/data/coverage_data.dart`
(`--check` only compares).
It needs rasterio, like the chart pack tools.

Known limits of the open data: OpenStreetMap maps some tidal rivers (the
Medina, for example) as tidal flats, so they show as drying; the depth
shading follows the ~115 m EMODnet grid, so it is approximate close in.
Credits are listed in each pack and on the app's Data credits screen.
