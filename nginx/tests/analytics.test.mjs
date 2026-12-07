import { test } from "node:test";
import assert from "node:assert/strict";
import {
  campaignTags, withoutCampaignTags, urlWithoutClickIds, withoutClickIds, startAnalytics, keepCampaignTags, track,
} from "../html/static/js/analytics.js";

test("an arrival link's campaign tags are picked out, and taken off the rest of its query string", () => {
  const search = "?team=raleigh&utm_source=facebook&utm_medium=social&odds=tossup";
  assert.deepEqual(campaignTags(search), [["utm_source", "facebook"], ["utm_medium", "social"]]);
  assert.equal(withoutCampaignTags(search), "?team=raleigh&odds=tossup");
  assert.equal(withoutCampaignTags("?utm_source=facebook"), "");
  assert.deepEqual(campaignTags(""), []);
});

test("ad-click IDs never leave the browser, in their own fields or inside a URL", () => {
  assert.equal(
    urlWithoutClickIds("https://mshsfootball.com/standings/3a/6?utm_source=facebook&fbclid=IwAR1&gclid=x"),
    "https://mshsfootball.com/standings/3a/6?utm_source=facebook",
  );
  assert.equal(urlWithoutClickIds("$direct"), "$direct");
  assert.equal(urlWithoutClickIds(42), 42);
  const props = withoutClickIds({
    fbclid: "IwAR1", gclid: "x", utm_source: "facebook", $current_url: "https://mshsfootball.com/?fbclid=IwAR1", $browser: "Chrome",
  });
  assert.deepEqual(props, { utm_source: "facebook", $current_url: "https://mshsfootball.com/", $browser: "Chrome" });
  assert.equal(withoutClickIds(undefined), undefined);
});

test("a library a content blocker stops turns counting off, without an uncaught error", async () => {
  const replaced = [];
  const realFetch = globalThis.fetch;
  globalThis.fetch = async () => ({ ok: true, json: async () => ({ posthog_key: "phc_test" }) });
  globalThis.location = { pathname: "/standings/3a/6", search: "?team=raleigh&utm_source=facebook", hash: "" };
  globalThis.history = { state: null, replaceState: (_state, _title, url) => replaced.push(url) };
  await startAnalytics("/api", () => Promise.reject(new TypeError("Failed to fetch dynamically imported module")));
  // The arrival link's campaign tags come off, as they do when the server has no key.
  assert.deepEqual(replaced, ["/standings/3a/6?team=raleigh"]);
  assert.equal(keepCampaignTags(), false);
  // Events go nowhere, and sending one is harmless.
  assert.doesNotThrow(() => track("team_picked", { from: "search" }));
  globalThis.fetch = realFetch;
  delete globalThis.location;
  delete globalThis.history;
});
