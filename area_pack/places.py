"""The places in an area pack: marinas, harbours, anchorages, fuel,
slipways, visitor moorings and boating services, from OpenStreetMap.

Plain English: an app can show these on a map with no signal, search them
by name and offer a route to one. Each place is a point with a kind, a
name and the few details a crew wants to know (phone, VHF channel,
website, berths, fuel, water and so on), copied from the OpenStreetMap
tags without changing them.

The features come from the area's OpenStreetMap extract (osm_extract.py);
classify() decides what each one is, and build() writes the pack's
"places" section.

Kinds, and the OpenStreetMap tags that make them:

  marina     leisure=marina; seamark:type=harbour with
             seamark:harbour:category marina, yacht or marina_no_facilities
  harbour    any other seamark:type=harbour; harbour=yes
  anchorage  seamark:type=anchorage or anchor_berth, except anchorages
             only for ships (tanker, deep water, explosives, quarantine,
             seaplanes)
  fuel       waterway=fuel; amenity=fuel with boat=yes; a small craft
             facility with fuel_station
  slipway    leisure=slipway; a small craft facility with slipway
  mooring    a mooring buoy (seamark:type=mooring, category buoy or none);
             mooring=guest or visitor; a small craft facility with
             visitor_berth or visitors_mooring
  service    water point, pump-out, boatyard, chandlery (waterway=
             water_point, sanitary_dump_station or boatyard,
             amenity=sanitary_dump_station with boat=yes,
             shop=ship_chandler) and the other small craft facilities
             (toilets, showers, electricity, launderette, sailmaker, boat
             hoist)

Section format (kind "places", format SFPLACE1, little-endian):
  magic  "SFPLACE1"
  uint32 n, then n bytes of UTF-8 JSON:
    {"format": 1, "built": "YYYY-MM-DD", "credits": [...], "kinds": [...],
     "count": N, "places": [
       {"id": "w123", "kind": "marina", "name": "...", "lon": -1.29512,
        "lat": 50.76123, "tags": {"phone": "...", "vhf": "80", ...}}]}
  id is the OpenStreetMap object (n node, w way, r relation), so a place
  keeps its id from one build to the next and can be looked up on
  openstreetmap.org. name may be "". tags holds only the keys in KEEP
  (and those starting with KEEP_PREFIXES), as OpenStreetMap has them.
  Places are sorted by kind, name and id, so the same data always gives
  the same bytes.

Left out: places not built yet and places closed for good (not_there()),
by their tags or by a name such as "Proposed Marina" or "Slipway
(disused)".
"""

import datetime
import json
import math
import re
import struct

MAGIC = b"SFPLACE1"
KINDS = ("marina", "harbour", "anchorage", "fuel", "slipway", "mooring",
         "service")
CREDIT = ("Places (marinas, harbours, anchorages, fuel, slipways, "
          "moorings): (c) OpenStreetMap contributors (ODbL), including "
          "OpenSeaMap tags.")

MARINA_HARBOURS = {"marina", "yacht", "marina_no_facilities"}
SHIP_ANCHORAGES = {"tanker", "deep_water", "explosives", "quarantine",
                   "sea-plane", "seaplane", "sea_plane"}
# Small craft facility categories (S-57 CATSCF, as OpenSeaMap tags them).
FACILITY_FUEL = {"fuel_station"}
FACILITY_SLIPWAY = {"slipway"}
FACILITY_MOORING = {"visitor_berth", "visitors_mooring"}
FACILITY_SERVICE = {"chandler", "boatyard", "pump-out",
                    "sewerage_pump-out_station", "drinking_water",
                    "water_tap", "showers", "toilets", "launderette",
                    "electricity", "sailmaker", "boat_hoist",
                    "refuse_bin"}
SERVICE_WATERWAYS = {"water_point", "sanitary_dump_station", "boatyard"}
GUEST_MOORINGS = {"guest", "visitor", "visitors"}
BOAT_YES = {"yes", "designated", "only"}

# The details a place card can show, copied as OpenStreetMap has them.
KEEP = {
    "name", "operator", "phone", "contact:phone", "website",
    "contact:website", "url", "email", "contact:email", "vhf",
    "contact:vhf", "opening_hours", "capacity", "access", "fee", "depth",
    "maxdraft", "maxdraught", "maxlength", "boat", "surface", "toilets",
    "shower", "drinking_water", "water_point", "electricity",
    "power_supply", "sanitary_dump_station", "internet_access", "fuel",
    "mooring", "waterway", "amenity", "shop", "seamark:harbour:category",
    "seamark:small_craft_facility:category", "seamark:anchorage:category",
    "seamark:anchor_berth:category", "seamark:mooring:category",
}
KEEP_PREFIXES = ("fuel:", "capacity:")
MAX_VALUE = 200  # characters: a stray essay in a tag doesn't bloat a pack

