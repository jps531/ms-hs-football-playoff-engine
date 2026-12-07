import { test } from "node:test";
import assert from "node:assert/strict";
import { matchTeams, normalize } from "../html/static/js/search.js";

const T = ["Oxford", "West Oxford", "Oxford Christian", "Saltillo", "Box Elder", "St. Martin", "Lake Cormorant"]
  .map((school) => ({ school }));

test("exact match first, then prefix, then word start, then anywhere", () => {
  assert.deepEqual(matchTeams(T, "oxford").map((t) => t.school), ["Oxford", "Oxford Christian", "West Oxford"]);
  assert.deepEqual(matchTeams(T, "ox").map((t) => t.school), ["Oxford", "Oxford Christian", "West Oxford", "Box Elder"]);
});

test("case, punctuation, and extra spaces don't matter", () => {
  assert.deepEqual(matchTeams(T, "  ST  martin").map((t) => t.school), ["St. Martin"]);
  assert.equal(normalize("Ste. Geneviève"), "ste genevieve");
});

test("an empty query or no match suggests nothing; the list is capped", () => {
  assert.deepEqual(matchTeams(T, "   "), []);
  assert.deepEqual(matchTeams(T, "zzz"), []);
  assert.equal(matchTeams(T, "o", 3).length, 3);
});

test("an in-page search box is a search landmark named by its label, apart from the header's", async () => {
  const { comboboxForm } = await import("../html/static/js/combobox.js");
  const html = comboboxForm({ id: "regions-team", placeholder: "Find a team on the map" });
  assert.match(html, /^<form class="team-search team-search--page" role="search" aria-label="Find a team on the map">/);
});

test("a search result's place: its region, or its class for an independent", async () => {
  const { resultPlace } = await import("../html/static/js/search.js");
  assert.equal(resultPlace({ school: "Raleigh", class_: 3, region: 6 }), "Region 6-3A");
  assert.equal(resultPlace({ school: "Somewhere", class_: 1, region: null }), "1A Independent");
});

test("the header's search outside the app sends a team to its region, an independent to its class's map", async () => {
  const { teamHref } = await import("../html/static/js/header-search.js");
  assert.equal(teamHref({ school: "St. Martin", class_: 5, region: 8 }, 2026), "/standings/5a/8?team=st-martin");
  assert.equal(teamHref({ school: "Somewhere", class_: 1, region: null }, 2026), "/maps/regions/1a?season=2026&team=somewhere");
});
