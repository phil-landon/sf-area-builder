# Area pack builder

Builds **area packs**: one file per sailing area holding everything a
sailing app needs there with no signal, made from open data.

- a **chart**: where the land is and how deep the water is, for a route
  planner (`chart_pack/`);
- an **offline map**: land, harbours, marinas, drying areas, depth shading,
  names, buoys, beacons and lights (`area_pack/build_basemap.py`);
- **tide constants** for heights and streams, so tides can be worked out
  offline for years ahead (`tide_pack/`), with NOAA tidal current stations
  in US bays.

| | Europe | USA | Elsewhere |
|---|---|---|---|
| Land and map | OpenStreetMap via Overture Maps, OpenSeaMap | same | same |
| Depths | EMODnet + GEBCO | NOAA BlueTopo + GEBCO | GEBCO |
| Tides | Copernicus Marine North West Shelf or Iberia-Biscay-Ireland | Copernicus Marine global tide + NOAA current stations | Copernicus Marine global tide |

The areas are listed in `area_pack/areas.py`. Formats are described at the
top of `area_pack/build_area_pack.py`, `area_pack/build_basemap.py`,
`chart_pack/build_chart_pack.py` and `tide_pack/build_tides.py`.

## Where the packs go

The "Area packs" workflow (`.github/workflows/area-packs.yml`) builds every
area on the 1st of each month, or by hand, and publishes them to a public
Cloudflare R2 bucket:

```
areas.json                       the list: each area's version, size, SHA-256, place
index.html, odbl.html            credits, and the offer of the OpenStreetMap layers (ODbL)
gb/solent-<version>.sfarea.gz    a folder per country; the version is in the name,
us/puget_sound-<version>.sfarea.gz   so a published file never changes
```

New packs are uploaded first and the list last; old pack files are deleted
a week after no list names them (`area_pack/publish.py`).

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
python3 area_pack/build_area_pack.py site --areas solent
python3 area_pack/areas.py          # every area and the sources it gets
python3 -m unittest discover tests  # the tests (no downloads)
```

## Licences

The data in the packs comes under each source's
own terms, listed in every pack's credits and on the bucket's `index.html`.
The OpenStreetMap-derived layers are offered under the Open Database
Licence 1.0 (`area_pack/site/odbl.html`).