# Two features of one kind closer than this, with the same name or one
# without a name, are the same place mapped twice (a marina's outline
# and a harbour node inside it, say). Moorings and services are left
# alone: a field of buoys is many places, and a water point next to a
# chandlery is two.
SAME_PLACE_METRES = 300
NEVER_MERGED = {"mooring", "service"}


# Tags that say a place isn't built yet, or isn't used any more. A prefix
# instead (disused:leisure=marina) needs nothing here: such a place has no
# leisure=marina.
GONE_TAGS = ("proposed", "planned", "construction", "disused", "abandoned",
             "demolished", "removed", "razed", "ruins")
GONE_CONDITIONS = {"under_construction", "planned_construction", "ruined"}
GONE_STATUSES = {"not_in_use"}

# The same said in the name, in the languages found on the map. It counts
# only where it describes the place itself: as the first words ("Proposed
# Marina"), the last ("Muelle abandonado") or after a bracket or a dash
# ("Slipway (disused)"). "Fuel by the abandoned pier" stays. So do
# "former" and "old": many an old fishing harbour is in use today.
GONE_WORDS = (
    # English
    r"proposed|planned|under construction|not yet built|disused|abandoned|"
    r"defunct|demolished|inactive|no longer in use|permanently closed|"
    # German, Dutch
    r"geplante[rs]?|stillgelegte?[rs]?|dauerhaft geschlossen|in aanbouw|"
    r"buiten gebruik|"
    # French
    r"abandonnée?|désaffectée?|en construction|définitivement fermée?|"
    # Spanish, Portuguese, Italian
    r"abandonad[oa]|en construcción|en desuso|em construção|"
    r"desativad[oa]|abbandonat[oa]|in costruzione|dismess[oa]|"
    # Russian
    r"заброшенн(?:ый|ая|ое)|строящ(?:ий|ая|ее)ся")
GONE_NAME = re.compile(
    rf"(?:^|[(\[,:/–—]\s*|\s-\s*)(?:{GONE_WORDS})\b|"
    rf"\b(?:{GONE_WORDS})\W*$|"
    # "Closed" by itself only as all there is in the brackets: not "(closed
    # in winter)".
    r"\((?:closed|geschlossen|gesloten|fermée?|cerrad[oa]|chius[oa])\)|"
    r"^(?:former|ehemalige) (?:marina|liegestelle)\b", re.I)


def _split(value):
    return {v.strip() for v in (value or "").split(";") if v.strip()}


def not_there(tags):
    """Whether a place is not built yet, or closed for good."""
    if any(tags.get(k, "no") != "no" for k in GONE_TAGS):
        return True
    if tags.get("waterway") == "construction":
        return True
    kind = tags.get("seamark:type", "")
    for prefix in ("seamark", f"seamark:{kind}"):
        if (_split(tags.get(f"{prefix}:condition")) & GONE_CONDITIONS
                or _split(tags.get(f"{prefix}:status")) & GONE_STATUSES):
            return True
    # Nobody builds an anchorage: "Abandoned Village" is only its name.
    return (kind not in ("anchorage", "anchor_berth")
            and GONE_NAME.search(name_of(tags)) is not None)


def classify(tags):
    """The place kind for an OpenStreetMap object's tags, or None."""
    kind = _kind(tags)
    return None if kind is None or not_there(tags) else kind


def _kind(tags):
    get = tags.get
    seamark = get("seamark:type", "")
    if get("leisure") == "marina":
        return "marina"
    if seamark == "harbour":
        cats = _split(get("seamark:harbour:category"))
        return "marina" if cats & MARINA_HARBOURS else "harbour"
    if get("harbour") == "yes":
        return "harbour"
    if seamark in ("anchorage", "anchor_berth"):
        cats = _split(get(f"seamark:{seamark}:category"))
        if cats and cats <= SHIP_ANCHORAGES:
            return None
        return "anchorage"
    facilities = (_split(get("seamark:small_craft_facility:category"))
                  if seamark == "small_craft_facility" else set())
    if get("waterway") == "fuel" or facilities & FACILITY_FUEL or (
            get("amenity") == "fuel" and get("boat") in BOAT_YES):
        return "fuel"
    if get("leisure") == "slipway" or facilities & FACILITY_SLIPWAY:
        return "slipway"
    if seamark == "mooring":
        cats = _split(get("seamark:mooring:category"))
        return "mooring" if not cats or "buoy" in cats else None
    if get("mooring") in GUEST_MOORINGS or facilities & FACILITY_MOORING:
        return "mooring"
    if (get("waterway") in SERVICE_WATERWAYS
            or facilities & FACILITY_SERVICE
            or get("shop") == "ship_chandler"
            or (get("amenity") == "sanitary_dump_station"
                and get("boat") in BOAT_YES)):
        return "service"
    return None


