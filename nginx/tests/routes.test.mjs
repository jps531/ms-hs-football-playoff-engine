import { test } from "node:test";
import assert from "node:assert/strict";
import { slugify, parseLocation, buildPath } from "../html/static/js/routes.js";

test("team slugs: lowercase, punctuation dropped, words hyphenated", () => {
  assert.equal(slugify("St. Martin"), "st-martin");
  assert.equal(slugify("D'Iberville"), "diberville");
  assert.equal(slugify("St. Andrew’s"), "st-andrews");
  assert.equal(slugify("St. Andrew's"), "st-andrews");
  assert.equal(slugify("H. W. Byers"), "h-w-byers");
  assert.equal(slugify("Madison Central"), "madison-central");
});

test("path routes: class, region, landing, and anything else is not found", () => {
  assert.deepEqual(
    (({ page, clazz, region }) => ({ page, clazz, region }))(parseLocation("/standings/3a/6", "")),
    { page: "region", clazz: 3, region: 6 },
  );
  assert.equal(parseLocation("/standings/7A", "").clazz, 7); // case-insensitive
  assert.equal(parseLocation("/standings/7a/", "").page, "class"); // trailing slash
  assert.equal(parseLocation("/", "").page, "landing");
  for (const bad of ["/standings/8a", "/standings/3a/x", "/standings/3a/6/extra", "/brackets/9a", "/brackets/3a/6", "/brackets/3a/2025/1", "/standings/3a/6/2025/x", "/standings/2025", "/brackets/3a/20251", "/feedback/x", "/nope"]) {
    assert.equal(parseLocation(bad, "").page, "notfound", bad);
  }
});

test("view state comes from the query", () => {
  const r = parseLocation("/standings/3a/6", "?season=2025&week=9&odds=tossup&team=st-martin");
  assert.deepEqual([r.season, r.week, r.odds, r.team], [2025, 9, "tossup", "st-martin"]);
  assert.equal(parseLocation("/standings/3a", "?odds=bogus&week=-1").odds, null);
  assert.equal(parseLocation("/standings/3a", "?week=-1").week, null);
});

test("old query-string links are read as the page they meant", () => {
  const r = parseLocation("/", "?season=2026&class=7&region=2&team=Oxford");
  assert.deepEqual([r.page, r.clazz, r.region, r.season, r.team, r.legacy], ["region", 7, 2, 2026, "Oxford", true]);
  assert.equal(parseLocation("/", "?class=3").page, "class");
  assert.equal(parseLocation("/", "?class=9").page, "landing"); // not a class: just the landing page
});

test("canonical URLs leave defaults out", () => {
  const base = { page: "region", clazz: 3, region: 6, season: null, week: null, odds: null, team: null };
  assert.equal(buildPath(base, { currentSeason: 2026 }), "/standings/3a/6");
  assert.equal(buildPath({ ...base, season: 2026, odds: "projected" }, { currentSeason: 2026 }), "/standings/3a/6");
  assert.equal(
    buildPath({ ...base, season: 2025, week: 9, odds: "tossup", team: "st-martin" }, { currentSeason: 2026 }),
    "/standings/3a/6/2025?week=9&odds=tossup&team=st-martin",
  );
  assert.equal(buildPath({ ...base, page: "class" }, { currentSeason: 2026 }), "/standings/3a");
  assert.equal(buildPath({ ...base, page: "landing", odds: "tossup" }, { currentSeason: 2026 }), "/?odds=tossup");
});

test("a canonical URL reads back as the same route", () => {
  const url = "/standings/5a/2/2025?week=4&odds=tossup&team=leake-central";
  const [path, search] = url.split("?");
  const r = parseLocation(path, `?${search}`);
  assert.equal(buildPath(r, { currentSeason: 2026 }), url);
});

test("bracket pages: /brackets/{class}, sharing the view-state query", () => {
  const r = parseLocation("/brackets/3a", "?odds=tossup&team=st-martin");
  assert.deepEqual([r.page, r.clazz, r.odds, r.team], ["bracket", 3, "tossup", "st-martin"]);
  assert.equal(buildPath({ ...r, season: null, week: null }, { currentSeason: 2026 }), "/brackets/3a?odds=tossup&team=st-martin");
});

test("the feedback page: /feedback, with no view state in its URL", () => {
  assert.equal(parseLocation("/feedback", "").page, "feedback");
  assert.equal(parseLocation("/feedback/", "?team=raleigh").page, "feedback");
  assert.equal(parseLocation("/feedback/x", "").page, "notfound");
  assert.equal(buildPath({ ...parseLocation("/feedback", "?odds=tossup"), season: 2025 }, { currentSeason: 2026 }), "/feedback");
});

