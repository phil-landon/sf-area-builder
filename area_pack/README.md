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
- the **places**, from `places.py`: marinas, harbours, anchorages, fuel,
  slipways, visitor moorings and boating services (water, pump-out,
  chandlery, boatyard), each a point with its name and details (phone,
  VHF, website, berths, fuel) from the OpenStreetMap tags;
- **finer depths** round the marinas, harbours and anchorages, from
  `harbour_depths.py`: squares of about 10 m within 1 km of each, where a
  survey source has them (US waters, NOAA BlueTopo). Each square holds the
  shallowest depth at the lowest tide, and says whether a survey measured it
  or it was worked out between soundings, and the survey's year. Surveys
  whose licence asks for it are credited by owner; surveys under a licence
  the script doesn't list are left out;
- the area's **tide constants** (heights and streams), when there is tide
  data for it.

The areas are the squares of the worldwide grid (`grid.csv`, grouped into
the packs people download in `grid_packs.csv`), made by `make_grid.py`
from Natural Earth, with the gaps between the coasts filled by `add_inland.py` (tides "inland" in `grid.csv`); `areas.py` reads them. Which data a square gets is
worked out from where it is:

| | Europe | USA | Elsewhere |
|---|---|---|---|
| Depths | EMODnet (~115 m) + GEBCO | NOAA BlueTopo (resampled to ~115 m) + GEBCO | GEBCO (~460 m) |
| Tides | Copernicus North West Shelf (1.5 km), put right from tide gauges as each pack is built (`../tide_pack/gauge_fix.py`), with some harbours' own tides (`../tide_pack/harbour_tides.py`, drawn in `../tide_pack/rivers.py` and `rivers_europe.py`), or Iberia-Biscay-Ireland (2.5 km), moved half an hour later (`../tide_pack/half_hour.py`) | Copernicus global FES2014 tide (9 km), moved the same half hour, with NOAA tidal current stations for streams in the bays | Copernicus global tide (9 km), moved the same half hour |

`python3 areas.py` lists every area with the sources it gets. An area can
say tides "none" in `grid.csv` (the Baltic), and routes there say "No
tidal streams here". US squares say currents "noaa": the job downloads
NOAA's tidal current stations for them once (`../tide_pack/noaa_currents.py`,
kept in the bucket's `build/currents/`) and blends them into the streams
near each station. Depths measured from mean sea level (GEBCO, BlueTopo)
have the area's low-tide drop taken off, worked out from its tide constants.

Buoys, lights and places come from a monthly OpenStreetMap extract
(`osm_extract.py`): the workflow's "osm" jobs download each Geofabrik
continent, keep the boating features with osmium and put a small file a
square in the bucket's `build/osm/`; each square's build reads its own.
A new inland square makes its region's extract again on the next run, so
it has its places at once. A square with no extract (none made yet) gets its buoys from Overpass, as
before, and no places.

The formats are described at the top of `build_area_pack.py`,
`build_basemap.py` and `places.py`. The OpenStreetMap-derived layers are offered under the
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
changes). The version leaves out every build date, so a square built again
from the same data keeps its version and its published file, and phones have
nothing to download. The job publishes them to a Cloudflare R2 bucket (`publish.py`).
`--chart-from PACK.sfchart` reuses an existing chart pack instead of
downloading depths. For buoys, lights and places by hand, make an
extract of a small OpenStreetMap file first (`osm_extract.py filter`,
then `split ... osm/europe --region europe` into `area_pack/osm/`);
without one, buoys come from Overpass and the pack has no places.

A square is about 0.5 to 5 MB to download. The finer harbour depths are
0.2 to 0.5 MB of that (Newport, Seattle, San Francisco, Miami and the
Chesapeake), and add up to a minute to a build.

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
