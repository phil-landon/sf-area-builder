"""Where tide constants come from (the "tide provider layer").

Plain English: build_tides.py downloads a year of hourly sea levels and
currents from an ocean model and finds the size and timing of each tidal
wave in every square. Different models cover different seas, at different
detail. Each one is a TideSource here: which Copernicus Marine datasets to
download, which variables hold the tide, the boxes it covers and how fine
its squares are. An area gets the finest source that covers ALL of it.

All three are free to use, including in a paid app, with the credit
"Generated using E.U. Copernicus Marine Service Information". Downloading
needs a free Copernicus Marine account (repo secrets
COPERNICUSMARINE_SERVICE_USERNAME and COPERNICUSMARINE_SERVICE_PASSWORD).

  nws     North West Shelf, Met Office, ~1.5 km. UK, Ireland, the Channel,
          the North Sea, from 46 N to 62.75 N and 16 W to 13 E. The model
          itself makes the tide, so streams follow the real coastline well.
  ibi     Iberia-Biscay-Ireland, Mercator/Puertos del Estado, 1/36 degree
          (~2.5 km), 26 N to 56 N, 19 W to 5 E: Biscay, Spain, Portugal.
          Hourly means, not snapshots; build_tides.py corrects for that.
  global  Global ocean, Mercator, 1/12 degree (~9 km), everywhere. Its tide
          is the FES2014 tide atlas (heights and streams), added on top of
          the ocean model. Fine offshore; too coarse for bays, rivers and
          harbours, which narrow_streams.py partly makes up for. Squares the
          global grid counts as land get no tide at all, so routes there
          say "No tidal streams here".

Adding a source = one more TideSource in TIDE_SOURCES (finest first).
"""

from dataclasses import dataclass, field

COPERNICUS_CREDIT = ("Tides: generated using E.U. Copernicus Marine Service "
                     "Information")


@dataclass
class TideSource:
    key: str
    name: str
    # For people, kept in the constants file.
    source: str
    credit: str
    # Typical size of a model square, in metres. The app says it in route
    # notes ("Tide heights come from a model with squares of about ...").
    resolution_m: float
    # Datasets to download: one for sea level and one for currents (may be
    # the same dataset), and the variable names to try, in order.
    height_dataset: str
    current_dataset: str
    height_vars: list
    east_vars: list
    north_vars: list
    # Boxes (west, south, east, north) the model covers.
    coverage: list
    # Hours each value is averaged over (0 for instantaneous snapshots).
    # Averaging shrinks quick waves a little; the fit undoes it.
    averaged_hours: float = 0.0
    extra: dict = field(default_factory=dict)

    def covers(self, bounds):
        w, s, e, n = bounds
        return any(w >= c[0] and s >= c[1] and e <= c[2] and n <= c[3]
                   for c in self.coverage)


TIDE_SOURCES = {
    "nws": TideSource(
        key="nws",
        name="Copernicus North West Shelf (Met Office, 1.5 km)",
        source=("Copernicus Marine Service, Atlantic - European North West "
                "Shelf Ocean Physics Analysis and Forecast (NWSHELF_ANALYSIS"
                "FORECAST_PHY_004_013), about 1.5 km, hourly sea level and "
                "depth-averaged currents, harmonically analysed for "
                "these packs."),
        credit=COPERNICUS_CREDIT + "; Met Office North West Shelf model.",
        resolution_m=1500,
        height_dataset="cmems_mod_nws_phy-ssh_anfc_1.5km-2D_PT1H-i",
        current_dataset="cmems_mod_nws_phy-cur_anfc_1.5km-2D_PT1H-i",
        height_vars=["zos", "sea_surface_height_above_geoid",
                     "sea_surface_height"],
        east_vars=["ubar", "barotropic_eastward_sea_water_velocity", "uo",
                   "eastward_sea_water_velocity"],
        north_vars=["vbar", "barotropic_northward_sea_water_velocity", "vo",
                    "northward_sea_water_velocity"],
        coverage=[(-16.0, 46.0, 13.0, 62.75)],
    ),
    "ibi": TideSource(
        key="ibi",
        name="Copernicus Iberia-Biscay-Ireland (2.5 km)",
        source=("Copernicus Marine Service, Atlantic-Iberian Biscay Irish "
                "Ocean Physics Analysis and Forecast (IBI_ANALYSISFORECAST"
                "_PHY_005_001), 1/36 degree, hourly mean sea level and "
                "depth-averaged currents, harmonically analysed for "
                "these packs."),
        credit=(COPERNICUS_CREDIT + "; Iberia-Biscay-Ireland model "
                "(Mercator Ocean, Puertos del Estado)."),
        resolution_m=2500,
        height_dataset="cmems_mod_ibi_phy_anfc_0.027deg-2D_PT1H-m",
        current_dataset="cmems_mod_ibi_phy_anfc_0.027deg-2D_PT1H-m",
        height_vars=["zos", "sea_surface_height_above_geoid"],
        east_vars=["ubar", "barotropic_eastward_sea_water_velocity", "uo"],
        north_vars=["vbar", "barotropic_northward_sea_water_velocity", "vo"],
        coverage=[(-19.0, 26.0, 5.0, 56.0)],
        averaged_hours=1.0,
    ),
    "global": TideSource(
        key="global",
        name="Copernicus global tide (FES2014, 9 km)",
        source=("Copernicus Marine Service, Global Ocean Physics Analysis "
                "and Forecast (GLOBAL_ANALYSISFORECAST_PHY_001_024), merged "
                "hourly ocean tide and tidal currents (FES2014), 1/12 "
                "degree, harmonically analysed for these packs."),
        credit=(COPERNICUS_CREDIT + "; global tide from the FES2014 tide "
                "atlas (LEGOS, NOVELTIS, CLS)."),
        resolution_m=9000,
        height_dataset="cmems_mod_glo_phy_anfc_merged-sl_PT1H-i",
        current_dataset="cmems_mod_glo_phy_anfc_merged-uv_PT1H-i",
        # The tide parts only, not the weather or ocean currents.
        height_vars=["ocean_tide"],
        east_vars=["utide"],
        north_vars=["vtide"],
        coverage=[(-180.0, -80.0, 180.0, 90.0)],
    ),
}


def best_for(bounds):
    """The finest source covering all of [bounds], or None."""
    for s in sorted(TIDE_SOURCES.values(), key=lambda s: s.resolution_m):
        if s.covers(bounds):
            return s
    return None
