// Lists the tide gauges round the North West Shelf for make_gauge_fix.py,
// with each gauge's waves and whether its owner allows commercial use.
// Needs: npm install --ignore-scripts @neaps/tide-database
import { allStations } from "@neaps/tide-database";

const other = { LAMBDA2: "LDA2" };
const out = allStations
  .filter((s) => s.latitude > 46 && s.latitude < 63 && s.longitude > -16
    && s.longitude < 13 && s.source?.name === "TICON-4")
  .map((s) => ({
    id: s.id.replace("ticon/", ""),
    lat: s.latitude,
    lon: s.longitude,
    commercial: s.license?.commercial_use === true,
    years: s.epoch ? Number(s.epoch.end.slice(0, 4))
      - Number(s.epoch.start.slice(0, 4)) : 0,
    waves: Object.fromEntries(s.harmonic_constituents.map((h) => {
      const n = h.name.toUpperCase();
      return [other[n] ?? n, [h.amplitude, h.phase]];
    })),
  }));
console.log(JSON.stringify(out));
