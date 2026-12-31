# Area pack builder

Builds **area packs** for the world's coasts: everything a sailing app
needs there with no signal, made from open data.

The coasts are cut into about 5,000 **squares**, one degree tall and about
100 km wide (narrower near the poles) (`area_pack/grid.csv`), each built as its own small file
(under 1 MB on average). People download **packs** of squares
(`area_pack/grid_packs.csv`), about 250 of them: a whole country when it
comes to 20 MB or less; a country under 10 MB together with its small
neighbours (up to 20 MB and five countries); and a country over 20 MB
split into areas of up to 20 MB along its coast. Both are made by
`area_pack/make_grid.py` from Natural Earth, grouped by the squares' real
sizes in the published list. A square is named after its
biggest coastal town, or the nearest town and which way it lies ("North of
Kirkwall"), or its sea; no two squares, and no two packs, in one country
share a name. `area_pack/add_inland.py` then fills the gaps between coast
squares up to about 1,000 km across with about 1,500 **inland squares**
(land only, no depths or tides), so the map has the same detail from coast
to coast. They join the packs next to them, or make packs of their own.
The middle of the continents is left out. Each square holds:

- a **chart**: where the land is and how deep the water is, for a route
  planner (`chart_pack/`);
- an **offline map**: land, harbours, marinas, drying areas, depth shading,
  names, buoys, beacons and lights (`area_pack/build_basemap.py`);
- **places**: marinas, harbours, anchorages, fuel, slipways, visitor
  moorings and boating services, with names and details such as phone,
  VHF and website (`area_pack/places.py`). Places not built yet, or closed
  for good, are left out;
- **finer depths** within a kilometre of each marina, harbour and
  anchorage, in squares of about 10 m, where a country gives its surveys
  away (`area_pack/harbour_depths.py`). Outside the US the surveys used are
  listed in `area_pack/harbour_grids.json`, made by hand with
  `area_pack/make_harbour_grids.py`, which says what is left out and why;
- **tide constants** for heights and streams, so tides can be worked out
  offline for years ahead (`tide_pack/`), put right from tide gauges round
  the UK, Ireland and the North Sea, with NOAA tidal current stations
  in US bays.

| | Europe | USA | Elsewhere |
|---|---|---|---|
| Land and map | OpenStreetMap via Overture Maps, OpenSeaMap | same | same |
| Buoys, lights and places | OpenStreetMap and OpenSeaMap tags, from Geofabrik's monthly extract (`area_pack/osm_extract.py`) | same | same |
| Depths | EMODnet + GEBCO | NOAA BlueTopo + GEBCO | GEBCO |
| Finer depths by harbours | France: Shom and IGN Litto3D. Netherlands: Rijkswaterstaat. Elsewhere, where there is one: EMODnet's fine grids | NOAA BlueTopo | New Zealand: LINZ coastal LiDAR. Australia: New South Wales (LiDAR) and Victoria. French islands: Litto3D |
| Tides | Copernicus Marine North West Shelf, put right from tide gauges, or Iberia-Biscay-Ireland | Copernicus Marine global tide + NOAA current stations | Copernicus Marine global tide |

In the Caspian Sea, whose surface is about 29 m below the ocean's, GEBCO
depths are measured from the Caspian's own surface (`SEA_LEVELS` in
`area_pack/areas.py`; 30 m below mean sea level, a little below today's
surface so depths err shallow; check it each year as the sea falls).

`area_pack/areas.py` reads the grid and works out each square's sources. Formats are described at the
top of `area_pack/build_area_pack.py`, `area_pack/build_basemap.py`,
`chart_pack/build_chart_pack.py`, `tide_pack/build_tides.py`,
`tide_pack/gauge_fix.py`, `tide_pack/half_hour.py` and `tide_pack/harbour_tides.py`.

## Shipping lanes

`area_pack/ship_lanes.py` collects the world's official shipping lanes
(traffic separation schemes) from OpenStreetMap, and NOAA's charts for the US
coasts it lacks, into one small file an app can carry. The Shipping lanes workflow runs it by hand, about once a year,
and keeps the file with the run; nothing is published.

## Bridges