test("regions pages: /maps/regions/{class}, its season left out when it's the page's own default", () => {
  const r = parseLocation("/maps/regions/5a", "?team=greenwood");
  assert.deepEqual([r.page, r.clazz, r.team], ["regions", 5, "greenwood"]);
  // Its first address still opens it (nginx redirects it; the app writes the new one back).
  assert.deepEqual([parseLocation("/regions/5a", "").page, parseLocation("/regions/5a", "").clazz], ["regions", 5]);
  for (const bad of ["/maps/regions/8a", "/maps/regions/5a/2", "/maps/regions", "/maps", "/maps/5a", "/regions/8a", "/regions/5a/2", "/regions"]) {
    assert.equal(parseLocation(bad, "").page, "notfound", bad);
  }
  const opts = { currentSeason: 2026, regionsSeason: 2027 };
  assert.equal(buildPath({ ...r, season: 2027 }, opts), "/maps/regions/5a?team=greenwood");
  // 2026 is the current season, but not the Regions page's default: it stays in the address.
  assert.equal(buildPath({ ...r, season: 2026, team: null }, opts), "/maps/regions/5a?season=2026");
  // Compare: the second map's season and class, its class only when it isn't the first's.
  const c = parseLocation("/maps/regions/5a/compare", "?vs=2025&vsclass=4a&team=greenwood");
  assert.deepEqual([c.page, c.clazz, c.view, c.vs, c.vsClass], ["regions", 5, "compare", 2025, 4]);
  assert.equal(buildPath(c, opts), "/maps/regions/5a/compare?vs=2025&vsclass=4a&team=greenwood");
  assert.equal(buildPath({ ...c, vs: null, vsClass: 5, team: null }, opts), "/maps/regions/5a/compare");
  assert.equal(parseLocation("/maps/regions/5a", "").view, "map");
  // Timeline: every season, so no ?season= (nor Compare's fields) in its address; a team followed.
  const t = parseLocation("/maps/regions/5a/timeline", "?team=greenwood");
  assert.deepEqual([t.page, t.clazz, t.view, t.team], ["regions", 5, "timeline", "greenwood"]);
  // (The season chosen on the Season view stays, for going back to it; Compare's choices don't.)
  assert.equal(buildPath({ ...t, season: 2025, vs: 2026, vsClass: 4 }, opts), "/maps/regions/5a/timeline?season=2025&team=greenwood");
  assert.equal(parseLocation("/maps/regions/5a/history", "").page, "notfound");
  // Compare's fields stay off other pages' addresses.
  assert.equal(buildPath({ ...c, page: "class", region: null, team: null }, opts), "/standings/5a");
});

test("counties pages: /maps/counties (pick one) and /maps/counties/{county}, season and team kept", () => {
  const picker = parseLocation("/maps/counties", "");
  assert.deepEqual([picker.page, picker.county], ["counties", null]);
  const r = parseLocation("/maps/counties/jefferson-davis", "?season=2026&team=prentiss");
  assert.deepEqual([r.page, r.county, r.season, r.team], ["counties", "jefferson-davis", 2026, "prentiss"]);
  for (const bad of ["/maps/counties/hinds/history", "/maps/counties/Hinds", "/maps/counties/de--soto", "/maps/counties/5a1", "/maps/counties/hinds/compare/x"]) {
    assert.equal(parseLocation(bad, "").page, "notfound", bad);
  }
  const opts = { currentSeason: 2026, regionsSeason: 2027 };
  assert.equal(buildPath({ ...r, season: 2027, team: null }, opts), "/maps/counties/jefferson-davis");
  assert.equal(buildPath(r, opts), "/maps/counties/jefferson-davis?season=2026&team=prentiss");
  assert.equal(buildPath({ ...picker, season: 2025 }, opts), "/maps/counties?season=2025");
});

test("a county's Compare and Timeline: the second map's season on Compare, no season on Timeline", () => {
  const c = parseLocation("/maps/counties/hinds/compare", "?vs=2025&vsclass=4a&team=raymond");
  assert.deepEqual([c.page, c.county, c.view, c.vs, c.vsClass, c.team], ["counties", "hinds", "compare", 2025, null, "raymond"]);
  const opts = { currentSeason: 2026, regionsSeason: 2027 };
  assert.equal(buildPath({ ...c, vsClass: 4 }, opts), "/maps/counties/hinds/compare?vs=2025&team=raymond");
  const t = parseLocation("/maps/counties/hinds/timeline", "?season=2025");
  assert.deepEqual([t.view, t.season], ["timeline", 2025]);
  assert.equal(buildPath({ ...t, vs: 2026 }, opts), "/maps/counties/hinds/timeline?season=2025");
  // The statewide map has no views.
  assert.equal(parseLocation("/maps/counties/compare", "").county, "compare");
  assert.equal(buildPath({ ...parseLocation("/maps/counties", ""), view: "compare" }, opts), "/maps/counties");
});

test("a past season's standings and brackets: the season ends the path", () => {
  const cases = [
    ["/brackets/6a/2025", "bracket", 6, null],
    ["/standings/6a/2025", "class", 6, null],
    ["/standings/6a/1/2025", "region", 6, 1],
  ];
  for (const [path, page, clazz, region] of cases) {
    const r = parseLocation(path, "?team=south-panola");
    assert.deepEqual([r.page, r.clazz, r.region, r.season, r.team], [page, clazz, region, 2025, "south-panola"], path);
    assert.equal(buildPath(r, { currentSeason: 2026 }), `${path}?team=south-panola`);
    // The current season's year in the path is its plain address.
    assert.equal(buildPath({ ...r, season: 2026, team: null }, { currentSeason: 2026 }), path.replace("/2025", ""));
  }
  // The path's season wins over an old ?season= beside it; ?season= alone still reads (old links).
  assert.equal(parseLocation("/brackets/6a/2025", "?season=2024").season, 2025);
  assert.equal(parseLocation("/brackets/6a", "?season=2025").season, 2025);
  assert.equal(buildPath(parseLocation("/brackets/6a", "?season=2025&odds=tossup"), { currentSeason: 2026 }), "/brackets/6a/2025?odds=tossup");
  // The Maps pages keep their season in the query.
  assert.equal(buildPath(parseLocation("/maps/regions/5a", "?season=2025"), { currentSeason: 2026, regionsSeason: 2027 }), "/maps/regions/5a?season=2025");
});
