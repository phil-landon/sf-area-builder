"""The places in an area pack (area_pack/places.py): what counts as a
marina, anchorage, fuel and so on, what is left out, places mapped twice,
and the section's format.

Run from the repo root:  python3 -m unittest discover tests
"""

import os
import sys
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "area_pack"))

import places  # noqa: E402

AREA = {"bounds": (-1.5, 50.0, 0.0, 51.0)}


def feature(oid, lon, lat, **tags):
    return {"id": oid, "lon": lon, "lat": lat,
            "tags": {k.replace("__", ":"): v for k, v in tags.items()}}


class ClassifyTest(unittest.TestCase):
    def kind(self, **tags):
        return places.classify({k.replace("__", ":"): v
                                for k, v in tags.items()})

    def test_marinas(self):
        self.assertEqual(self.kind(leisure="marina"), "marina")
        for cat in ("marina", "yacht", "marina_no_facilities",
                    "fishing;marina"):
            self.assertEqual(self.kind(seamark__type="harbour",
                                       seamark__harbour__category=cat),
                             "marina", cat)

    def test_places_not_built_or_closed_by_their_tags(self):
        for key in ("proposed", "construction", "disused", "abandoned"):
            self.assertIsNone(self.kind(leisure="marina", **{key: "yes"}),
                              key)
            self.assertEqual(self.kind(leisure="marina", **{key: "no"}),
                             "marina", key)
        self.assertIsNone(self.kind(leisure="marina",
                                    waterway="construction"))
        for key, value in (("condition", "planned_construction"),
                           ("condition", "under_construction"),
                           ("status", "not_in_use")):
            self.assertIsNone(self.kind(
                seamark__type="harbour",
                **{f"seamark__harbour__{key}": value}), value)
            self.assertIsNone(self.kind(seamark__type="harbour",
                                        **{f"seamark__{key}": value}), value)
        self.assertEqual(self.kind(seamark__type="harbour",
                                   seamark__harbour__status="private"),
                         "harbour")

    def test_places_not_built_or_closed_by_their_names(self):
        for name in ("Proposed Marina (Victoria Quays Development)",
                     "Ashton Marina (Abandoned)", "Slipway (disused)",
                     "Disused Old Lifeboat Slipway", "Defunct Boat Ramp",
                     "Ramp (Inactive)", "Muelle abandonado",
                     "ehemalige Marina Liebenwalde",
                     "ehemalige Liegestelle Sport 24h (bis 2022)",
                     "Rastplatz Fuhlendorf (dauerhaft geschlossen)",
                     "Заброшенная пристань", "Marina - planned 2030",
                     "West Marina (closed)"):
            self.assertIsNone(self.kind(leisure="marina", name=name), name)
            self.assertIsNone(self.kind(seamark__type="harbour",
                                        seamark__name=name), name)

    def test_names_that_only_hold_such_a_word_stay(self):
        for name in ("Strachan's Close Slipway", "Old Harbour",
                     "New Project Site Jambu Village", "Projeto Grael",
                     "Construction Navale Bordeaux",
                     "Constructions Mécaniques de Normandie (CMN)",
                     "Porto Arsenale La Maddalena (ex Arsenale Militare)",
                     "Ehemaliger Fischereihafen", "Ancien Port",
                     "Fuel by the abandoned pier", "Indelukket",
                     "Bar (closed in winter)", "Plannedale Marina",
                     "Судостроительный завод"):
            self.assertEqual(self.kind(leisure="marina", name=name),
                             "marina", name)
        self.assertEqual(self.kind(seamark__type="anchorage",
                                   name="Abandoned Village"), "anchorage")

    def test_harbours(self):
        self.assertEqual(self.kind(seamark__type="harbour"), "harbour")
        self.assertEqual(self.kind(seamark__type="harbour",
                                   seamark__harbour__category="fishing"),
                         "harbour")
        self.assertEqual(self.kind(harbour="yes"), "harbour")

    def test_anchorages_but_not_ones_only_for_ships(self):
        self.assertEqual(self.kind(seamark__type="anchorage"), "anchorage")
        self.assertEqual(self.kind(seamark__type="anchor_berth"),
                         "anchorage")
        self.assertEqual(self.kind(seamark__type="anchorage",
                                   seamark__anchorage__category="small_craft"),
                         "anchorage")
        for cat in ("tanker", "deep_water", "explosives", "quarantine",
                    "tanker;deep_water"):
            self.assertIsNone(self.kind(seamark__type="anchorage",
                                        seamark__anchorage__category=cat),
                              cat)
        # One category a yacht may use is enough.
        self.assertEqual(self.kind(seamark__type="anchorage",
                                   seamark__anchorage__category="tanker;"
                                   "unrestricted"), "anchorage")

    def test_fuel_for_boats_only(self):
        self.assertEqual(self.kind(waterway="fuel"), "fuel")
        self.assertEqual(self.kind(amenity="fuel", boat="yes"), "fuel")
        self.assertIsNone(self.kind(amenity="fuel"))
        self.assertIsNone(self.kind(amenity="fuel", boat="no"))
        self.assertEqual(self.kind(
            seamark__type="small_craft_facility",
            seamark__small_craft_facility__category="toilets;fuel_station"),
            "fuel")

    def test_slipways(self):
        self.assertEqual(self.kind(leisure="slipway"), "slipway")
        self.assertEqual(self.kind(
            seamark__type="small_craft_facility",
            seamark__small_craft_facility__category="slipway"), "slipway")

    def test_moorings(self):
        self.assertEqual(self.kind(seamark__type="mooring"), "mooring")
        self.assertEqual(self.kind(seamark__type="mooring",
                                   seamark__mooring__category="buoy"),
                         "mooring")
        self.assertIsNone(self.kind(seamark__type="mooring",
                                    seamark__mooring__category="dolphin"))
        self.assertEqual(self.kind(mooring="guest"), "mooring")
        self.assertEqual(self.kind(mooring="visitor"), "mooring")
        # Private berths and canal-side mooring lines are left out.
        self.assertIsNone(self.kind(mooring="private"))
        self.assertIsNone(self.kind(mooring="yes"))

    def test_services(self):
        self.assertEqual(self.kind(waterway="water_point"), "service")
        self.assertEqual(self.kind(waterway="sanitary_dump_station"),
                         "service")
        self.assertEqual(self.kind(waterway="boatyard"), "service")
        self.assertEqual(self.kind(shop="ship_chandler"), "service")
        self.assertEqual(self.kind(amenity="sanitary_dump_station",
                                   boat="yes"), "service")
        self.assertIsNone(self.kind(amenity="sanitary_dump_station"))
        self.assertEqual(self.kind(
            seamark__type="small_craft_facility",
            seamark__small_craft_facility__category="toilets;showers"),
            "service")

    def test_other_things_are_not_places(self):
        self.assertIsNone(self.kind(seamark__type="buoy_lateral"))
        self.assertIsNone(self.kind(amenity="toilets"))
        self.assertIsNone(self.kind(name="Somewhere"))
        self.assertIsNone(self.kind())

    def test_a_marina_wins_over_its_other_tags(self):
        self.assertEqual(self.kind(leisure="marina", waterway="fuel"),
                         "marina")


