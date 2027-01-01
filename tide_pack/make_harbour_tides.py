"""Work out the harbours' own tides along each river, for harbour_tides.py.

Plain English: rivers.py and rivers_europe.py draw each river as a line of
points and say at which of them the tide is known, from a gauge
(make_river_gauges.py), from the sea beside it, or from a river like it.
Between two of those the tide goes gradually from one to the other, by
distance. The line is then cut into stretches short enough that the tide is
much the same along each, and every stretch becomes a "harbour" in
gauges/rivers_and_harbours.json with circles that cover it.

Usage: python3 tide_pack/make_harbour_tides.py SFTIDE_DIR
where SFTIDE_DIR holds the squares' corrected tides (gauge_fix.py's output).
"""

import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build_tides  # noqa: E402
import gauge_fix  # noqa: E402
import harbour_tides  # noqa: E402
import make_river_gauges as river  # noqa: E402
import rivers  # noqa: E402
import rivers_europe  # noqa: E402

RIVERS = rivers.RIVERS + rivers_europe.RIVERS
CREDIT = ("Tides in rivers and harbours: Environment Agency flood and river "
          "level data from the real-time data API (Beta), and SEPA data, "
          "(c) Scottish Environment Protection Agency and database right "
          "2026, all rights reserved; both under the Open Government "
          "Licence v3.0. TICON-4 (Hart-Davis et al., "
          "doi.org/10.17882/109129) and (c) Kartverket, the Norwegian "
          "Mapping Authority, Hydrographic Service, both CC BY 4.0. "
          "Changed for this pack.")
SPACING = 0.6  # km between circles along a river, or less for narrow ones
TURN, SCALE, REST = 5.0, 0.06, 0.25  # how much the tide may change along a
# stretch: the main wave's degrees (2 minutes each) and size, and the sum of
# all the waves' changes in metres
SEA_WITHIN = 30  # km


class Tides:
    """What rivers.py's points can ask for."""

    def __init__(self, sea, gauges):
        self.names, _, self.lats, self.lons, self.waves = sea
        self.gauges = {(g["kind"], *g["place"]): g for g in gauges}
        self.lowest = {}

    def sea(self, lat, lon):
        d = river.km(lat, lon, self.lats, self.lons)
        if d.min() > SEA_WITHIN:
            raise ValueError(f"no sea near {lat}, {lon}")
        return self.waves[d.argmin()].astype(complex)

    def gauge(self, *which):
        w = self.gauges[which]["waves"]
        return np.array([w[n][0] * np.exp(-1j * np.radians(w[n][1]))
                         for n in self.names])

    def like(self, lat, lon, mouth, which, part):
        """The sea's here, changed as much as from [mouth] to the gauge."""
        sea = self.sea(*mouth)
        big = np.abs(sea) > .004
        r = np.where(big, self.gauge(*which) / np.where(big, sea, 1), 1)
        r = np.where(r == 0, 1, r)
        return self.sea(lat, lon) * np.exp(
            part * (np.log(np.clip(np.abs(r), .3, 3)) + 1j * np.angle(r)))

    def at(self, lat, lon, tide):
        if tide is None or tide[0] == "low":
            return None
        if tide[0] == "sea":
            return self.sea(*(tide[1:] or (lat, lon)))
        if tide[0] == "waves":
            waves = self.sea(lat, lon)  # for any it doesn't have
            for n, (metres, late) in tide[1].items():
                waves[self.names.index(n)] = metres * np.exp(
                    -1j * np.radians(late))
            return waves
        if tide[0] == "like":
            return self.like(lat, lon, tide[1:3], tide[3:6], tide[6])
        return self.gauge("U" if tide[0] == "D" else tide[0], *tide[1:3])


    def mean(self, lat, lon, tide):
        """How far the mean level is above what heights count from there."""
        if tide[0] not in "FUD":
            return self.lowest[(lat, lon)]
        kind = "U" if tide[0] == "D" else tide[0]
        sea, lowest = self.gauges[(kind, *tide[1:3])]["mean"]
        if tide[0] == "U" or "sea" in tide:
            return sea
        if len(tide) > 3:  # a second gauge says how low the river falls
            its_sea, its_lowest = self.gauges[("F", *tide[3:])]["mean"]
            return sea - its_sea + its_lowest
        return lowest

    def find_lowest(self, rivers):
        """How far the lowest tide is below the mean, at each point of the
        [rivers] that has no gauge of ours."""
        points = [p for _, _, line in rivers for p in line
                  if p[3] and p[3][0] not in "FUD"]
        # A river "like" another may not empty as that one does, so its
        # heights count from the lowest tide of the sea beside it.
        waves = np.array([self.sea(*p[:2]) if p[3][0] in ("like", "low")
                          else self.at(*p[:2], p[3]) for p in points])
        lat = np.array([p[0] for p in points])
        for degree in np.unique(lat.round()):  # it hardly changes with this
            at = np.flatnonzero(lat.round() == degree)
            low = build_tides.lowest_astronomical_tide(
                np.zeros(len(at)), np.abs(waves[at]).T,
                np.mod(-np.degrees(np.angle(waves[at])), 360).T,
                self.names, degree)
            self.lowest.update({points[i][:2]: float(-z)
                                for i, z in zip(at, low)})