def kept_tags(tags):
    """The tags a place keeps (KEEP and KEEP_PREFIXES), values cut to
    MAX_VALUE characters."""
    return {k: v[:MAX_VALUE] for k, v in sorted(tags.items())
            if k in KEEP or k.startswith(KEEP_PREFIXES)}


def name_of(tags):
    return (tags.get("name") or tags.get("seamark:name") or "").strip()


def _metres(a, b):
    """Rough distance between two places (fine at a few hundred metres)."""
    dy = (a["lat"] - b["lat"]) * 111_320
    dx = (a["lon"] - b["lon"]) * 111_320 * math.cos(math.radians(a["lat"]))
    return math.hypot(dx, dy)


def _better(a, b):
    """Which of two records of the same place to keep: the named one,
    then the one with more details, then the lower id (so it's stable)."""
    ka = (bool(a["name"]), len(a["tags"]))
    kb = (bool(b["name"]), len(b["tags"]))
    if ka == kb:
        return (a, b) if _id_order(a["id"]) <= _id_order(b["id"]) else (b, a)
    return (a, b) if ka > kb else (b, a)


def _id_order(i):
    return (i[:1], int(i[1:]) if i[1:].isdigit() else 0)


def merge_duplicates(items):
    """[items] with places mapped twice merged (SAME_PLACE_METRES): the
    better record keeps its position and name and gains the other's
    details it lacks."""
    out = []
    cell = SAME_PLACE_METRES / 111_320 * 2   # degrees, generous
    buckets = {}
    for p in sorted(items, key=lambda p: _id_order(p["id"])):
        if p["kind"] in NEVER_MERGED:
            out.append(p)
            continue
        bx, by = math.floor(p["lon"] / cell), math.floor(p["lat"] / cell)
        match = None
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for q in buckets.get((p["kind"], bx + dx, by + dy), []):
                    same_name = (not p["name"] or not q["name"]
                                 or p["name"].lower() == q["name"].lower())
                    if same_name and _metres(p, q) <= SAME_PLACE_METRES:
                        match = q
                        break
                if match:
                    break
            if match:
                break
        if match is None:
            buckets.setdefault((p["kind"], bx, by), []).append(p)
            out.append(p)
            continue
        keep, drop = _better(match, p)
        merged = dict(drop["tags"])
        merged.update(keep["tags"])
        # Update the record already in the list and the bucket in place.
        match.update({**keep, "tags": dict(sorted(merged.items()))})
    return out


def places(area, features):
    """The places among [features] (as osm_extract.load gives them) inside
    the area's bounds, duplicates merged, sorted."""
    w, s, e, n = area["bounds"]
    found = []
    for f in features:
        kind = classify(f["tags"])
        if kind is None:
            continue
        lon, lat = f["lon"], f["lat"]
        if not (w <= lon <= e and s <= lat <= n):
            continue
        found.append({"id": f["id"], "kind": kind,
                      "name": name_of(f["tags"]),
                      "lon": round(lon, 5), "lat": round(lat, 5),
                      "tags": kept_tags(f["tags"])})
    found = merge_duplicates(found)
    found.sort(key=lambda p: (KINDS.index(p["kind"]), p["name"].lower(),
                              _id_order(p["id"])))
    return found


def build(area, features):
    """The pack's places section for [area]: (bytes, list of places)."""
    found = places(area, features)
    meta = {
        "format": 1,
        "built": datetime.date.today().isoformat(),
        "credits": [CREDIT],
        "kinds": list(KINDS),
        "count": len(found),
        "places": found,
    }
    body = json.dumps(meta, ensure_ascii=False,
                      separators=(",", ":")).encode()
    counts = {k: sum(1 for p in found if p["kind"] == k) for k in KINDS}
    print("places:", len(found), {k: v for k, v in counts.items() if v},
          f"{len(body) // 1024} KB")
    return MAGIC + struct.pack("<I", len(body)) + body, found


def read(section):
    """The JSON of a places section (for checks and tests)."""
    if section[:8] != MAGIC:
        raise ValueError("not a places section")
    n, = struct.unpack_from("<I", section, 8)
    return json.loads(section[12:12 + n])
