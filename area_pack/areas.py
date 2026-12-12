"""The areas the app offers as downloadable area packs.

Each area pack holds everything the app needs for that area with no signal:
the chart pack (land and depth, for the router), the offline map you see
under the route, and the tide constants (heights and streams).

ADDING AN AREA is one more line in AREAS below: a short key, a name, a
one-line description, a region (a short note of the coast, such as
"England: south coast"), its country key from COUNTRIES (which says the
continent; the app groups packs by continent, then country), and its
bounds (west, south, east, north, in degrees). Everything else is worked
out from where the area is:

  * depths: every depth source in chart_pack/depth_sources.py whose
    coverage includes the area (EMODnet in Europe, NOAA BlueTopo in the US,
    GEBCO everywhere), each kept as its own layer;
  * tides: the finest tide model in tide_pack/build_tides.py that
    covers the area (Copernicus North West Shelf 1.5 km around the UK and
    the Channel, Iberia-Biscay-Ireland 2.5 km further south, the global
    ~9 km tide everywhere else).

Then push: the "Area packs" GitHub Actions job works out the new area's
tides once (and commits them to the branch), builds the pack, and on main
publishes it. `python3 areas.py` lists every area with the sources it gets.

Optional settings for an area:
  tides="none"        no tidal streams or heights in this pack (where the
                      tide is negligible, like the Baltic); tides_note says
                      why, and routes there say "No tidal streams here".
  tides="ibi"         use this tide model instead of the automatic choice.
  depths=("emodnet", "gebco")   use these depth sources instead.
  low_water_m=1.0     how far below mean sea level the lowest tide goes,
                      for depth sources measured from mean sea level, when
                      the area has no tide constants to work it out from.
  currents="noaa"     add NOAA's tidal current stations (US areas): the
                      "Area packs" job downloads them once into
                      tide_pack/currents/<area>.json and commits it
                      (tide_pack/noaa_currents.py).
  built_in=True       the app ships with this pack (only the Solent: every
                      built-in pack makes the app bigger).

Size: keep areas to about 2 degrees across and 1 degree tall (the Solent
is 2 x 0.55). The router holds the whole chart grid (55 m squares) in
memory, and Cloudflare Pages takes files up to 25 MB. Neighbouring areas
may overlap a little; the router uses the finest pack at each point and
the coarse world layer in between.
"""


# Where areas are grouped on the app's Area packs screen: continent, then
# country (ADR-055). Each country key names its continent and its English
# name. The app translates the names it knows (app/lib/areas/places.dart and
# the l10n files); a key it doesn't know yet shows this English name, so a
# new country can be added here before the app learns its translations.
# Keys: ISO 3166 two-letter codes in lower case, or a plain-English key for
# a group that isn't one country (the Channel Islands are two).
CONTINENTS = {
    "europe": "Europe",
    "north_america": "North America",
    "south_america": "South America",
    "africa": "Africa",
    "asia": "Asia",
    "oceania": "Oceania",
}

COUNTRIES = {
    "gb": ("europe", "United Kingdom"),
    "ie": ("europe", "Ireland"),
    "channel_islands": ("europe", "Channel Islands"),
    "fr": ("europe", "France"),
    "es": ("europe", "Spain"),
    "se": ("europe", "Sweden"),
    "us": ("north_america", "United States"),
}


def area(name, description, region, country, bounds, **options):
    return dict(name=name, description=description, region=region,
                country=country, bounds=tuple(bounds), **options)


def place(key):
    """The listing fields that say where an area is grouped in the app."""
    country = AREAS[key]["country"]
    continent, country_name = COUNTRIES[country]
    return {"continent": continent, "continentName": CONTINENTS[continent],
            "country": country, "countryName": country_name}