class PlacesTest(unittest.TestCase):
    def test_kept_tags_and_long_values(self):
        got = places.kept_tags({"name": "A", "phone": "1", "note": "x",
                                "fuel:diesel": "yes", "source": "survey",
                                "website": "w" * 500})
        self.assertEqual(set(got), {"name", "phone", "fuel:diesel",
                                    "website"})
        self.assertEqual(len(got["website"]), places.MAX_VALUE)

    def test_name_falls_back_to_the_seamark_name(self):
        self.assertEqual(places.name_of({"seamark:name": "Osborne Bay"}),
                         "Osborne Bay")
        self.assertEqual(places.name_of({"name": " A ", "seamark:name": "B"}),
                         "A")

    def test_outside_the_area_is_left_out(self):
        got = places.places(AREA, [
            feature("n1", -1.3, 50.7, leisure="slipway"),
            feature("n2", 1.0, 50.7, leisure="slipway"),
            feature("n3", -1.3, 51.5, leisure="slipway")])
        self.assertEqual([p["id"] for p in got], ["n1"])

    def test_a_marina_mapped_twice_is_one_place(self):
        got = places.places(AREA, [
            feature("n1", -1.2950, 50.7600, seamark__type="harbour",
                    seamark__harbour__category="marina"),
            feature("w10", -1.2952, 50.7601, leisure="marina",
                    name="Town Quay Marina", vhf="80")])
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["id"], "w10")
        self.assertEqual(got[0]["name"], "Town Quay Marina")
        self.assertEqual((got[0]["lon"], got[0]["lat"]), (-1.2952, 50.7601))
        self.assertEqual(got[0]["tags"]["vhf"], "80")
        self.assertEqual(got[0]["tags"]["seamark:harbour:category"],
                         "marina")

    def test_different_names_or_far_apart_stay_two_places(self):
        got = places.places(AREA, [
            feature("w1", -1.2950, 50.7600, leisure="marina", name="East"),
            feature("w2", -1.2952, 50.7601, leisure="marina", name="West"),
            feature("w3", -1.2700, 50.7600, leisure="marina")])
        self.assertEqual(len(got), 3)

    def test_mooring_buoys_and_services_are_never_merged(self):
        got = places.places(AREA, [
            feature("n1", -1.2950, 50.7600, seamark__type="mooring"),
            feature("n2", -1.2951, 50.7600, seamark__type="mooring"),
            feature("n3", -1.2950, 50.7601, waterway="water_point"),
            feature("n4", -1.2951, 50.7601, shop="ship_chandler")])
        self.assertEqual(len(got), 4)

    def test_sorted_by_kind_then_name(self):
        got = places.places(AREA, [
            feature("n3", -1.3, 50.7, leisure="slipway", name="B"),
            feature("n2", -1.2, 50.7, leisure="slipway", name="a"),
            feature("n1", -1.1, 50.7, leisure="marina", name="Z")])
        self.assertEqual([p["id"] for p in got], ["n1", "n2", "n3"])

    def test_section_reads_back_and_is_the_same_every_time(self):
        feats = [feature("n1", -1.3, 50.7, leisure="slipway", name="Ramp"),
                 feature("n2", -1.2, 50.7, leisure="marina", name="Häfen")]
        a, found = places.build(AREA, feats)
        b, _ = places.build(AREA, list(reversed(feats)))
        self.assertEqual(a, b)
        self.assertTrue(a.startswith(b"SFPLACE1"))
        meta = places.read(a)
        self.assertEqual(meta["format"], 1)
        self.assertEqual(meta["count"], 2)
        self.assertEqual(meta["kinds"], list(places.KINDS))
        self.assertEqual(meta["places"], found)
        self.assertEqual(meta["places"][0]["name"], "Häfen")
        self.assertEqual(meta["credits"], [places.CREDIT])

    def test_an_empty_section_is_still_a_section(self):
        data, found = places.build(AREA, [])
        self.assertEqual(found, [])
        self.assertEqual(places.read(data)["count"], 0)


if __name__ == "__main__":
    unittest.main()
