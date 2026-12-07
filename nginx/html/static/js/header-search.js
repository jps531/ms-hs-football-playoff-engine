// The header's team search on the pages outside the app (About, the 404 page): the same box as the
// app's header (combobox.js), finding this season's teams. A pick opens the team's region standings,
// or for a team with no region, its class's map that season, as the app's header does. The teams load
// the first time the box is used, so a page nobody searches from asks the API for nothing.

import { combobox } from "./combobox.js";
import { resultPlace } from "./search.js";
import { buildPath, slugify } from "./routes.js";

const API = "/api/v1";

async function getJSON(path) {
  const res = await fetch(API + path, { headers: { Accept: "application/json" } });
  if (!res.ok) throw new Error(`${res.status} ${path}`);
  return res.json();
}

/** Where a picked team's link goes: its region's standings, or (an independent) its class's map. */
export function teamHref(team, season) {
  if (team.region == null) {
    return buildPath({ page: "regions", clazz: team.class_, view: "map", season, team: slugify(team.school) }, { currentSeason: season });
  }
  return buildPath({ page: "region", clazz: team.class_, region: team.region, team: slugify(team.school) }, { currentSeason: season });
}

const form = typeof document !== "undefined" ? document.getElementById("team-search")?.closest("form") : null;
if (form) {
  let teams = [];
  let season = null;
  let loading = null;
  const box = combobox(form, () => teams, (team, input) => {
    input.value = "";
    location.href = teamHref(team, season);
  }, { meta: resultPlace });
  const load = () => {
    loading ??= (async () => {
      const seasons = (await getJSON("/seasons")).map((r) => r.season).sort((a, b) => b - a);
      season = seasons[0];
      teams = (await getJSON(`/teams?season=${season}`)).filter((t) => t.class_ != null);
      if (document.activeElement === box.input && box.input.value.trim()) box.update();
    })().catch(() => { loading = null; }); // tried again the next time the box is used
  };
  box?.input.addEventListener("focus", load);
  box?.input.addEventListener("input", load);
}