AREAS = {
    # ------------------------------------------------ England, Channel
    "solent": area(
        "Solent and Isle of Wight",
        "Weymouth to Selsey Bill, including Poole, the Solent, Portsmouth, "
        "Chichester and the Isle of Wight.",
        "England: south coast", "gb", (-2.6, 50.40, -0.6, 50.95), built_in=True),
    "lyme_bay": area(
        "Lyme Bay and Torbay",
        "Portland to Start Point, including Weymouth, Lyme Regis, Exmouth, "
        "Torbay and Dartmouth.",
        "England: south coast", "gb", (-3.85, 50.17, -2.35, 50.78)),
    "plymouth": area(
        "Plymouth to Falmouth",
        "Start Point to the Lizard, including Salcombe, Plymouth, Fowey and "
        "Falmouth.",
        "England: south coast", "gb", (-5.30, 49.92, -3.60, 50.42)),
    "sussex": area(
        "Sussex coast",
        "Selsey Bill to Dungeness, including Littlehampton, Shoreham, "
        "Brighton, Newhaven and Eastbourne.",
        "England: south coast", "gb", (-0.95, 50.50, 1.05, 50.90)),
    "thames": area(
        "Thames Estuary and Dover Strait",
        "Dungeness to the Essex rivers, including Dover, Ramsgate, the "
        "Medway, Southend and the Crouch.",
        "England: east coast", "gb", (0.55, 50.85, 1.90, 51.85)),
    # ------------------------------------------------ Wales, Scotland, Ireland
    "anglesey": area(
        "Anglesey and the Menai Strait",
        "Holyhead, the Menai Strait, Caernarfon and Conwy.",
        "Wales", "gb", (-4.85, 53.02, -3.70, 53.47)),
    "clyde": area(
        "Firth of Clyde",
        "Largs, Bute, Arran, Loch Fyne and the Kyles of Bute.",
        "Scotland", "gb", (-5.65, 55.25, -4.60, 56.10)),
    "oban": area(
        "Oban and the Sound of Mull",
        "Oban, the Firth of Lorn, the Sound of Mull and Loch Linnhe.",
        "Scotland", "gb", (-6.40, 56.10, -5.20, 56.75)),
    "cork": area(
        "Cork Harbour and Kinsale",
        "Ballycotton to the Old Head of Kinsale, including Cork Harbour, "
        "Crosshaven and Kinsale.",
        "Ireland", "ie", (-8.75, 51.50, -7.90, 51.95)),
    # ------------------------------------------------ France, Channel Islands
    "channel_islands": area(
        "Channel Islands and Cherbourg",
        "Guernsey, Jersey, Alderney, Sark, Cherbourg and the west coast of "
        "the Cotentin.",
        "Channel Islands and France", "channel_islands", (-2.90, 48.95, -1.30, 49.75)),
    "north_brittany": area(
        "North Brittany",
        "Saint-Malo to Roscoff, including the Rance, Saint-Quay, Paimpol, "
        "Bréhat, Perros-Guirec and Morlaix.",
        "Channel Islands and France", "fr", (-4.10, 48.55, -1.90, 49.00)),
    "la_rochelle": area(
        "La Rochelle and the Pertuis",
        "Île de Ré, La Rochelle, Île d'Oléron and Royan.",
        "France: Atlantic", "fr", (-1.75, 45.55, -0.95, 46.40)),
    "cote_azur": area(
        "Côte d'Azur",
        "Saint-Tropez to Menton, including Cannes, Antibes, Nice and Monaco.",
        "France: Mediterranean", "fr", (6.50, 43.10, 7.60, 43.80)),
    # ------------------------------------------------ Spain
    "galicia": area(
        "Galician Rías Baixas",
        "Vigo, Baiona, the Ría de Arousa, Pontevedra and Muros.",
        "Spain", "es", (-9.35, 42.05, -8.55, 42.95)),
    # ------------------------------------------------ Baltic (no tide)
    "stockholm": area(
        "Stockholm archipelago",
        "Stockholm, Vaxholm, Sandhamn and the archipelago out to "
        "Söderarm and Utö.",
        "Sweden", "se", (17.90, 58.85, 19.40, 59.80),
        tides="none",
        tides_note="The Baltic has almost no tide (a few centimetres), so "
                   "there are no tidal streams to include here.",
        low_water_m=0.5),
    # ------------------------------------------------ United States
    "long_island_sound": area(
        "Long Island Sound",
        "New Rochelle to The Race, including Oyster Bay, Stamford, Norwalk, "
        "New Haven, Port Jefferson and Mystic.",
        "USA: Northeast", "us", (-73.85, 40.80, -71.80, 41.40),
        currents="noaa"),
    "narragansett": area(
        "Narragansett and Buzzards Bay",
        "Newport, Narragansett Bay, Block Island, Buzzards Bay and "
        "Martha's Vineyard.",
        "USA: Northeast", "us", (-71.75, 41.10, -70.50, 41.80),
        currents="noaa"),
    "chesapeake": area(
        "Upper Chesapeake Bay",
        "Baltimore, Annapolis, the Severn and South rivers, Kent Island and "
        "St Michaels.",
        "USA: Mid-Atlantic", "us", (-76.65, 38.55, -75.95, 39.45),
        currents="noaa"),
    "san_francisco": area(
        "San Francisco Bay",
        "The Golden Gate, San Francisco Bay, San Pablo Bay and the coast "
        "from Point Reyes to Half Moon Bay.",
        "USA: West Coast", "us", (-123.10, 37.40, -122.00, 38.15),
        currents="noaa"),
    "puget_sound": area(
        "Puget Sound",
        "Seattle, Tacoma, Bainbridge Island, Port Townsend and Admiralty "
        "Inlet.",
        "USA: West Coast", "us", (-123.00, 47.10, -122.20, 48.20),
        currents="noaa"),
}


