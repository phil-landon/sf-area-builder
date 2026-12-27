"""The shipping lanes file (area_pack/ship_lanes.py)."""

import gzip
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "area_pack"))

import ship_lanes  # noqa: E402

SQUARE = [[1, 50], [1.1, 50], [1.1, 50.1], [1, 50.1], [1, 50]]


def feature(key, kind, geometry, points, **tags):
    return {"id": key, "properties": {"seamark:type": kind, **tags},
            "geometry": {"type": geometry, "coordinates": points}}


def test_a_closed_way_is_one_shape():
    got = ship_lanes.records([
        feature("w7", "separation_zone", "LineString", SQUARE),
        feature("a14", "separation_zone", "MultiPolygon", [[SQUARE]]),
        feature("w8", "separation_boundary", "LineString", SQUARE),
        feature("a16", "separation_boundary", "MultiPolygon", [[SQUARE]]),
        feature("a19", "separation_zone", "MultiPolygon", [[SQUARE], [SQUARE]]),
    ])
    assert {k: [(r[0], r[1]) for r in v] for k, v in got.items()} == {
        "w7": [("zone", 1)], "w8": [("boundary", 0)],
        "r9": [("zone", 1), ("zone", 1)]}


def test_other_marks_are_left_out():
    assert not ship_lanes.records([
        feature("w1", "fairway", "LineString", [[1, 50], [2, 50]]),
        feature("w2", "recommended_track", "LineString", [[1, 50], [2, 50]]),
        feature("w3", "separation_lane", "LineString", [[1, 50]])])


def test_direction():
    key = "seamark:separation_lane:orientation"
    assert ship_lanes.direction_of({key: "215.4"}) == 215
    assert ship_lanes.direction_of({key: "360"}) == 0
    assert ship_lanes.direction_of({key: "north"}) == -1
    assert ship_lanes.direction_of({}) == -1


def test_points_come_back_and_straight_lines_are_shorter():
    line = [[1, 50], [1.05, 50.00001], [1.1, 50], [1.1, 50.2]]
    c = ship_lanes.packed(ship_lanes.simpler(line))
    assert c == [10000, 500000, 1000, 0, 0, 2000]
    # An outline ends where it began, and keeps its corners.
    assert len(ship_lanes.simpler(SQUARE)) == 5


def test_merge_keeps_each_object_once_and_the_fuller_one(tmp_path):
    part = {"w1": [["lane", 0, -1, [1, 2, 3, 4]]]}
    whole = {"w1": [["lane", 0, -1, [1, 2, 3, 4, 5, 6]]],
             "w2": [["zone", 1, -1, [0, 0, 1, 1, 2, 2]]]}
    for name, region in (("a", part), ("b", whole), ("c", part)):
        (tmp_path / name).write_text(json.dumps(region))
    out = tmp_path / "out.gz"
    ship_lanes.main(["merge", str(out), *(str(tmp_path / n) for n in "abc")])
    got = json.loads(gzip.decompress(out.read_bytes()))
    assert got["format"] == 1
    assert got["shapes"] == whole["w1"] + whole["w2"]
    assert "OpenStreetMap" in got["credit"]