def along(points, metres, tides):
    """[(lat, lon, name, waves, mean level)] every few hundred metres."""
    place = np.array([p[:2] for p in points], float)
    known = [tides.at(*p[:2], p[3]) for p in points]
    if known[0] is None or known[-1] is None:
        raise ValueError(f"{points[0][2]}: the ends must be known")
    if len(points) == 1:
        return [(*place[0], points[0][2], known[0], tides.mean(
            *points[0][:2], points[0][3]))]
    leg = [river.km(*a, *b) for a, b in zip(place, place[1:])]
    dist = np.r_[0, np.cumsum(leg)]
    at = [i for i, k in enumerate(known) if k is not None]
    low = [i for i, p in enumerate(points) if p[3]]
    means = [tides.mean(*points[i][:2], points[i][3]) for i in low]
    step = min(SPACING, metres / 1000 * .8)
    out = []
    for x in np.linspace(0, dist[-1],
                         max(2, int(np.ceil(dist[-1] / step)) + 1)):
        here = [np.interp(x, dist, place[:, i]) for i in (0, 1)]
        waves = sum(np.interp(x, dist[at], np.eye(len(at))[i]) * known[a]
                    for i, a in enumerate(at))
        out.append((*here, points[np.abs(dist - x).argmin()][2], waves,
                    float(np.interp(x, dist[low], means))))
    return out


def stretches(steps, m2):
    """The line cut where the tide has changed enough to matter."""
    out = [[steps[0]]]
    for s in steps[1:]:
        first = out[-1][0][3]
        r = s[3][m2] / first[m2]
        if (abs(np.degrees(np.angle(r))) > TURN or abs(abs(r) - 1) > SCALE
                or np.abs(s[3] - first).sum() > REST
                or abs(s[4] - out[-1][0][4]) > REST):
            out.append([])
        out[-1].append(s)
    return out


def make(tides):
    m2 = tides.names.index("M2")
    tides.find_lowest(RIVERS)
    parts = [(metres, part) for _, metres, points in RIVERS
             for part in stretches(along(points, metres, tides), m2)]
    middle = [part[len(part) // 2] for _, part in parts]
    waves = np.array([m[3] for m in middle])
    amp, g = np.abs(waves), np.mod(-np.degrees(np.angle(waves)), 360)
    return [{"name": middle[i][2],
             "area": [[round(float(a), 4), round(float(b), 4), metres]
                      for a, b, *_ in part],
             "z0": round(middle[i][4], 3),
             "waves": {n: [round(float(a), 4), round(float(p), 1)]
                       for n, a, p in zip(tides.names, amp[i], g[i])}}
            for i, (metres, part) in enumerate(parts)]


def main():
    with open(river.GAUGES) as f:
        gauges = json.load(f)["gauges"]
    with open(river.PUBLISHED) as f:
        gauges += json.load(f)["gauges"]
    done = make(Tides(river.sea_table(sys.argv[1]), gauges))
    with open(harbour_tides.HARBOURS, "w") as f:
        f.write('{"credit": ' + json.dumps(CREDIT) + ',\n"harbours": [\n'
                + ",\n".join(json.dumps(h) for h in done) + "\n]}\n")
    print(f"{len(RIVERS)} rivers and harbours in {len(done)} "
          f"stretches, {sum(len(h['area']) for h in done)} circles")


if __name__ == "__main__":
    main()
