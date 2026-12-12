# Chart pack builder

`build_chart_pack.py` makes the chart pack the router uses to keep routes on
water deep enough for the boat: a land grid from OpenStreetMap, plus one
layer per depth source.

## Depth sources

Each source is a class in `depth_sources.py` that says who made the data,
the credit its licence asks for, how fine its grid is, and how to download
it and turn it into metres at the lowest astronomical tide. Today:

| Key | Source | Grid | Notes |
|-----|--------|------|-------|
| `emodnet` | EMODnet Bathymetry DTM 2024 | ~115 m | Includes UK Hydrographic Office surveys near the coast. Already referenced to LAT. CC BY 4.0. |
| `bluetopo` | NOAA BlueTopo (National Bathymetric Source) | 2-16 m tiles, resampled to ~115 m | US waters only, where NOAA has published tiles. Above NAVD88 (near mean sea level), so the low-tide drop is taken off. Shallowest value kept per square. US public domain. |
| `gebco` | GEBCO 2024 | ~460 m | Worldwide fallback. Mean sea level, so 3 m is taken off for low tide. |

The pack keeps every source on its own grid. The app combines them when it
loads the pack (`DepthRule` in `app/lib/routing/isochrone/chart_pack.dart`):
by default the finest grid wins wherever it has data and coarser grids fill
the gaps. Other rules are ready: the shallowest of all sources (most
cautious), or only the sources the user picks, in their order. None of them
needs a new pack.

To add a source (for example UK Hydrographic Office survey grids, or
OpenSeaMap soundings): write one more class with a `fetch()`, add it to
`SOURCES`, and add its key to `--sources` in `.github/workflows/area-packs.yml`.

## Building

The chart pack now travels inside an area pack, with the offline map
(`../area_pack/`). It is built by the "Area packs" GitHub Actions job
(`.github/workflows/area-packs.yml`), because a sandboxed development machine can't
reach EMODnet. To build a chart pack alone by hand:

    pip install pyarrow shapely rasterio scipy numpy
    python3 build_chart_pack.py n50w002.sfchart --area n50w002 --sources emodnet,gebco
    python3 check_pack.py n50w002.sfchart

`check_pack.py` prints what each layer says at well-known Solent spots.

Credits that must be shown wherever routes based on this data are shown:
(c) OpenStreetMap contributors (ODbL), via Overture Maps; EMODnet Bathymetry
Consortium (2024) EMODnet Digital Bathymetry (DTM 2024); GEBCO Compilation
Group (2024) GEBCO 2024 Grid; and in US packs NOAA Office of Coast Survey,
National Bathymetric Source (BlueTopo). The app's Credits and licences
screen reads them from the pack. Every source, with its licence, is listed
in [DATA_SOURCES.md](../../DATA_SOURCES.md).