`area_pack/bridges.py` collects the world's bridges and overhead cables over water boats use into one small file an app can
carry: where they are and what they are called, never how high. They come from OpenStreetMap (its bridges by way of Overture
Maps, and OpenSeaMap's sea marks) and, in US water, NOAA's charts. About once a year: run the Bridges workflow by hand, which
collects the sea marks (about an hour), then on any computer the steps `lines`, `charts`, `water` (with `PACK_URL` set) and
`merge`. The top of the script has each command. They take about ten minutes and need pyarrow, shapely and numpy.

## Firing ranges

`area_pack/firing_ranges.py` collects the waters that armed forces fire over into one small file an app can carry: their
outlines and names, from OpenStreetMap, EMODnet's military areas (16 European countries) and NOAA's charts. About once a year:
run the Firing ranges workflow by hand (about an hour), then on any computer the steps `us` and `merge`. The top of the script
has each command. Places given only as a point are left out, and so are military areas that don't say they are for firing.

## Anchoring bans

`area_pack/anchor_bans.py` collects where anchoring is banned, or has rules of its own, into one small file an app can carry:
from Shom for France, NOAA's chart files for the United States, one byelaw for England, and OpenStreetMap's sea marks for
everywhere else. It says where a ban is known, never that anchoring is allowed. The Anchoring bans workflow makes
it again every month (about an hour) and puts it in the bucket, unless much of a list has gone missing; it also prints the
file in its log. England's byelaws are typed in by hand: look for new ones about once a year.

## Chart images

`chart_images/build.py` makes ready-drawn nautical charts of US waters for use
with no signal, one file for each of 258 squares, from NOAA's Chart Display
Service. The service sometimes sends part of a chart without saying so, so
every picture is fetched until two agree, and a square that never settles, or
that has much less on it than the one published before, is not published. The
file format is at the top of that file.

`.github/workflows/chart-images.yml` makes a 28th of the squares each night,
so all are renewed every month, and `chart_images/publish.py` keeps the list,
`charts/charts.json`. To fill it the first time, run it by hand with
"missing", 40 squares a run, until none is left. After a change to how they are
drawn, "before:YYYY-MM-DD" makes the older ones again. It publishes from main only,
and stops when the charts would come to more than 4 GB (all of them are about
1.5 GB).

## Music for short films

The "Film music" workflow checks a folder of music (`film_music/check.py`) and
puts it in the bucket's `music/`. The pieces are too big to keep here: push
them to a branch, in a folder called `music` with their `list.json`, and give
the workflow that commit's full ID. A piece that changes needs a new ID, as
phones keep the one they have.

## Naming sea life in a photo

`photo_model/build.py` makes the two files a phone needs to name a fish, an
anemone, a seaweed or a sea bird in a photo with no signal: a recogniser
(171 MB, one for everywhere) and what it needs to know each kind in
`photo_model/kinds.csv` (under 1 KB each). The recogniser is the photo half
of [BioCLIP 2](https://huggingface.co/imageomics/bioclip-2) (MIT licence),
rounded to 4 bits. To add a kind, add a line to `kinds.csv` and run the
"Photo model" workflow by hand; it keeps the published recogniser, so phones
fetch the new list by themselves. Tick `new_model` only to change that too.

The list covers the world: 1,664 kinds, the most often photographed in each of
48 seas and some that are dangerous. `seas` says where each one lives, from
[GBIF](https://www.gbif.org) records under CC0 and CC BY, so an app can put
what lives nearby first. `group` (with `groups.csv`, in four languages) is what
to call it when a photo doesn't show which kind it is. `deadly` marks a warning
about something that can kill a person. A blank warning means that none is
known, never that a kind is harmless.

Measured on 264 photos of 33 kinds on the list, from around the world: the
right name came first 62% of the time with no place given, and 74% when kinds
not recorded in that sea counted for a twentieth. In the first three: 82% and
89%. An answer given 80% or more of the likelihood was right 96% of the time.
Of 456 photos of kinds not on the list, 12% were given a wrong name that
surely. The model may have seen some of those photos before.

It publishes `life/life.json` (the list) and the two files it names to the
same bucket as the packs, below.

## Coasts in 3D

`area_pack/coast_pictures.py` makes small pictures of the world's coasts with
their heights and the names of what a boat passes, for showing a trip from
over the water. Its first lines say how the files are made up. The "Coast
pictures" workflow runs it by hand: several hours and about 40 GB for the whole
world, into the bucket's `coast/` folder. It is needed again only when the
way they are made changes.

Tick "land" when starting it to make the land further in instead, for trips
that go on by road, rail or air: only the less sharp pieces, about 2 GB. Which
squares have land is in `area_pack/land_squares.txt`.

## Where the packs go

The "Area packs" workflow (`.github/workflows/area-packs.yml`) rebuilds a
sixth of the squares on the 1st of each month, so every square is fresh
twice a year, or by hand a batch ("popular", "coasts", "arctic", "polar"), part of
one ("coasts:2/4"), a pack or some squares, and publishes them
to a public Cloudflare R2 bucket:

```
areas.json                       the list: every square (version, size, SHA-256,
                                 its pack) and every pack (name, place, squares)
index.html, odbl.html            credits, and the offer of the OpenStreetMap layers (ODbL)
gb/n50w002-<version>.sfarea.gz   a folder per country; the version is in the name,
                                 so a published file never changes
build/tides/, build/currents/    tide constants and NOAA stations worked out before,
                                 so they aren't worked out again
build/osm/                       the month's OpenStreetMap extract, a file a square
                                 for each continent (area_pack/osm_extract.py)
```

GitHub allows 256 jobs a run, so the squares are shared out into at most
250 jobs (`area_pack/plan.py`, `area_pack/build_group.py`). Each job
uploads its packs as it goes and the list goes up last; old pack files
are deleted two days after no list names them (`area_pack/publish.py`).

Settings it needs, under Settings → Secrets and variables → Actions:

| Kind | Name | What |
| --- | --- | --- |
| Secret | `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY` | an R2 API token with Object Read & Write on the bucket |
| Secret | `R2_ACCOUNT_ID` | the Cloudflare account ID |
| Secret | `COPERNICUSMARINE_SERVICE_USERNAME`, `COPERNICUSMARINE_SERVICE_PASSWORD` | a free Copernicus Marine account, for tide constants |
| Variable | `R2_BUCKET` | the bucket's name |
| Variable | `PACK_URL` | the bucket's public address, ending in `/` |

## Running it by hand

```
pip install -r requirements.txt
python3 area_pack/build_area_pack.py site --areas n50w002
python3 area_pack/areas.py          # every area and the sources it gets
python3 area_pack/make_grid.py --sizes areas.json
                                    # regroup the packs by the real sizes in
                                    # the published list (saved from the
                                    # bucket); the next run publishes them
python3 area_pack/add_inland.py --sizes areas.json
                                    # then fill the inland gaps again
                                    # (make_grid.py writes the coast
                                    # squares only)
python3 -m unittest discover tests  # the tests (no downloads)
```

## Licences

The code is all rights reserved: see `LICENSE`. It may be viewed
here but not copied, changed or shared without permission.

The data in the packs comes under each source's
own terms, listed in every pack's credits and on the bucket's `index.html`.
The OpenStreetMap-derived layers are offered under the Open Database
Licence 1.0 (`area_pack/site/odbl.html`).
