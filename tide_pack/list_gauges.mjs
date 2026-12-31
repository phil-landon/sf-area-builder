// Lists Europe's tide gauges for make_gauge_fix.py and make_river_gauges.py,
// with each gauge's waves and whether its owner allows commercial use: those
// in TICON-4, and Norway's own (ids that start "kartverket/").
// Needs: npm install --ignore-scripts @neaps/tide-database
import { allStations } from "@neaps/tide-database";

const other = { LAMBDA2: "LDA2" };
const out = allStations
  .filter((s) => s.latitude > 27 && s.latitude < 72 && s.longitude > -32
    && s.longitude < 37 && s.harmonic_constituents?.length
    && (s.source?.name === "TICON-4" || s.id.startsWith("kartverket/")))
  .map((s) => ({
    id: s.id.replace("ticon/", ""),
    lat: s.latitude,
    lon: s.longitude,
    commercial: s.license?.commercial_use === true,
    years: s.epoch ? Number(s.epoch.end.slice(0, 4))
      - Number(s.epoch.start.slice(0, 4)) : 0,
    to: s.epoch ? Number(s.epoch.end.slice(0, 4)) : null,
    waves: Object.fromEntries(s.harmonic_constituents.map((h) => {
      const n = h.name.toUpperCase();
      return [other[n] ?? n, [h.amplitude, h.phase]];
    })),
  }));
console.log(JSON.stringify(out));