# ---------------------------------------------------------------- coverage

def overlaps(a, b):
    """Whether two (west, south, east, north) boxes overlap."""
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def inside(a, b):
    """Whether box [a] lies entirely inside box [b]."""
    return a[0] >= b[0] and a[1] >= b[1] and a[2] <= b[2] and a[3] <= b[3]


def depth_sources(key):
    """The depth source keys for an area, finest coverage first."""
    a = AREAS[key]
    if a.get("depths"):
        return list(a["depths"])
    import sys
    import os
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    "..", "chart_pack"))
    from depth_sources import SOURCES
    return [k for k, s in SOURCES.items() if s.covers(a["bounds"])]


def tide_source(key):
    """The tide source key for an area, or None for no tides."""
    a = AREAS[key]
    if a.get("tides") == "none":
        return None
    import sys
    import os
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    "..", "tide_pack"))
    from tide_sources import TIDE_SOURCES, best_for
    if a.get("tides"):
        return TIDE_SOURCES[a["tides"]].key
    s = best_for(a["bounds"])
    return s.key if s else None


def currents_source(key):
    """The tidal current station source for an area ("noaa"), or None."""
    return AREAS[key].get("currents")


def check():
    """Problems with the list: areas too big, bad bounds."""
    problems = []
    for k, a in AREAS.items():
        w, s, e, n = a["bounds"]
        if not (-180 <= w < e <= 180 and -85 <= s < n <= 85):
            problems.append(f"{k}: bounds must be west < east, south < north")
        if e - w > 2.6 or n - s > 1.3:
            problems.append(f"{k}: {e - w:.1f} x {n - s:.1f} degrees is too "
                            "big (keep to about 2 x 1)")
        for f in ("name", "description", "region", "country"):
            if not a.get(f):
                problems.append(f"{k}: no {f}")
        if a.get("country") and a["country"] not in COUNTRIES:
            problems.append(f"{k}: country {a['country']!r} is not in "
                            "COUNTRIES")
    for c, (continent, name) in COUNTRIES.items():
        if continent not in CONTINENTS:
            problems.append(f"country {c}: continent {continent!r} is not "
                            "in CONTINENTS")
        if not name:
            problems.append(f"country {c}: no English name")
        if not k.replace("_", "").isalnum() or k != k.lower():
            problems.append(f"{k}: keys are lower case letters, digits and _")
    return problems


def main():
    import argparse
    ap = argparse.ArgumentParser(description="List the area packs.")
    ap.add_argument("--keys", action="store_true",
                    help="just the keys, space-separated (for scripts)")
    ap.add_argument("--json", action="store_true",
                    help="the keys as a JSON list (for the Actions matrix)")
    ap.add_argument("--only", default="",
                    help="comma-separated keys to keep (with --keys/--json)")
    ap.add_argument("--built-in", action="store_true",
                    help="only the packs built into the app")
    a = ap.parse_args()
    keys = list(AREAS)
    if a.only.strip() and a.only.strip() != "all":
        wanted = [k.strip() for k in a.only.split(",") if k.strip()]
        unknown = [k for k in wanted if k not in AREAS]
        if unknown:
            raise SystemExit(f"unknown areas: {', '.join(unknown)}")
        keys = [k for k in keys if k in wanted]
    if a.built_in:
        keys = [k for k in keys if AREAS[k].get("built_in")]
    if a.keys or a.json:
        import json
        print(json.dumps(keys) if a.json else " ".join(keys))
        return
    problems = check()
    for k in keys:
        x = AREAS[k]
        w, s, e, n = x["bounds"]
        print(f"{k:20} {x['region']:28} {e - w:4.1f} x {n - s:3.1f} deg  "
              f"depths: {','.join(depth_sources(k)):22} "
              f"tides: {tide_source(k) or 'none'}")
    for p in problems:
        print("PROBLEM:", p)
    if problems:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
