// 2026 interim UI: pick a class, pick a region, read that region's race.
// The path says what you're looking at and the query how (see routes.js):
//   /standings/7a           every region in 7A
//   /standings/7a/2         Region 2-7A
//   /brackets/7a            the 7A playoff bracket
//   /brackets/7a/2025       a past season's (the season ends the path)
//   ?week=9&odds=tossup&team=oxford
// Defaults stay out of the URL, so a link to "now" is just the path.
// Moving between pages pushes history; changing the season, week, odds
// mode, or picked team replaces it, so Back goes to the previous page.

import { escapeHtml as esc, formatPct, isCertain, recordText, shortDate, gameDate, calculatedSpan, kickoffText, centralDay } from "./format.js";
import {
  oddsCell, provenance, statusBadges, teamMark, matchupHelmets, teamLabel, scenarioCard, classScrubber, chevronIcon,
  ODDS_MODES, modeLabel, tableMode, infoButton, gameCard, gameLabel, reportButtons, outcomeScenarioCard, whyTies, breadcrumbs,
  conditionGroups, allOfConditions, conditionsThen, championBanner, finalNote, championLine, venueName,
  SHARE_ICON, shareShot, bracketShotText, regionShotText,
} from "./components.js";
import { combobox, comboboxForm } from "./combobox.js";
import { resultPlace } from "./search.js";
import {
  SHARE_VIEWS, SHARE_VERSIONS, SHARE_THEMES, shareVersions, shareDefaults, bracketImagePath, bracketImageName,
  REGION_MODES, regionModes, regionShareDefaults, regionImagePath, regionImageName, regionImageLabel,
  regionIndexPath, regionPages, regionImages, teamPages, teamImages, teamImagePath, teamImageName, teamImageLabel,
  bracketImageLabel, SHARE_LAYOUTS, shownImage,
} from "./share.js";
import { FRONT_PAGE_URL, LANDING_FALLBACK, isFrontPage } from "./landing.js";
import { mountTurnstile, removeTurnstile, resetTurnstile, turnstileToken } from "./turnstile.js";
import { CLASSES, FORMER_SLUGS, slugify, parseLocation, buildPath } from "./routes.js";
import { countiesShareModel, regionsShareModel } from "./mapshare.js";
import { regionsFile, pickOption, compareDefault, spanWords, viewTitle, regionsPage, regionsTitle, teamRegionsTitle, seasonsLabel, wireRegionsMap, place as regionPlace, mapsViews, comparePage, notOnMapHtml, timelinePage, timelineSeasons, timelineSpan, countyPage, countyLayer, countyHome, countiesPage, countiesPath, countyTitle, countyCounts, schoolsCount, hoverSpot, countyMark, countShade, countyJumpHtml, timelineSteps, countyComparePage, countyTimelinePage, namesIn, nameIn, mergeSameSeasons, countySeasonKey } from "./regions.js";
import { startAnalytics, track, keepCampaignTags, campaignTags } from "./analytics.js";
import {
  CATEGORIES, MESSAGE_MAX, NOTE_MAX, MIN_FILL_MS, feedbackProblem, feedbackBody, scoreProblem, scoreBody, dateProblem, dateBody,
  locationChoices, locationProblem, locationBody,
  playoffScoreProblem, playoffScoreBody, submissionError,
} from "./feedback.js";
import {
  sideLabel, layoutResults, occupants, lockedTeam, gameState, hosting, matchups as gameMatchups,
  teamInGame, opponentsFor, pathGames, bracketStructure, positionName, treeColumns, treeLayout, roundPicks, shownFirst, byeSide, pathTo,
  matchupWays, championOdds, projectedChampion, hostRule, hostReason, championshipHome, gameHelmets, teamInGameHelmet,
} from "./bracket.js";
import {
  outcomeCards, insightCards, oddsFor, hasProjectedOdds, completeScenarioCards, seedNeeds, allOf, seedsTogether,
} from "./scenarios.js";
import {
  standingPositions, positionLabels, playoffPath, regionGames, displayOrder, regionComplete, snapshotDate, pickWeek,
  orient, byDay, teamSchedule, tieHeading, settledSeed, seedsSettled, bracketOddsOpen, playoffStatus,
} from "./standings.js";

const API = "/api/v1";
const STORE = { clazz: "mshsf.class", odds: "mshsf.odds" };

const app = document.getElementById("app");
const scrubberHost = document.getElementById("scrubber");
const teamSearch = document.getElementById("team-search");
const contextBar = document.getElementById("context-bar");
const scrubberBar = document.querySelector(".scrubber-bar");
const classToggle = scrubberBar?.querySelector(".scrubber-bar__toggle");

// --------------------------------------------------------------- data

const cache = new Map();
function getJSON(path) {
  if (!cache.has(path)) {
    const request = fetch(API + path, { headers: { Accept: "application/json" } }).then((res) => {
      if (!res.ok) {
        const err = new Error(`${res.status} ${path}`);
        err.status = res.status;
        throw err;
      }
      return res.json();
    });
    // Don't cache failures: a later navigation should retry.
    request.catch(() => cache.delete(path));
    cache.set(path, request);
  }
  return cache.get(path);
}

async function seasons() {
  const rows = await getJSON("/seasons");
  const list = rows.map((r) => r.season).sort((a, b) => b - a);
  if (!list.length) throw Object.assign(new Error("no seasons"), { status: 404 });
  return list;
}

/** school -> team metadata (colors, class, region) for the season. */
async function teamsBySchool(season) {
  try {
    const rows = await getJSON(`/teams?season=${season}`);
    return Object.fromEntries(rows.map((t) => [t.school, t]));
  } catch {
    return {}; // identity is a nicety; marks fall back to initials
  }
}

function today() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/** The Sunday closing the Monday-Sunday week that contains an ISO date. */
function weekEnd(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  const date = new Date(Date.UTC(y, m - 1, d));
  date.setUTCDate(date.getUTCDate() + ((7 - date.getUTCDay()) % 7));
  return date.toISOString().slice(0, 10);
}

/**
 * Played weeks for the season (and class, so 1A-4A / 5A-7A playoff rounds
 * label correctly), oldest first: [{ week, label, firstDate, lastDate, end }].
 * A game day counts once it's over: today's games don't, since their
 * results only reach the numbers in the next morning's update.
 */
async function playedWeeks(season, clazz) {
  let dates;
  try {
    ({ dates } = await getJSON(`/seasons/${season}/dates${clazz ? `?class=${clazz}` : ""}`));
  } catch {
    return [];
  }
  const now = today();
  // Each playoff round's day (the one with the most games), for a score report's date.
  const rounds = {};
  for (const d of dates) if (d.round && (!rounds[d.round] || d.num_games > rounds[d.round].num_games)) rounds[d.round] = d;
  roundDays.set(`${season}:${clazz}`, Object.fromEntries(Object.entries(rounds).map(([k, d]) => [k, d.date])));
  const weeks = new Map();
  for (const d of dates) {
    if (d.kind !== "games" || d.date >= now) continue;
    const prev = weeks.get(d.week);
    weeks.set(d.week, {
      week: d.week, label: d.description, firstDate: prev?.firstDate ?? d.date, lastDate: d.date, end: weekEnd(d.date),
    });
  }
  return [...weeks.values()].sort((a, b) => a.week - b.week);
}

// Each playoff round's scheduled day ("first_round" -> "2026-11-06"), per season and class (playedWeeks).
const roundDays = new Map();

// The newest snapshot seen per season and class. A week whose games haven't
// reached an update yet would only reload the same numbers, so the week list
// stops at the week this snapshot covers.
const latestAsOf = new Map();

/** Note the latest snapshot (when `date` was null) and trim weeks past it. */
function weeksUpToLatest(ctx, weeks, date, asOf) {
  const key = `${ctx.season}:${ctx.clazz}`;
  if (!date && asOf) latestAsOf.set(key, asOf);
  const latest = latestAsOf.get(key);
  return latest ? weeks.filter((w) => w.firstDate <= latest) : weeks;
}

// ------------------------------------------------------------- routing

function readRoute() {
  return { ...parseLocation(location.pathname, location.search), teamName: null };
}

let route = readRoute();
let currentSeason = null; // newest season, known once /seasons loads

/**
 * URL for the current route with some fields changed (null removes one).
 * `team` is a school name; the URL carries its slug. The landing page keeps
 * its "/" for view-state changes and only leaves it to change class or region.
 */
function hrefWith(changes) {
  const next = { ...route, ...changes };
  const moving = "clazz" in changes || "region" in changes;
  let page = next.page;
  if (!("page" in changes)) {
    if (route.page === "landing" && !moving) page = "landing";
    else if (route.page === "bracket" && !next.region) page = "bracket";
    else if (route.page === "regions" && !next.region) page = "regions";
    else if (route.page === "counties" && !("clazz" in changes)) page = "counties";
    else page = next.region ? "region" : "class";
  }
  const teamName = "team" in changes ? changes.team : route.teamName;
  return buildPath({ ...next, page, team: teamName ? slugify(teamName) : null }, { currentSeason, regionsSeason: regionsDefault });
}

/** Go to another page (push) or change how this one is shown (replace). */
async function navigate(url, { scroll = false, replace = false } = {}) {
  const key = focusKey(document.activeElement);
  if (replace) history.replaceState(null, "", url);
  else history.pushState(null, "", url);
  const token = renderToken + 1;
  await render();
  if (token !== renderToken) return;
  // Go to the top once the new page is in (not while the old one is still showing).
  if (scroll) window.scrollTo(0, 0);
  settleFocus(replace ? key : null);
}

// ------------------------------------------------------------- focus
// Rendering replaces the page's markup, and with it whatever had focus,
// which would drop a keyboard or screen reader user back at the top of the
// document. So after a change to how this page is shown, focus returns to
// the same control (its replacement) and the change is announced; after
// moving to another page, focus goes to the new page's heading.

// How the reader last used the page: a tap or a click, or keys. A dropdown changed by tap or click isn't
// focused again after the render: on phones, focusing a dropdown opens it again.
let byPointer = false;
document.addEventListener("pointerdown", () => { byPointer = true; }, true);
document.addEventListener("keydown", () => { byPointer = false; }, true);

/** A selector that finds an element's replacement after a re-render, or null. */
function focusKey(el) {
  if (!el || el === document.body || !el.isConnected) return null;
  const attr = (name) => `[${name}="${CSS.escape(el.getAttribute(name))}"]`;
  // Compare's two maps each have a season and a class picker: which map's, too.
  if (el.matches("[data-control][data-side]")) return `${attr("data-control")}${attr("data-side")}`;
  if (el.matches("[data-control]")) return attr("data-control");
  if (el.matches(".row-toggle[data-team]")) return `.row-toggle${attr("data-team")}`;
  if (el.matches("[data-class]")) return `.scrubber ${attr("data-class")}`;
  if (el.matches("[data-nav]")) return `${el.closest(".tab-bar") ? ".tab-bar" : ".site-nav"} ${attr("data-nav")}`;
  return el.id ? `#${CSS.escape(el.id)}` : null;
}

/**
 * Put focus where it belongs once a render is in: the replacement of the
 * control `key` names (a view change), else the page's heading (a new page).
 * Focus a render already placed (the team row the search jumped to), and
 * focus inside an open sheet, stay where they are.
 */
function settleFocus(key) {
  const active = document.activeElement;
  if (document.querySelector("dialog[open]")) return;
  if (active && active !== document.body && active !== app && app.contains(active)) return;
  const same = key && document.querySelector(key);
  if (same) {
    // (Tapped or clicked: nothing is focused, and the page stays where it is.)
    if (!(same.tagName === "SELECT" && byPointer)) same.focus({ preventScroll: true });
    if (key.startsWith("[data-control")) announce(contextText());
    return;
  }
  const heading = app.querySelector("h1");
  if (heading) {
    heading.setAttribute("tabindex", "-1");
    heading.focus({ preventScroll: true });
  } else {
    app.focus({ preventScroll: true });
  }
  if (key) announce(contextText());
}

/** What's on screen in a sentence for screen readers: the context bar's words. */
function contextText() {
  return contextBar.querySelector(".context-bar__inner").textContent.replace(/\s*·\s*/g, ", ").replace(/\s+/g, " ").trim();
}

/** Say something through the page's status region (index.html's #app-status). */
function announce(text) {
  const region = document.getElementById("app-status");
  if (!region || !text) return;
  region.textContent = "";
  // A fresh node a moment later, so the same words twice are still read.
  setTimeout(() => { region.textContent = text; }, 50);
}

/** The school a `team` value names: its slug, or the name itself (old links). */
function resolveTeam(value, index) {
  if (!value) return null;
  const schools = Object.keys(index);
  const found = schools.find((s) => slugify(s) === value) ?? (value in index ? value : null);
  // A link from before a school's new name: the same school, under the name it goes by this season.
  return found ?? (FORMER_SLUGS[value] in index ? FORMER_SLUGS[value] : null);
}

/**
 * Rewrite the address bar to the canonical URL for what's on screen (old
 * query-string links, team names instead of slugs, a spelled-out default)
 * without adding a history entry.
 */
function canonicalize(season) {
  const storedOdds = stored(STORE.odds, (v) => v in ODDS_MODES);
  const canonical = buildPath({
    ...route,
    season,
    odds: route.odds ?? storedOdds,
    team: route.teamName ? slugify(route.teamName) : null,
  }, { currentSeason });
  // An arrival link's campaign tags stay until analytics has counted them (analytics.js).
  const tags = keepCampaignTags() ? campaignTags(location.search) : [];
  const withTags = tags.length
    ? `${canonical}${canonical.includes("?") ? "&" : "?"}${new URLSearchParams(tags)}`
    : canonical;
  if (withTags !== location.pathname + location.search) history.replaceState(null, "", withTags);
}

function stored(key, valid) {
  try {
    const v = localStorage.getItem(key);
    return valid(v) ? v : null;
  } catch {
    return null;
  }
}
function store(key, value) {
  try { localStorage.setItem(key, String(value)); } catch { /* storage unavailable */ }
}

// The team picked in each class, per season ("2025:3" -> "Oxford"), kept for the visit. Picking a
// team anywhere in a class records it, and only clearing the pick ("Show every team", or picking the
// team again) forgets it. So coming back to a class shows its team again, and another class has its own.
const PICKS = "mshsf.picks";
const picks = (() => {
  try {
    const saved = JSON.parse(sessionStorage.getItem(PICKS));
    return saved && typeof saved === "object" && !Array.isArray(saved) ? saved : {};
  } catch {
    return {};
  }
})();
/** The team picked in `clazz` this season (or `season`), or null. */
function pickedTeam(clazz, season = route.season ?? currentSeason) {
  return picks[`${season}:${clazz}`] ?? null;
}
function setPick(clazz, team) {
  const key = `${route.season ?? currentSeason}:${clazz}`;
  if (team) picks[key] = team;
  else delete picks[key];
  try { sessionStorage.setItem(PICKS, JSON.stringify(picks)); } catch { /* storage unavailable */ }
}

// ------------------------------------------------------------- render

/**
 * Tell search engines not to index what's on screen (a page that doesn't
 * exist, or has nothing published): nginx can only 404 addresses that are
 * malformed, so one for a region a class doesn't have is caught here.
 */
function setNoindex(on) {
  let tag = document.head.querySelector('meta[name="robots"][data-app]');
  if (!on) {
    tag?.remove();
    return;
  }
  if (!tag) {
    tag = document.createElement("meta");
    tag.name = "robots";
    tag.dataset.app = "";
    document.head.append(tag);
  }
  tag.content = "noindex";
}

let renderToken = 0;
// The Standings page last shown (its class, region, season and week), for the Maps pages' Standings link
// to go back to.
let lastStandings = null;
// Set when the team search jumps to a team, so the page scrolls to its row;
// picking a row in place leaves the scroll position alone.
let scrollToFocus = false;
async function render() {
  const token = ++renderToken;
  document.documentElement.classList.remove("is-map-full"); // a Regions map left in full screen
  // What a full-screen map covered (regions.js marks it); not every [inert], which would also wake the
  // front page's previews, whose copies of pages are only pictures.
  for (const el of document.querySelectorAll("[data-map-covered]")) {
    el.inert = false;
    delete el.dataset.mapCovered;
  }
  headerMapSearch(null);
  nextComputedAt = null;
  showComputedAt(null);
  route = readRoute();
  // Full screen stays on from one Season map to another of the same kind (a class's, a county's).
  if (route.view !== "map" || route.page !== mapsFullScreen || (route.page === "counties" && !route.county)) mapsFullScreen = false;
  setNoindex(route.page === "notfound");
  if (route.page === "notfound") {
    renderScrubber(null);
    document.body.classList.remove("is-wide");
    showContext(null);
    app.innerHTML = notice("There’s no page at this address. Pick a class above to find a region.");
    document.title = `Page not found — ${SITE}`;
    return;
  }
  const saved = Number(stored(STORE.clazz, (v) => CLASSES.includes(Number(v))));
  route.clazz ??= CLASSES.includes(saved) ? saved : CLASSES[0];
  store(STORE.clazz, route.clazz);
  // The front page has no class (and no class picker), nor a Counties page; every other page marks its class.
  renderScrubber(route.page === "landing" || route.page === "counties" ? null : route.clazz);
  if (route.page === "feedback") {
    document.body.classList.remove("is-wide");
    showContext(null);
    app.innerHTML = feedbackPage();
    document.title = `Send feedback — ${SITE}`;
    mountTurnstile(app.querySelector("[data-fb-form]"), API);
    return;
  }
  if (route.page === "regions") {
    await renderRegions(token);
    return;
  }
  if (route.page === "counties") {
    await renderCounties(token);
    return;
  }
  app.setAttribute("aria-busy", "true");
  try {
    const all = await seasons();
    currentSeason = all[0];
    // A season in the path (/brackets/3a/2019) the site doesn't have: no such page.
    if (route.seasonInPath && !all.includes(route.season)) throw Object.assign(new Error("no such season"), { status: 404 });
    const season = all.includes(route.season) ? route.season : all[0];
    route.season = season === currentSeason ? null : season;
    const index = await teamsBySchool(season);
    route.teamName = resolveTeam(route.team, index);
    // A team in another class this season (picked in another season, or on the Maps) isn't this page's.
    if (route.page !== "landing" && route.teamName && index[route.teamName] && index[route.teamName].class_ !== route.clazz) route.teamName = null;
    if (route.page !== "landing" && route.teamName && index[route.teamName]?.class_ === route.clazz) {
      setPick(route.clazz, route.teamName);
    }
    const ctx = { ...route, team: route.teamName, season, seasons: all, currentSeason };
    renderScrubber(route.page === "landing" ? null : route.clazz); // again, now that the picked team is known (the view links carry it)
    loadTeamSearch(season);
    const html = route.page === "landing" ? await landingView()
      : route.page === "bracket" ? await bracketView(ctx)
      : route.region ? await regionView(ctx) : await classView(ctx);
    if (token !== renderToken) return;
    // Re-rendering the same bracket (a team picked, odds changed) keeps each round strip where it was.
    const strip = route.page === "bracket" ? app.querySelector(".tree")?.scrollLeft ?? 0 : 0;
    if (html !== null) app.innerHTML = html;
    document.body.classList.toggle("is-wide", route.page === "bracket");
    if (route.page === "bracket") {
      const strip0 = app.querySelector(".tree");
      if (strip0) strip0.scrollLeft = strip;
      wireBracket();
      // On a phone, a bracket newly opened (another class, season, week or team) opens at the round to
      // come (openingColumn); one drawn again for anything else stays where it was.
      const opened = `${bracketData.season}:${bracketData.clazz}:${bracketData.date}:${bracketData.focus}`;
      if (opened !== bracketOpened && tree?.narrow) tree.strip.scrollLeft = openingColumn() * tree.step;
      bracketOpened = opened;
    } else {
      sheet?.close();
    }
    showContext(nextContext);
    markLineStarts();
    // The front page carries its own calculation times, whether just fetched or already on screen.
    if (route.page === "landing") {
      const d = app.querySelector(":scope > .landing")?.dataset ?? {};
      nextComputedAt = d.computedFrom ? { from: d.computedFrom, to: d.computedTo } : null;
    }
    showComputedAt(nextComputedAt);
    canonicalize(route.season);
    if (scrollToFocus && route.teamName && route.region) focusTeamRow();
    scrollToFocus = false;
  } catch (err) {
    if (token !== renderToken) return;
    showContext(null);
    setNoindex(true);
    app.innerHTML = notice(
      err?.status === 404
        ? "There’s nothing published for this yet. Try another week or season, or check back once region play is underway."
        : "This page couldn’t load right now. Please try again in a moment.",
    );
  } finally {
    if (token === renderToken) app.removeAttribute("aria-busy");
  }
  document.title = pageTitle(route.clazz, route.region, route.page);
}

// ---------------------------------------------------------- context bar
// Once the page title scrolls under the header, the class picker's pinned bar
// also says what's on screen (region, week, date, odds mode), so a screenshot
// from anywhere down the page still carries its context. It repeats the
// visible title and controls, so it's hidden from screen readers. On a phone
// the bar then folds to that line and a button that opens the picker.

let nextContext = null; // set by the view being rendered
let nextComputedAt = null; // when the shown numbers were calculated: { from, to }, set by the view
let headObserver = null;

/**
 * The context's words: the title, then the week, the date and the odds mode, dot-separated. For the
 * bar (*bar*), each dot travels with the item after it (a .seg), so on a phone the line can wrap
 * between items, never inside one, and hide the dot that starts a line (markLineStarts).
 */
function contextHtml(title, summary, mode, { bar = false } = {}) {
  const sep = '<span class="sep" aria-hidden="true">·</span>';
  const parts = [`<span class="context-bar__title">${esc(title)}</span>`];
  if (summary?.week) parts.push(`<span>${esc(summary.week)}</span>`);
  if (summary?.date) parts.push(`<span>${esc(summary.date)}</span>`);
  if (mode) parts.push(modeLabel(mode));
  if (!bar) return parts.join(sep);
  return parts.map((part, i) => (i === 0 ? part : `<span class="seg">${sep}${part}</span>`)).join("");
}

// The footer says when the numbers on screen were calculated: the real time
// the pipeline wrote them, not the time it's scheduled to start. A class's
// regions are written minutes apart, so pages showing several give a span.
function showComputedAt(span) {
  const slot = document.querySelector("[data-computed-at]");
  if (!slot) return;
  const when = calculatedSpan(span?.from, span?.to);
  slot.textContent = when ? ` These numbers were calculated ${when}.` : "";
}

function showContext(html) {
  headObserver?.disconnect();
  setScrolled(false);
  contextBar.querySelector(".context-bar__inner").innerHTML = html ?? "";
  // The context shows as soon as the page title is out of view (under the
  // header and the picker's bar), not once the whole heading block has gone.
  const head = html && app.querySelector(".region-head .title, .entry-head .title");
  if (!head) return;
  const headerH = document.querySelector(".site-header-bar").getBoundingClientRect().height;
  const pinned = headerH + (scrubberBar && !scrubberBar.hidden ? scrubberBar.getBoundingClientRect().height : 0);
  headObserver = new IntersectionObserver(([entry]) => {
    setScrolled(!entry.isIntersecting && entry.boundingClientRect.top < pinned);
  }, { rootMargin: `-${Math.round(pinned)}px 0px 0px 0px` });
  headObserver.observe(head);
}

/** The picker's bar with the context on (title scrolled away) or off; folding closes the phone's picker. */
function setScrolled(on) {
  if (!scrubberBar) return;
  scrubberBar.classList.toggle("is-scrolled", on);
  if (!on) setClassesOpen(false);
  // The context is only laid out while it shows, so where its line wraps is measured now.
  else markLineStarts();
}

/** On a phone, once scrolled: the picker opened under the context line, or closed. */
function setClassesOpen(open) {
  scrubberBar?.classList.toggle("is-open", open);
  classToggle?.setAttribute("aria-expanded", String(open));
}

classToggle?.addEventListener("click", () => {
  const open = classToggle.getAttribute("aria-expanded") !== "true";
  setClassesOpen(open);
  if (open) scrubberHost.querySelector('[aria-current="page"]')?.focus({ preventScroll: true });
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && scrubberBar?.classList.contains("is-open")) {
    setClassesOpen(false);
    classToggle?.focus();
  }
});

const SITE = "Mississippi High School Football";

// A past season's standings and bracket pages name it first ("2025 Class 3A playoff bracket"), as
// share_cards.py's titles do; route.season is null for the current one.
function pageTitle(clazz, region, page) {
  if (page === "landing") return "Mississippi High School Football Playoff Races"; // as index.html's own <title>
  const year = route.season ? `${route.season} ` : "";
  if (page === "bracket") return `${year}Class ${clazz}A playoff bracket — ${SITE}`;
  if (page === "regions") return `${regionsTitle(clazz)} — ${SITE}`;
  if (page === "counties") return `${route.countyName ? countyTitle(route.countyName) : "Counties"} — ${SITE}`;
  return region ? `${year}Region ${region}-${clazz}A playoff race — ${SITE}` : `${year}Class ${clazz}A playoff races — ${SITE}`;
}

function notice(text) {
  return `<div class="page"><p class="notice">${esc(text)}</p></div>`;
}

// ------------------------------------------------------------ scrubber

function renderScrubber(clazz) {
  // The front page has no class of its own, and its own grid of links instead.
  scrubberBar.hidden = route.page === "landing";
  scrubberHost.innerHTML = mapsKinds(classScrubber(CLASSES, clazz, classHref));
  scrubberBar.classList.toggle("is-counties", route.page === "counties");
  const current = scrubberBar.querySelector("[data-current-class]");
  if (current) current.textContent = route.page === "counties" ? "Counties" : clazz ? `${clazz}A` : "";
  setClassesOpen(false);
  syncNav();
  // Keep the selected class in view sideways; never scroll the page itself.
  const strip = scrubberHost.querySelector(".scrubber");
  const on = strip?.querySelector('[aria-current="page"]');
  if (on && (on.offsetLeft < strip.scrollLeft || on.offsetLeft + on.offsetWidth > strip.scrollLeft + strip.clientWidth)) {
    strip.scrollLeft = on.offsetLeft - (strip.clientWidth - on.offsetWidth) / 2;
  }
}

/**
 * On Maps pages, the kinds of map beside the classes (index.html draws the same from the start): on a
 * computer, "Counties" after 7A in the class picker; on a phone, where the classes fill the bar, a
 * Regions | Counties switch above them (and on a Counties page, only the switch).
 */
function mapsKinds(classes) {
  const onCounties = route.page === "counties";
  if (route.page !== "regions" && !onCounties) return classes;
  const current = (on) => (on ? ' aria-current="page"' : "");
  const counties = esc(hrefWith({ page: "counties", county: null, team: null, view: "map", vs: null, vsClass: null })); // every county, to pick one
  // (From a county, Regions keeps a picked school: its class's map opens with it.)
  const regions = esc(onCounties ? hrefWith({ page: "regions", clazz: route.clazz, county: null, team: route.teamName, view: "map", vs: null, vsClass: null }) : hrefWith({}));
  const item = `<span class="scrubber__sep" aria-hidden="true"></span><a class="scrubber__item scrubber__kind" href="${counties}" data-kind="counties"${current(onCounties)}>Counties</a>`;
  const toggle = `<nav class="maps-kinds" aria-label="Kind of map"><a class="maps-kinds__item" href="${regions}" data-kind="regions"${current(!onCounties)}>Regions</a>`
    + `<a class="maps-kinds__item" href="${counties}" data-kind="counties"${current(onCounties)}>Counties</a></nav>`;
  return toggle + classes.replace(/<\/nav>$/, `${item}</nav>`);
}

/**
 * Main nav (header links and the phone tab bar): Standings and Bracket are
 * the two views of the current class, and switching keeps the class,
 * season, week, odds mode, and the class's picked team.
 */
function syncNav() {
  const onBracket = route.page === "bracket";
  const onStandings = ["class", "region"].includes(route.page); // not the front page: it's neither
  const onRegions = route.page === "regions" || route.page === "counties";
  const known = route.page !== "notfound";
  if (onStandings) lastStandings = { clazz: route.clazz, region: route.region, season: route.season, week: route.week };
  const team = route.teamName ?? pickedTeam(route.clazz, onRegions ? currentSeason : undefined);
  let standings = { page: route.region ? "region" : "class", team };
  let bracket = { page: "bracket", region: null, team };
  if (onRegions) {
    // From the Maps: a picked team's standings (its class and region this season, which can differ from
    // the map's season); else the region last open in Standings in this class, as it was left; else the
    // class. The Maps season (2027 before it's played) isn't carried to Standings or the Bracket.
    const found = route.teamName && teamSearchSeason === (currentSeason ?? teamSearchSeason) ? teamIndex[route.teamName] : null;
    const now = found?.region != null ? found : null; // an independent has no standings to go to
    const last = lastStandings?.clazz === route.clazz ? lastStandings : null;
    const away = { season: null, week: null };
    standings = now ? { ...away, page: "region", clazz: now.class_, region: now.region, team: route.teamName }
      : last ? { ...away, page: last.region ? "region" : "class", region: last.region, season: last.season, week: last.week, team: route.teamName ? null : team }
        : { ...away, page: "class", team: route.teamName ? null : team };
    bracket = { ...away, page: "bracket", region: null, ...(now ? { clazz: now.class_, team: route.teamName } : { team: route.teamName ? null : team }) };
  }
  const targets = {
    standings: known ? hrefWith(standings) : "/standings/1a",
    bracket: known ? hrefWith(bracket) : "/brackets/1a",
    // In the Maps section already, Maps keeps the kind of map (a Counties page stays one).
    maps: !known ? "/maps/regions/1a" : route.page === "counties" ? hrefWith({ team: null })
      : hrefWith({ page: "regions", region: null, season: null, week: null, odds: null, team }),
  };
  for (const a of document.querySelectorAll("[data-nav]")) {
    const key = a.dataset.nav;
    if (key in targets) a.setAttribute("href", targets[key]);
    const current = known && (key === "bracket" ? onBracket : key === "standings" ? onStandings
      : key === "maps" ? onRegions : key === "home" && route.page === "landing");
    if (current) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
}

// Standings, Bracket and Maps links render in place, like any in-app link.
document.addEventListener("click", (e) => {
  const link = e.target.closest('[data-nav="standings"], [data-nav="bracket"], [data-nav="maps"]');
  if (!link || e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
  e.preventDefault();
  navigate(link.getAttribute("href"), { scroll: true });
});

// Another class keeps the season and week (pickWeek: the same calendar week, or its nearest earlier
// one), and shows the team picked in it, if any.
// On Maps, choosing a class yourself keeps the followed team only if it's in that class on a map shown;
// otherwise it stops following. The class picker is the whole page's: on Compare it sets both maps'
// class (a map's own picker sets only that map's), keeping their seasons.
const classHref = (clazz) => {
  // From a Counties page, a class opens its regions (the season kept, no team followed).
  if (route.page === "counties") return hrefWith({ page: "regions", clazz, region: null, county: null, team: null, view: "map" });
  if (route.page !== "regions" || !regionsState) return hrefWith({ clazz, region: null, team: pickedTeam(clazz) });
  const team = regionsState.teamClasses?.has(clazz) ? route.teamName : null;
  const compare = route.view === "compare" && regionsState.compare ? { vs: regionsState.compare.vs, vsClass: null } : {};
  return hrefWith({ clazz, region: null, team, ...compare });
};

scrubberHost.addEventListener("click", (e) => {
  const item = e.target.closest("[data-class], [data-kind]");
  if (!item || e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
  e.preventDefault();
  navigate(item.getAttribute("href"), { scroll: true });
});

// --------------------------------------------------------- team search
// A combobox: typing lists matching teams under the field (best first, the
// top one highlighted), arrow keys move the highlight, and Enter or a tap
// picks the highlighted team. Nothing happens until the reader commits. The
// header's search opens a team's region; the Regions page's (the same box,
// regionsFinder) picks the team on the map.

let teamSearchSeason = null;
let teamIndex = {};


/** The site's search box (combobox.js), finding teams: each result's region under its name. */
function teamCombobox(form, teams, onPick, options = {}) {
  const inPlace = () => !!form && (form.hasAttribute("data-regions-find") || (form === teamSearch?.closest("form") && !!mapSearch));
  return combobox(form, teams, onPick, () => ({
    meta: (t) => resultPlace(t), inPlace, ...(typeof options === "function" ? options() : options),
  }));
}

// While a map is in full screen, the header's search is the page's (headerMapSearch): a Season map's
// teams, picked on the map, or on a county's page, the counties. Otherwise it opens a team's standings.
let mapSearch = null; // { teams(), pick(team), words?, options? } or null
const headerSearch = teamCombobox(teamSearch?.closest("form"), () => (mapSearch ? mapSearch.teams() : Object.values(teamIndex).filter((t) => t.class_ != null)), (team, input) => {
  input.value = "";
  if (mapSearch) {
    if (!mapSearch.options) track("team_search_used", { team: team.school, from: "regions" });
    mapSearch.pick(team);
    return;
  }
  scrollToFocus = true;
  track("team_search_used", { team: team.school });
  // (From the Maps, not their season: the team's standings are this season's.)
  const away = route.page === "regions" || route.page === "counties" ? { season: null, week: null } : {};
  // An independent has no standings: its class's map, that season, shows where it was.
  if (team.region == null) {
    navigate(hrefWith({ page: "regions", clazz: team.class_, region: null, county: null, team: team.school, view: "map", vs: null, vsClass: null, season: teamSearchSeason, week: null }), { scroll: true });
    return;
  }
  navigate(hrefWith({ clazz: team.class_, region: team.region, team: team.school, ...away }), { scroll: true });
}, () => mapSearch?.options ?? {});

/**
 * The header's search as the page's (*search*: { teams(), pick(team) }, and for things other than teams,
 * *words* (its placeholder) and *options* (teamCombobox's)), or back to its own (null).
 */
function headerMapSearch(search) {
  mapSearch = search;
  if (!teamSearch) return;
  const words = search ? search.words ?? "Find a team on the map" : "Find a team";
  teamSearch.placeholder = words;
  const label = teamSearch.closest("form")?.querySelector(`label[for="${teamSearch.id}"]`);
  if (label) label.textContent = words;
}

async function loadTeamSearch(season) {
  if (!teamSearch || teamSearchSeason === season) return;
  teamSearchSeason = season;
  const index = await teamsBySchool(season);
  if (teamSearchSeason !== season) return; // another season asked for since: its list wins
  teamIndex = index;
  syncNav(); // the Maps pages' Standings and Bracket links go to the team's class and region
  if (document.activeElement === teamSearch && teamSearch.value.trim()) headerSearch?.update();
}

// ---------------------------------------------------- provenance controls
// The page's provenance line doubles as its controls: which season, through
// which week, and which odds mode. Cards repeat it as plain text.

/** A choice in a sentence: words with a dotted underline (docs/design/CONTROLS.md#dropdowns). */
function select(name, label, options, selected) {
  return `<label class="inline-select"><span class="visually-hidden">${esc(label)}</span><select data-control="${name}">${optionsHtml(options, selected)}</select></label>`;
}

/** A choice on its own, beside a field: a box, like Compare's (docs/design/CONTROLS.md#dropdowns). */
function boxSelect(name, label, options, selected) {
  return `<label><span class="visually-hidden">${esc(label)}</span><select class="select-box" data-control="${name}">${optionsHtml(options, selected)}</select></label>`;
}

function optionsHtml(options, selected) {
  return options.map((o) => `<option value="${esc(o.value)}"${String(o.value) === String(selected) ? " selected" : ""}>${esc(o.label)}</option>`).join("");
}

/** What the controls line shows, for the context bar: { week, date }. */
let controlsSummary = null;

function controlsLine(ctx, weeks, { asOf, mode, projectedAvailable }) {
  controlsSummary = { week: null, date: asOf ? `Updated ${shortDate(asOf)}` : null };
  const sep = '<span class="sep" aria-hidden="true">·</span>';
  const parts = [];
  parts.push(select("season", "Season", ctx.seasons.map((s) => ({ value: s, label: `${s} season` })), ctx.season));
  if (weeks.length) {
    // Without an explicit week, show the week the snapshot actually covers,
    // which can trail the calendar (e.g. before the morning recompute).
    const covered = asOf ? [...weeks].reverse().find((w) => w.firstDate <= asOf) : null;
    const chosen = ctx.week ? pickWeek(weeks, ctx.week).week : (covered ?? weeks[weeks.length - 1]).week;
    const options = [...weeks].reverse().map((w) => ({ value: w.week, label: w.label }));
    const shown = weeks.find((w) => w.week === chosen);
    parts.push(`<span class="ctl">Through ${select("week", "Through week", options, chosen)}</span>`);
    // The date is what the data actually covers. When the newest snapshot
    // predates the chosen week's games (e.g. no post-round playoff snapshot
    // was written), say so instead of implying the week's date.
    if (shown && asOf && asOf < shown.lastDate) {
      parts.push(`<span>Latest update ${esc(shortDate(asOf))}</span>`);
      controlsSummary = { week: shown.label, date: `Latest update ${shortDate(asOf)}` };
    } else if (shown) {
      parts.push(`<span>${esc(shortDate(shown.lastDate))}</span>`);
      controlsSummary = { week: shown.label, date: shortDate(shown.lastDate) };
    }
  } else if (asOf) {
    parts.push(`<span>Updated ${esc(shortDate(asOf))}</span>`);
  }
  if (projectedAvailable) {
    parts.push(`<span class="ctl ctl--mode mode--${mode}">${ODDS_MODES[mode].glyph}${select("odds", "Odds", [
      { value: "projected", label: ODDS_MODES.projected.label }, { value: "tossup", label: ODDS_MODES.tossup.label },
    ], mode)}${infoButton("mode-help", "What Projected and Toss-up mean")}</span>`);
  } else if (mode) {
    parts.push(`<span class="ctl">${modeLabel("tossup")}${infoButton("mode-help", "What Toss-up means")}</span>`);
  }
  const help = mode ? MODE_HELP : "";
  // Each separator travels with the segment after it, so a wrapped line
  // never ends on a dangling dot; one that starts a line is hidden
  // (markLineStarts), so none starts on one either.
  const segs = parts.map((part, i) => (i === 0 ? part : `<span class="seg">${sep}${part}</span>`));
  return `<p class="provenance provenance--controls">${segs.join("")}</p>${help}`;
}

/** Hide the separator of each segment that wrapped onto a new line (the controls line, the context bar). */
function markLineStarts() {
  for (const line of document.querySelectorAll(".provenance--controls, .context-bar__inner")) {
    let prev = null;
    let shift = null; // the width of the dot hidden at the start of this line, if one was
    for (const seg of line.children) {
      if (seg.classList.contains("seg")) {
        seg.classList.remove("is-line-start", "is-shifted");
        if (prev && seg.offsetTop > prev.offsetTop + prev.offsetHeight / 2) {
          seg.classList.add("is-line-start");
          // Its hidden dot still takes room: pull the segment back over it so the line starts flush...
          shift = `${seg.querySelector(".sep")?.offsetWidth ?? 0}px`;
          seg.style.setProperty("--sep-w", shift);
        } else if (shift) {
          // ...and the rest of its line with it, so no gap opens after it.
          seg.classList.add("is-shifted");
          seg.style.setProperty("--sep-w", shift);
        }
      }
      prev = seg;
    }
  }
}
let lineFrame = 0;
window.addEventListener("resize", () => {
  if (!lineFrame) lineFrame = requestAnimationFrame(() => { lineFrame = 0; markLineStarts(); });
});

const MODE_HELP = `<div class="mode-help" id="mode-help" hidden>
  <p><strong>Projected</strong> weighs every way the season can finish by how likely it is, using each team’s Elo rating and home-field advantage to set its chance of winning each game.</p>
  <p><strong>Toss-up</strong> counts every way the season can finish equally, as if each remaining game were a coin flip.</p>
  <p class="lone-link"><a href="/about">More on how the odds work</a></p>
</div>`;

app.addEventListener("change", (e) => {
  const control = e.target.closest("[data-control]");
  if (!control) return;
  const value = control.value;
  track(`${control.dataset.control}_changed`, { value });
  if (control.dataset.control === "season") {
    // The team stays picked (it's dropped if it isn't in the class that season), or the one picked
    // before in that season.
    navigate(hrefWith({ season: Number(value), week: null, team: pickedTeam(route.clazz, Number(value)) ?? route.teamName }), { replace: true });
  } else if (control.dataset.control === "week") {
    const latest = control.options[0].value; // options run newest first
    navigate(hrefWith({ week: value === latest ? null : Number(value) }), { replace: true });
  } else if (control.dataset.control === "odds") {
    store(STORE.odds, value);
    navigate(hrefWith({ odds: value }), { replace: true });
  } else if (control.dataset.control === "regions-season") {
    navigate(hrefWith({ season: Number(value) }), { replace: true });
  } else if (control.dataset.control === "compare-season" && route.page === "counties") {
    // A county's Compare: one map's season changes; the other keeps its own (written out).
    const first = control.dataset.side === "a";
    navigate(hrefWith(first ? { season: Number(value), vs: countyCompareVs } : { vs: Number(value) }), { replace: true });
  } else if (control.dataset.control === "compare-season" || control.dataset.control === "compare-class") {
    // One map changes; the other keeps what it shows (its season and class written out, so they don't
    // follow the first map's).
    // Choosing a class yourself keeps the followed team only if it's in that class on that map.
    const c = regionsState?.compare;
    const keep = { clazz: c?.sides[0].clazz, vs: c?.vs ?? null, vsClass: c?.sides[1].clazz ?? null };
    const first = control.dataset.side === "a";
    const row = c?.rows[first ? 0 : 1];
    const change = control.dataset.control === "compare-season"
      ? (first ? { season: Number(value) } : { vs: Number(value) })
      : { ...(first ? { clazz: Number(value), region: null } : { vsClass: Number(value) }), team: row?.class === Number(value) ? route.teamName : null };
    navigate(hrefWith({ ...keep, ...change }), { replace: true });
  }
});

/** Snapshot date to request for the chosen week (null = latest). */
function dateParam(ctx, weeks) {
  return snapshotDate(weeks, ctx.week, ctx.season !== ctx.currentSeason);
}

function oddsMode(ctx) {
  return ctx.odds ?? stored(STORE.odds, (v) => v in ODDS_MODES) ?? "projected";
}

// ------------------------------------------------------------ front page
// The pipeline draws it (landing.js says how it reaches the page); the app
// only shows it.

/**
 * The front page's HTML, or null when it's already on screen (a first visit:
 * nginx put the pipeline's copy there), so it's left exactly as it is.
 */
async function landingView() {
  nextContext = null;
  if (app.querySelector(":scope > .landing")) return null;
  try {
    const res = await fetch(FRONT_PAGE_URL, { headers: { Accept: "text/html" } });
    const html = res.ok ? await res.text() : null;
    if (isFrontPage(html)) return html;
  } catch {
    /* fall through to the fallback */
  }
  return LANDING_FALLBACK;
}

// ------------------------------------------------------ class view (entry)
// Every region in the class as a condensed standings table: position,
// team, region record, and odds of the title and a playoff spot.

async function classView(ctx) {
  const { season, clazz } = ctx;
  const weeks = await playedWeeks(season, clazz);
  const date = dateParam(ctx, weeks);
  const [data, teams] = await Promise.all([
    getJSON(`/standings/${clazz}?season=${season}${date ? `&date=${date}` : ""}`),
    teamsBySchool(season),
  ]);
  const shownWeeks = weeksUpToLatest(ctx, weeks, date, data.as_of_date);
  const allTeams = data.regions.flatMap((r) => r.teams);
  const projectedAvailable = hasProjectedOdds(allTeams);
  const mode = projectedAvailable ? oddsMode(ctx) : "tossup";
  // Once a region's seeds are settled its odds can't change, so it shows the seeds instead; once
  // every region's are, the odds switch has nothing left to switch.
  const oddsLeft = data.regions.some((r) => !seedsSettled(r.teams));

  const head = `<div class="page entry-head">
    ${breadcrumbs([["Home", "/"], [`Class ${clazz}A`, null]])}
    <h1 class="title">Class ${clazz}A</h1>
    ${controlsLine(ctx, shownWeeks, { asOf: data.as_of_date, mode: oddsLeft ? mode : null, projectedAvailable: oddsLeft && projectedAvailable })}
  </div>`;
  nextContext = contextHtml(`Class ${clazz}A`, controlsSummary, oddsLeft ? mode : null, { bar: true });
  nextComputedAt = data.computed_from ? { from: data.computed_from, to: data.computed_to } : null;
  if (!data.regions.length) return head + notice("No standings have been published for this class yet.");

  const blocks = data.regions.map((r) => {
    const ordered = displayOrder(r.teams);
    const positions = positionLabels(standingPositions(ordered));
    const complete = regionComplete(ordered);
    const settled = seedsSettled(ordered);
    const rows = ordered.map((t, i) => {
      const o = oddsFor(t, mode);
      const rec = t.record;
      const cls = [t.eliminated ? "is-eliminated" : "", t.school === ctx.team ? "is-focus" : ""].filter(Boolean).join(" ");
      return `<tr class="${cls}">
        <td class="col-pos">${positionCell(t, positions[i])}</td>
        <th scope="row" class="col-team"><a class="team-link" href="${esc(hrefWith({ region: r.region, team: t.school }))}">${teamMark(t.school, teams[t.school])}<span class="row-toggle__label"><span class="team-name">${esc(t.school)}</span>${statusBadges(t, { regionComplete: complete, clazz })}</span></a></th>
        <td class="col-rec">${esc(recordText(rec.region_wins, rec.region_losses, rec.region_ties))}</td>
        ${settled ? "" : `<td class="col-odds">${oddsCell(o.p1)}</td>
        <td class="col-odds">${oddsCell(o.p_playoffs)}</td>`}
      </tr>`;
    });
    return `<section class="region-block" aria-labelledby="region-${r.region}">
      <h2 class="region-block__title" id="region-${r.region}"><a href="${esc(hrefWith({ region: r.region, team: r.teams.some((t) => t.school === ctx.team) ? ctx.team : null }))}">Region ${r.region}</a></h2>
      <table class="standings standings--compact${settled ? " is-settled" : ""}">
        <caption><span class="visually-hidden">Region ${r.region}-${clazz}A standings and ${settled ? "seeds" : `${mode === "projected" ? "projected" : "toss-up"} odds`}</span>${settled ? "" : tableMode(mode)}</caption>
        <thead><tr>
          <th scope="col" class="col-pos"><span class="visually-hidden">Position</span></th>
          <th scope="col" class="col-team">Team</th>
          <th scope="col" class="col-rec">Region</th>
          ${settled ? "" : `${oddsHead(ODDS_BY_KEY.p1)}
          ${oddsHead(ODDS_BY_KEY.p_playoffs)}`}
        </tr></thead>
        <tbody>${rows.join("")}</tbody>
      </table>
    </section>`;
  });

  return `${head}<div class="page region-blocks">${blocks.join("")}</div>`;
}

// ------------------------------------------------------------ region view

async function regionView(ctx) {
  const { season, clazz, region } = ctx;
  const weeks = await playedWeeks(season, clazz);
  const date = dateParam(ctx, weeks);
  const [data, teams, games] = await Promise.all([
    getJSON(`/standings/${clazz}/${region}?season=${season}&include_team_scenarios=true${date ? `&date=${date}` : ""}`),
    teamsBySchool(season),
    getJSON(`/games?season=${season}&class=${clazz}&region=${region}`).catch(() => []),
  ]);
  const { results, upcoming } = regionGames(games, data.as_of_date);
  const shownWeeks = weeksUpToLatest(ctx, weeks, date, data.as_of_date);

  const projectedAvailable = hasProjectedOdds(data.teams);
  const mode = projectedAvailable ? oddsMode(ctx) : "tossup";
  // Settled seeds take the seeding odds' place; the odds switch stays while the playoff paths in the
  // expanded rows still have odds that can change.
  const settled = seedsSettled(data.teams);
  const oddsLeft = !settled || bracketOddsOpen(data.teams, clazz);
  const focus = data.teams.some((t) => t.school === ctx.team) ? ctx.team : null;
  const at = data.computation_state?.computed_at ?? null;
  nextComputedAt = at ? { from: at, to: at } : null;

  // Cards carry the same provenance as plain text, so a cropped screenshot
  // of one still says what it shows. The odds mode only where the card has
  // odds: a "settles a spot" card has none, so it would say nothing there.
  const shownWeek = [...shownWeeks].reverse().find((w) => w.firstDate <= data.as_of_date);
  const provFor = (withMode) => provenance(
    { label: shownWeek?.label, date: shownWeek?.lastDate ?? data.as_of_date, mode: withMode ? mode : null },
    shortDate,
  );
  const cardProv = { odds: provFor(true), plain: provFor(false) };

  // Home and away come from the schedule when it lists the game; the
  // standings' remaining-games list often doesn't know the site.
  const remaining = (data.remaining_games ?? []).map((g) => {
    const listed = upcoming(g.team_a, g.team_b);
    if (listed && (listed.joiner === "at" || !g.location_a)) return listed;
    return { date: listed?.date ?? null, ...orient(g.team_a, g.team_b, g.location_a) };
  });
  const schedule = { results, remaining };
  const controls = controlsLine(ctx, shownWeeks, { asOf: data.as_of_date, mode: oddsLeft ? mode : null, projectedAvailable: oddsLeft && projectedAvailable });
  nextContext = contextHtml(`Region ${region}-${clazz}A`, controlsSummary, oddsLeft ? mode : null, { bar: true });
  // The images to share are drawn for each season's latest numbers (this season's latest update, a past
  // season as it finished), so the Share button shows only where the page shows those.
  const latest = !weeks.length || pickWeek(weeks, ctx.week) === weeks[weeks.length - 1];
  regionShare = latest && data.teams.length
    ? { season, current: season === ctx.currentSeason, clazz, region, asOf: data.as_of_date, modes: regionModes({ projectedAvailable, finished: season < ctx.currentSeason || !oddsLeft }), mode, summary: controlsSummary, teams: data.teams.map((t) => t.school) }
    : null;
  return `<div class="page">
    <header class="region-head">
      ${breadcrumbs([["Home", "/"], [`Class ${clazz}A`, hrefWith({ region: null, team: pickedTeam(clazz) })], [`Region ${region}-${clazz}A`, null]])}
      <div class="title-row">
        <h1 class="title">Region ${region}-${clazz}A</h1>
        ${regionShare ? shareButton("region") : ""}
      </div>
      ${data.headline ? `<p class="headline">${esc(data.headline)}</p>` : ""}
      ${controls}
    </header>
    ${standingsTable(data, teams, mode, focus, clazz, schedule, settled)}
    ${data.tiebreaks?.length ? tiebreaksSection(data.tiebreaks) : ""}
    ${remaining.length ? gamesSection("remaining", "Remaining games", remaining, teams, focus) : ""}
    ${remaining.length ? scenariosSection(data, teams, cardProv, mode, focus, !data.scenarios?.length) : ""}
    ${data.scenarios?.length && !settled ? allScenariosSection(data.scenarios, teams, focus, mode, cardProv.odds, `Region ${region}-${clazz}A`) + scenarioReport(focus) : ""}
    ${results.length ? gamesSection("results", "Completed games", results, teams, focus) : ""}
    ${regionShare ? regionShot(data.headline, !remaining.length) : ""}
  </div>`;
}

/**
 * The foot of a region page: its overview image (the one its share sheet opens on), "Region 1-6A’s final
 * standings: <headline>", Share and Download. *final*: its region games are all played.
 */
function regionShot(headline, final) {
  const { season, clazz, region, asOf, modes, mode } = regionShare;
  const c = regionShareDefaults({ mode, modes, dark: false });
  const src = (theme) => `${regionImagePath(season, clazz, region, { ...c, theme })}?v=${encodeURIComponent(asOf ?? "")}`;
  return shareShot({
    what: "region", title: "Share this region", light: src("light"), dark: src("dark"),
    name: regionImageName(season, clazz, region, c), ...regionShotText(season, clazz, region, { headline, final }),
  });
}

// label: the column header; seed: the same odds in the expanded row; full:
// what the number measures, for screen readers and as the header's tooltip.
const ODDS_COLUMNS = [
  { key: "p1", label: "1st", seed: "#1 Seed", full: "Chance of finishing 1st (the #1 seed)", mid: false },
  { key: "p2", label: "2nd", seed: "#2 Seed", full: "Chance of finishing 2nd (the #2 seed)", mid: true },
  { key: "p3", label: "3rd", seed: "#3 Seed", full: "Chance of finishing 3rd (the #3 seed)", mid: true },
  { key: "p4", label: "4th", seed: "#4 Seed", full: "Chance of finishing 4th (the #4 seed)", mid: true },
  { key: "p_playoffs", label: "Makes playoffs", seed: "Makes playoffs", full: "Chance of making the playoffs as any seed", mid: false },
];
const ODDS_BY_KEY = Object.fromEntries(ODDS_COLUMNS.map((c) => [c.key, c]));
// Under the region table on narrow screens, which leave out the mid columns (and the
// headers' tooltips never show on a phone): where the rest of the odds are.
const TABLE_HINT = "Select a team to see its odds of every seed.";

/**
 * A standings row's first cell: the team's seed, boxed, once nothing can change it; otherwise its
 * place in the standings ("3", or "T-3" for a tie the remaining games or tiebreakers still decide).
 */
function positionCell(t, position) {
  const seed = settledSeed(t);
  return seed ? `<span class="outcome__seed">${seed}<span class="visually-hidden"> Seed</span></span>` : position;
}

/** An odds column header: the short label on screen, what it measures for screen readers and on hover. */
function oddsHead(c, extra = "") {
  return `<th scope="col" class="col-odds${extra}" title="${c.full}"><span aria-hidden="true">${c.label}</span><span class="visually-hidden">${c.full}</span></th>`;
}

function standingsTable(data, teams, mode, focus, clazz, games, settled = false) {
  const ordered = displayOrder(data.teams);
  const positions = positionLabels(standingPositions(ordered));
  const complete = !(data.remaining_games ?? []).length;
  const rows = ordered.map((t, i) => {
    const r = t.record;
    const o = oddsFor(t, mode);
    const detailId = `detail-${i}`;
    const focused = t.school === focus;
    const cells = settled ? [] : ODDS_COLUMNS.map(
      (c) => `<td class="col-odds${c.mid ? " col-mid" : ""}">${oddsCell(o[c.key])}</td>`,
    );
    const cls = [t.eliminated ? "is-eliminated" : "", focused ? "is-focus" : ""].filter(Boolean).join(" ");
    return `<tr class="${cls}"${focused ? ' id="focus-row"' : ""}>
        <td class="col-pos">${positionCell(t, positions[i])}</td>
        <th scope="row" class="col-team">
          <button type="button" class="row-toggle" data-team="${esc(t.school)}" aria-expanded="${focused}" aria-controls="${detailId}">
            ${chevronIcon}${teamMark(t.school, teams[t.school])}<span class="row-toggle__label"><span class="team-name">${esc(t.school)}</span>${statusBadges(t, { regionComplete: complete, clazz })}</span>
          </button>
        </th>
        <td class="col-rec">${esc(recordText(r.region_wins, r.region_losses, r.region_ties))}</td>
        <td class="col-rec col-overall">${esc(recordText(r.wins, r.losses, r.ties))}</td>
        ${cells.join("")}
      </tr>
      <tr class="detail${focused ? " is-focus" : ""}" id="${detailId}"${focused ? "" : " hidden"}><td colspan="9">${focused ? rowDetail(t, mode, clazz, complete, teams, games, settled) : ""}</td></tr>`;
  });

  const oddsHeads = settled ? [] : ODDS_COLUMNS.map((c) => oddsHead(c, c.mid ? " col-mid" : ""));
  const caption = settled
    ? "Final standings and seeds. Select a team to see its games and playoff path."
    : `Standings and ${mode === "projected" ? "projected" : "toss-up"} odds of finishing in each playoff position. Select a team to see its playoff path and scenarios.`;
  return `<table class="standings${settled ? " is-settled" : ""}">
    <caption><span class="visually-hidden">${caption}</span>${settled ? "" : tableMode(mode)}</caption>
    <thead><tr>
      <th scope="col" class="col-pos"><span class="visually-hidden">Position</span></th>
      <th scope="col" class="col-team">Team</th>
      <th scope="col" class="col-rec">Region</th>
      <th scope="col" class="col-rec col-overall">Overall</th>
      ${oddsHeads.join("")}
    </tr></thead>
    <tbody>${rows.join("")}</tbody>
  </table>
  ${settled ? "" : `<p class="table-hint muted">${TABLE_HINT}</p>`}`;
}

/**
 * The team's Elo rating, the number Projected odds are built on (brief: make
 * the model legible). Ratings are numbers, not positions, so it's never called
 * a ranking. Nothing for a team without one.
 */
function eloStat(elo) {
  if (elo == null) return "";
  return `<section class="detail__stat" aria-label="Elo rating">
      <h2 class="detail__title">Elo rating</h2>
      <p class="detail__figures"><strong>${Math.round(elo)}</strong></p>
      <p class="detail__note muted">The rating behind Projected odds, built from game results.
        <a href="/about#elo">How the ratings work</a></p>
    </section>`;
}

/**
 * Expanded row, read top to bottom and left to right, past to future:
 *   the team at a glance (record, Elo rating) with its share button;
 *   then its region games, its seeding odds, and its road through the
 *   bracket, side by side (stacked on phones);
 *   then the report link.
 */
function rowDetail(t, mode, clazz, complete, teams, games, settled = false) {
  const r = t.record;
  const o = oddsFor(t, mode);
  const { completed, upcoming } = teamSchedule(t.school, games.results, games.remaining);

  const opponent = (g) => `<span class="sched__joiner">${esc(g.joiner)}</span>${teamLabel(g.opponent, teams)}`;
  const schedList = (title, rows) => (rows.length
    ? `<h2 class="detail__title">${title}</h2><ul class="sched">${rows.join("")}</ul>`
    : "");
  const playedRows = completed.map((g) => `<li>${opponent(g)}`
    + `<span class="sched__result">${esc(`${g.scoreFor}–${g.scoreAgainst}`)} <span class="sched__wl sched__wl--${g.result}">${g.result}</span></span></li>`);
  const upcomingRows = upcoming.map((g) => `<li>${opponent(g)}${g.date ? `<span class="sched__date">${esc(gameDate(g.date))}</span>` : ""}</li>`);
  const coinFlip = complete && t.coin_flip_needed
    ? '<p class="detail__note">A coin flip is needed to settle a tie involving this team.</p>'
    : "";

  const record = `<section class="detail__stat" aria-label="Record">
      <h2 class="detail__title">Record</h2>
      <p class="detail__figures">
        <span><strong>${esc(recordText(r.region_wins, r.region_losses, r.region_ties))}</strong> Region</span>
        <span><strong>${esc(recordText(r.wins, r.losses, r.ties))}</strong> Overall</span>
      </p>
      ${coinFlip}
    </section>`;
  const top = `<div class="detail__top">${record}${eloStat(t.elo)}${regionShare ? teamShareButton(t.school) : ""}</div>`;

  const gamesPanel = playedRows.length || upcomingRows.length
    ? `<section class="detail__panel detail__panel--games" aria-label="Region games">
        ${schedList("Completed region games", playedRows)}
        ${schedList("Remaining region games", upcomingRows)}
      </section>`
    : "";

  const seeding = settled ? "" : `<section class="detail__panel" aria-label="Seeding odds">
      <h2 class="detail__title">Seeding odds</h2>
      <dl class="detail__odds">${ODDS_COLUMNS.map((c) => `<div><dt>${c.seed}</dt><dd>${oddsCell(o[c.key])}</dd></div>`).join("")}</dl>
    </section>`;

  // Teams that made the playoffs keep their path after elimination: it
  // records how far they got.
  // Once its run is over (out, or champion), the badge says how far it got: only the link to the bracket stays.
  const runOver = ["lost", "champion"].includes(playoffStatus(t, clazz)?.kind);
  const path = (t.eliminated && !t.clinched) || runOver ? [] : playoffPath(t, mode, clazz);
  const bracketLink = `<p class="detail__link lone-link"><a href="${esc(hrefWith({ page: "bracket", region: null, team: t.school }))}">See ${esc(t.school)}’s path in the bracket</a></p>`;
  const pathPanel = path.length
    ? `<section class="detail__panel detail__panel--path" aria-label="Playoff path">
        <h2 class="detail__title">Playoff path</h2>
        <table class="path">
          <caption class="visually-hidden">${esc(t.school)}’s chance of reaching and hosting each playoff round</caption>
          <thead><tr><th scope="col">Round</th><th scope="col">Reaches round</th><th scope="col">Hosts, if they get there</th><th scope="col">Hosts, overall</th></tr></thead>
          <tbody>${path.map((p) => `<tr>
            <th scope="row">${esc(p.round)}</th>
            <td>${oddsCell(p.reach)}</td>
            <td>${p.neutral ? '<span class="muted">Neutral</span>' : p.hostIfReach == null ? "" : esc(formatPct(p.hostIfReach))}</td>
            <td>${p.hostOverall == null ? "" : esc(formatPct(p.hostOverall))}</td>
          </tr>`).join("")}</tbody>
        </table>
        <p class="detail__note muted"><strong>Reaches round</strong> is the chance they play in that round at all.
          <strong>Hosts, if they get there</strong> is the chance they host that round, if they reach it.
          <strong>Hosts, overall</strong> is the chance they both reach that round and host it.</p>
        ${bracketLink}
      </section>`
    : runOver ? `<section class="detail__panel detail__panel--path" aria-label="Playoff path">
        <h2 class="detail__title">Playoff path</h2>
        ${bracketLink}
      </section>` : "";
  return `${top}<div class="detail__panels">${gamesPanel}${seeding}${pathPanel}</div>
    <p class="report-line"><button type="button" class="link-button" data-feedback="odds" data-team="${esc(t.school)}">Does something look wrong for ${esc(t.school)}? Let us know.</button></p>`;
}

function focusTeamRow() {
  const row = document.getElementById("focus-row");
  row?.scrollIntoView({ block: "center" });
  row?.querySelector(".row-toggle")?.focus({ preventScroll: true });
}

app.addEventListener("click", (e) => {
  const info = e.target.closest(".info-button");
  if (info) {
    const open = info.getAttribute("aria-expanded") === "true";
    info.setAttribute("aria-expanded", String(!open));
    document.getElementById(info.getAttribute("aria-controls")).hidden = open;
    return;
  }
  const toggle = e.target.closest(".row-toggle");
  if (!toggle) {
    // In-app links render in place: a page link adds history, a link that
    // only changes how this page is shown (data-replace) doesn't. A click a
    // handler closer to the link already took (the Regions page's lists pick
    // the team in place) is left to it.
    const link = e.target.closest("a[href^='/standings/'], a[href^='/brackets/'], a[href^='/maps/regions/'], a[href^='/maps/counties'], a[href^='/?'], a[href='/']");
    if (link && !e.defaultPrevented && !e.metaKey && !e.ctrlKey && !e.shiftKey && e.button === 0) {
      e.preventDefault();
      if (link.hasAttribute("data-unpick")) setPick(route.clazz, null);
      navigate(link.getAttribute("href"), {
        scroll: !link.hasAttribute("data-keep-scroll"),
        replace: link.hasAttribute("data-replace"),
      });
    }
    return;
  }
  // Picking a row selects that team (its playoff path opens and the
  // scenarios narrow to it); picking it again clears the selection.
  const selected = toggle.getAttribute("aria-expanded") === "true";
  if (!selected) track("team_picked", { from: "standings", team: toggle.dataset.team });
  else setPick(route.clazz, null);
  navigate(hrefWith({ team: selected ? null : toggle.dataset.team }), { replace: true });
});

/**
 * Region games as a card grid under a heading for each game day. A dated day
 * has one "Something wrong?" link, which asks which game (openDayReport).
 */
function gamesSection(id, title, games, teams, focus) {
  const days = byDay(games).map(({ date, items }) => {
    const day = date ? gameDate(date) : null;
    const games = items.map(({ date, away, home, joiner, awayScore, homeScore }) => ({ date, away, home, joiner, awayScore, homeScore }));
    const report = day
      ? `<button type="button" class="link-button game-day__report" data-day-report data-day="${esc(day)}" data-games="${esc(JSON.stringify(games))}">Something wrong?<span class="visually-hidden"> Report a score, date or location for ${esc(day)}</span></button>`
      : "";
    return `<div class="game-day">
      <div class="game-day__head"><h3 class="game-day__title">${day ? esc(day) : "Date to be announced"}</h3>${report}</div>
      <ul class="game-grid">${items.map((g) => gameCard(g, teams, { focus })).join("")}</ul>
    </div>`;
  });
  return `<section class="section" aria-labelledby="${id}-title">
    <h2 class="section-title" id="${id}-title">${title}</h2>
    ${days.join("")}
  </section>`;
}

/**
 * How each tie in a finished region's standings was broken: the API's
 * sentences, one per tiebreaker step, in the order the steps were applied.
 */
function tiebreaksSection(ties) {
  const blocks = ties.map((tie) => {
    const { title, teams } = tieHeading(tie);
    return `<div class="tiebreak">
      <h3 class="tiebreak__title">${esc(title)}</h3>
      <p class="tiebreak__teams">${esc(teams)}</p>
      <ol class="tiebreak__steps">${tie.steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ol>
    </div>`;
  });
  return `<section class="section" aria-labelledby="tiebreaks-title">
    <h2 class="section-title" id="tiebreaks-title">How the ties were broken</h2>
    <p class="section-lead">The MHSAA region tiebreakers, step by step, with the actual results. <a href="/about#tiebreakers">How the tiebreakers work</a></p>
    ${blocks.join("")}
  </section>`;
}

// ------------------------------------------------------------ scenarios

/** The "report a scenario" link: under the Scenarios section when there is one, else under What has to happen. */
function scenarioReport(focus) {
  return `<p class="report-line"><button type="button" class="link-button" data-feedback="odds"${focus ? ` data-team="${esc(focus)}"` : ""}>See a scenario that can’t be right? Let us know.</button></p>`;
}

function scenariosSection(data, teams, prov, mode, focus, report = true) {
  // Cards sit under a group's h3, or (the insight cards) straight under the section's h2.
  const cardHtml = (level) => (c) => scenarioCard({
    ...c, team: teams[c.team], teams, provenanceHtml: c.p == null ? prov.plain : prov.odds, level,
  });
  const grid = (cards, level = 4) => `<div class="scenario-grid">${cards.map(cardHtml(level)).join("")}</div>`;
  const forFocus = (cards) => (focus ? cards.filter((c) => c.team === focus) : cards);
  const remainingCount = data.remaining_games.length;
  const focusNote = focus
    ? `<p class="focus-note">Showing ${esc(focus)} only. <a href="${esc(hrefWith({ team: null }))}" data-keep-scroll data-replace data-unpick>Show every team</a></p>`
    : "";

  let body;
  if (data.scenarios_available && data.teams.some((t) => t.paths?.length)) {
    const g = outcomeCards(data.teams, mode);
    const title = forFocus(g.title);
    const playoffs = forFocus(g.playoffs);
    const seeding = forFocus(g.seeding);
    // Every group folds away. Seeding matters less than who's in, and can
    // run long, so it starts closed — unless it's all there is, or the
    // reader picked one team.
    const parts = [
      ["The region title", title, true],
      ["Playoff spots", playoffs, true],
    ].filter(([, cards]) => cards.length).map(([label, cards, open]) => collapsible(label, cards.length, grid(cards), open));
    if (seeding.length) parts.push(collapsible("Seeding", seeding.length, grid(seeding), !parts.length || focus));
    body = parts.length
      ? parts.join("")
      : `<p class="prose muted">${focus ? `Nothing left to decide for ${esc(focus)}.` : "Every remaining outcome is already settled."}</p>`;
  } else {
    const cards = forFocus(insightCards(data.key_insights));
    const intro = `Full scenarios appear once five or fewer region games remain; ${remainingCount} are left.`;
    body = cards.length
      ? `<p class="prose muted">${esc(intro)} Until then, these are results that settle a spot no matter what else happens.</p>
         <div class="scenario-group scenario-group--spaced">${grid(cards, 3)}</div>`
      : `<p class="prose muted">${esc(intro)}</p>`;
  }

  return `<section class="section" aria-labelledby="scen-title">
    <h2 class="section-title" id="scen-title">What has to happen</h2>
    ${focusNote}
    ${body}
    ${report ? scenarioReport(focus) : ""}
  </section>`;
}

/** A foldable group of cards with a count beside its heading. */
function collapsible(label, count, body, open) {
  return `<details class="scenario-group"${open ? " open" : ""}>
    <summary><h3 class="sub-title">${label}</h3><span class="muted">${count} ${count === 1 ? "outcome" : "outcomes"}</span></summary>
    ${body}</details>`;
}

/**
 * Every distinct way the region can finish, one box each, with its chance in
 * the chosen odds mode. Long lists start folded so they don't bury the
 * completed games below. A card whose seeding goes to the tiebreakers opens
 * its explanation in a sheet.
 */
function allScenariosSection(scenarios, teams, focus, mode, provenanceHtml, place) {
  const cards = completeScenarioCards(scenarios);
  const open = cards.length <= 12;
  explainData = { cards, teams, focus, mode, provenanceHtml, place };
  return `<section class="section" aria-labelledby="all-scen-title">
    <details class="scenario-group scenario-group--section"${open ? " open" : ""}>
      <summary><h2 class="section-title" id="all-scen-title">Scenarios</h2><span class="muted">${cards.length} ${cards.length === 1 ? "way" : "ways"} the region can finish</span></summary>
      <div class="scenario-grid">${cards.map((c, i) => outcomeScenarioCard(c, teams, {
        focus, p: mode === "projected" ? c.pWeighted : c.p, provenanceHtml, explainId: i, level: 3,
      })).join("")}</div>
    </details>
  </section>`;
}

// ---------------------------------------------------- explanation sheet
// A scenario card's "Explanation" opens a sheet (the game sheet's look) with
// the whole scenario again and, under it, how the tiebreakers order each tie.

let explainData = null; // the region's scenario cards, from the last render
let explainSheet = null;
let explainOpen = null; // the open card's index, to refocus its button on close

function openExplanation(i) {
  const card = explainData?.cards[i];
  if (!card) return;
  if (!explainSheet) {
    explainSheet = document.createElement("dialog");
    explainSheet.className = "game-sheet";
    explainSheet.setAttribute("aria-labelledby", "explain-sheet-title");
    document.body.append(explainSheet);
    explainSheet.addEventListener("click", (e) => {
      if (e.target === explainSheet || e.target.closest("[data-sheet-close]")) explainSheet.close();
    });
    explainSheet.addEventListener("close", () => {
      const at = explainOpen;
      explainOpen = null;
      if (at != null) document.querySelector(`[data-explain-open="${at}"]`)?.focus({ preventScroll: true });
    });
  }
  explainOpen = i;
  explainSheet.innerHTML = explanationHtml(card);
  if (!explainSheet.open) explainSheet.showModal();
  explainSheet.scrollTop = 0;
  explainSheet.querySelector(".game-sheet__body").scrollTop = 0;
}

function explanationHtml(card) {
  const { teams, focus, mode, provenanceHtml, place } = explainData;
  return `<div class="game-sheet__head">
      <div>
        <p class="game-sheet__kicker">${esc(place)} · Explanation</p>
        <h2 class="game-sheet__title" id="explain-sheet-title" tabindex="-1" autofocus>${esc(card.label)}</h2>
        ${provenanceHtml}
      </div>
      <button type="button" class="game-sheet__close" data-sheet-close>${CLOSE}<span class="visually-hidden">Close</span></button>
    </div>
    <div class="game-sheet__body">
      ${outcomeScenarioCard({ ...card, label: "The scenario" }, teams, { focus, p: mode === "projected" ? card.pWeighted : card.p, level: 3 })}
      <section class="why" aria-label="Why this order">
        <h3 class="sub-title">Why this order</h3>
        ${whyTies(card.why)}
      </section>
    </div>`;
}

// ------------------------------------------------------------- bracket
// One class's playoff bracket, built for the undetermined state: an open
// side lists who might fill it with reach odds; a locked side is a fact (a
// lock, the seed, no percentage); a played game is a result. Each game
// expands in place to say who might play here and who'd host — from a
// picked team's side when one is picked. Hosting comes from the API.

const LIST_CAP = 5; // occupants shown before "Show all"

/** Bracket UI state that isn't in the URL; reset when the class changes. */
// open: the game in the sheet; how: each "How?" opened or closed by hand (else the picked team's is open)
const bracketUi = { key: null, open: null, showAll: new Set(), how: new Map(), half: "both", focus: null };
let bracketData = null; // what the last bracket render used, for in-place updates

async function bracketView(ctx) {
  const { season, clazz } = ctx;
  const weeks = await playedWeeks(season, clazz);
  const date = dateParam(ctx, weeks);
  const dq = date ? `&date=${date}` : "";
  const [layoutRes, matchupRes, standings, teams, venues] = await Promise.all([
    getJSON(`/bracket?season=${season}&class=${clazz}${dq}`).catch(() => null),
    getJSON(`/bracket/matchups?season=${season}&class=${clazz}${dq}`),
    getJSON(`/standings/${clazz}?season=${season}${dq}`).catch(() => null),
    teamsBySchool(season),
    // Where this class's championship game is played; without it, it's just "Neutral site".
    getJSON(`/championships?season=${season}&class=${clazz}`).catch(() => null),
  ]);
  const shownWeeks = weeksUpToLatest(ctx, weeks, date, matchupRes.as_of_date);
  const games = matchupRes.games;
  const projectedAvailable = games.some((g) => g.side_a.occupants.some((o) => o.p_reach_weighted != null));
  const mode = projectedAvailable ? oddsMode(ctx) : "tossup";

  // A locked team's seed, for its "Region 3 #1 Seed" label; each team's record as of the snapshot (its
  // playoff games in the overall record, not the region's).
  const seeds = {};
  const records = {};
  for (const r of standings?.regions ?? []) {
    for (const t of r.teams) {
      if (t.record) records[t.school] = t.record;
      // Certain, not merely likely.
      const s = [1, 2, 3, 4].find((k) => isCertain(t.odds?.[`p${k}`]));
      if (s) seeds[t.school] = { region: r.region, seed: s };
    }
  }
  // Without standings, a locked team's first-round spot still says its seed.
  for (const g of games) {
    for (const side of [g.side_a, g.side_b]) {
      const team = side.feeders.length === 1 ? lockedTeam(side) : null;
      if (team && !seeds[team]) seeds[team] = side.feeders[0];
    }
  }

  const key = `${season}:${clazz}`;
  if (bracketUi.key !== key) {
    // Phones show one half at a time; wide screens start with both.
    const half = matchMedia("(max-width: 48em)").matches ? "N" : "both";
    Object.assign(bracketUi, { key, open: null, showAll: new Set(), how: new Map(), half, focus: null });
  }
  // One half at a time (phones): show the picked team's half when the pick changes.
  if (ctx.team !== bracketUi.focus) {
    bracketUi.focus = ctx.team;
    const first = ctx.team && bracketUi.half !== "both"
      ? games.find((g) => g.id !== "final" && teamInGame(g, ctx.team, mode)?.p > 0)
      : null;
    if (first) bracketUi.half = first.half;
  }
  bracketData = {
    games, results: layoutResults(layoutRes?.bracket_layout), teams, seeds, records, mode,
    // A helmet set for one game wins over the team's usual one.
    helmets: gameHelmets(layoutRes?.game_helmets),
    focus: ctx.team, clazz, season, date, currentSeason: ctx.currentSeason,
    // Where the championship game is played, and when it starts (kickoff, when known).
    venue: venues?.[0]?.location ? { ...venues[0].location, kickoff: venues[0].kickoff ?? null } : null,
    asOf: matchupRes.as_of_date,
    // The images to share are drawn for the newest numbers only (a past season's once, for its end),
    // so the Share button shows only where the page shows those.
    share: games.length && (!weeks.length || pickWeek(weeks, ctx.week) === weeks[weeks.length - 1])
      ? shareVersions({
        projectedAvailable,
        final: Boolean(layoutResults(layoutRes?.bracket_layout).final?.winner),
        pastSeason: ctx.season !== ctx.currentSeason,
      })
      : null,
  };

  // Once the championship game is played, no odds are left to switch between.
  const oddsLeft = !bracketData.results.final?.winner;
  const controls = controlsLine(ctx, shownWeeks, { asOf: matchupRes.as_of_date, mode: oddsLeft ? mode : null, projectedAvailable: oddsLeft && projectedAvailable });
  bracketData.summary = controlsSummary; // for the game sheet's provenance line
  nextContext = contextHtml(`Class ${clazz}A Bracket`, controlsSummary, oddsLeft ? mode : null, { bar: true });
  // The bracket's odds are worked out from these same region rows.
  nextComputedAt = standings?.computed_from ? { from: standings.computed_from, to: standings.computed_to } : null;
  // Following a team says so above the bracket; the how-to line sits under it, so the bracket starts higher.
  const focusNote = ctx.team
    ? `<p class="focus-note">Showing ${esc(ctx.team)}’s possible path. <a href="${esc(hrefWith({ team: null }))}" data-keep-scroll data-replace data-unpick>Show every team</a></p>`
    : "";
  const howTo = ctx.team ? "" : `<p class="focus-note muted bracket-how">Select a game to see all possible matchups and locations, and pick a team to follow its path.</p>`;
  return `<div class="page">
    <header class="entry-head bracket-head">
      ${breadcrumbs([["Home", "/"], [`Class ${clazz}A`, hrefWith({ page: "class", region: null, team: pickedTeam(clazz) })], [`Class ${clazz}A Bracket`, null]])}
      <div class="title-row">
        <h1 class="title">Class ${clazz}A Bracket</h1>
        ${bracketData.share ? shareButton("bracket") : ""}
      </div>
      ${controls}
      ${bracketData.results.final?.winner ? championBanner(season, clazz, bracketData.results.final, teams, bracketData.venue) : ""}
      ${focusNote}
    </header>
    <div id="bracket-host">${bracketHtml()}</div>
    ${howTo}
    ${bracketData.share ? bracketShot() : ""}
  </div>`;
}

/** The foot of a bracket page: the whole bracket's image (as its share sheet opens on it), what it shows, Share and Download. */
function bracketShot() {
  const { mode, share, season, clazz, asOf, results } = bracketData;
  const c = { ...shareDefaults({ half: "both", mode, versions: share, dark: false }), view: "all" };
  const src = (theme) => `${bracketImagePath(season, clazz, { ...c, theme })}?v=${encodeURIComponent(asOf ?? "")}`;
  const played = Object.keys(results).length > 0;
  return shareShot({
    what: "bracket", title: "Share this bracket", light: src("light"), dark: src("dark"),
    name: bracketImageName(season, clazz, c),
    ...bracketShotText(season, clazz, { final: results.final ?? null, odds: c.version === "odds", played }),
  });
}

const HALF_NAMES = { N: "North", S: "South" };
const ROUND_SHORT = { "First Round": "R1", "Second Round": "R2", Quarterfinals: "QF", Semifinals: "SF", "Championship Game": "CG" };
const shortRound = (name) => ROUND_SHORT[name] ?? name;

// The bracket is a tree of columns (rounds, then the final). Cards have a
// fixed height so each game can sit exactly between the two that feed it,
// with lines joining them. On phones the columns scroll sideways one round
// at a time, and the layout condenses as you go: the round in front of you
// is a plain list, and later rounds space out to line up with it.
const CARD_H = 98; // px, a game card (two team rows)
const PITCH = CARD_H + 14; // card plus the gap below it
const narrow = () => matchMedia("(max-width: 48em)").matches;

/** Render the bracket from bracketData and bracketUi. */
function bracketHtml() {
  const { games, mode, focus } = bracketData;
  const structure = bracketStructure(games);
  const halves = structure.halves.map((h) => h.half);
  const cols = treeColumns(structure, bracketUi.half === "both" ? halves : [bracketUi.half]);
  const path = focus ? pathGames(games, focus, mode) : null;
  bracketData.cols = cols;
  bracketData.path = path;
  // Each open slot's team, so no team shows in two slots of one round.
  bracketData.picks = new Map(cols.flatMap((c) => [...roundPicks(c, mode, bracketData.results)]));
  const halfControl = halves.length > 1
    ? `<div class="half-control" role="group" aria-label="Bracket half">
        ${["both", ...halves].map((h) => `<button type="button" class="half-control__item${h === "both" ? " half-control__item--both" : ""}" data-half="${h}" aria-pressed="${bracketUi.half === h}">${h === "both" ? "Both halves" : HALF_NAMES[h] ?? h}</button>`).join("")}
      </div>`
    : "";
  const tabs = `<div class="round-tabs" role="group" aria-label="Jump to a round">
      ${cols.map((c, i) => `<button type="button" class="round-tabs__item" data-round-jump="${i}" aria-current="${i === 0}" title="${esc(c.name)}">${esc(shortRound(c.name))}<span class="visually-hidden">: ${esc(c.name)}</span></button>`).join("")}
    </div>`;
  const columns = cols.map((c) => `<section class="tcol" aria-label="${esc(c.name)}">
      <h2 class="tcol__title">${esc(c.name)}</h2>
      <ol class="tcol__body">${c.games.map(({ game }) => `<li class="tslot">${treeCard(game, path)}${game.id === "final" ? finalNote(bracketData.venue, shownChampion(game)) : ""}</li>`).join("")}</ol>
    </section>`).join("");
  return `<div class="bracket-nav">${halfControl}${tabs}</div>
    <div class="tree" style="--card-h:${CARD_H}px">
      <div class="tree__cols">${columns}<svg class="tree__lines" aria-hidden="true"></svg></div>
    </div>`;
}

/** The projected champion to show for the championship game: Projected odds only, and only before it's played. */
function shownChampion(game) {
  return bracketData.mode === "projected" ? projectedChampion(game, bracketData.results[game.id] ?? null) : null;
}

/** Where a neutral-site game is played: the championship venue when it's on record (*short*: the stadium alone). */
function siteName(short = false) {
  const v = bracketData.venue;
  return (short ? v?.name : venueName(v)) || "Neutral site";
}

/** A neutral-site game's sheet: where it's played, and for the championship game, when it starts (if known). */
function siteLine(game) {
  const when = game.id === "final" ? kickoffText(bracketData.venue?.kickoff) : "";
  return `<p class="bgame__site muted">${esc(siteName())}${when ? `<br>${esc(when)}` : ""}</p>`;
}

/** A team's seed label once it's locked: "Region 3 #1 Seed". */
function seedLabel(team) {
  const s = bracketData.seeds[team];
  return s ? positionName(s) : null;
}

const LOCK = '<svg class="lock" viewBox="0 0 16 16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6"><rect x="3.5" y="7" width="9" height="7" rx="1.5"/><path d="M5.5 7V5a2.5 2.5 0 015 0v2"/></svg>';
const CLOSE = '<svg viewBox="0 0 16 16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M4 4l8 8M12 4l-8 8"/></svg>';

/** Which side hosts this game whoever reaches it, if that's settled: "a", "b", "neutral", or null. */
function settledHost(game) {
  if (game.id === "final") return "neutral";
  const ms = gameMatchups(game, bracketData.mode);
  if (!ms.length) return null;
  const hosts = new Set(ms.map((m) => hosting(m.hostA).host));
  return hosts.size === 1 && !hosts.has("split") ? [...hosts][0] : null;
}

/** Sides top to bottom (home team last) and the word between them. */
function sideOrder(host) {
  return {
    order: host === "a" ? ["b", "a"] : ["a", "b"],
    joiner: host === "a" || host === "b" ? "at" : "vs",
  };
}

const STATE_LABEL = { played: "Final", bye: "Bye", determined: "Matchup set", partial: "One spot set", projected: "" };

/** Sides top to bottom and the word between them: home team last, or for a bye, the team over "BYE" and no word. */
function gameOrder(game) {
  const bye = byeSide(game);
  if (bye) return { order: [bye === "a" ? "b" : "a", bye], joiner: "" };
  // The championship is at a neutral site ("vs"), but one half's team is its designated home team: last.
  if (game.id === "final") return { order: championshipHome(bracketData.season) === "a" ? ["b", "a"] : ["a", "b"], joiner: "vs" };
  return sideOrder(settledHost(game));
}

/** A compact game card in the tree: one row per side. Tapping it opens the game sheet. */
function treeCard(game, path) {
  const { results, focus, mode } = bracketData;
  const result = results[game.id] ?? null;
  const state = gameState(game, result);
  const { order, joiner } = gameOrder(game);
  const onPath = path ? path.has(game.id) : null;
  const cls = ["tgame", `tgame--${state}`, onPath === true ? "is-path" : "", onPath === false ? "is-off" : ""].filter(Boolean).join(" ");
  const here = focus && !result ? teamInGame(game, focus, mode) : null;
  const rows = here && here.p > 0 && !here.locked
    ? focusRows(game, here)
    : `${treeRow(game, order[0], result, "")}${treeRow(game, order[1], result, joiner)}`;
  // The column heading isn't part of the button's name, so screen readers tabbing through hear the round here.
  const where = `<span class="visually-hidden">${esc([game.round, STATE_LABEL[state]].filter(Boolean).join(", "))}: </span>`;
  return `<button type="button" class="${cls}" data-game-open="${esc(game.id)}" aria-haspopup="dialog">${where}${rows}</button>`;
}

/**
 * A game the picked team might reach, from its point of view: the team with
 * its chance of playing here (from either side), and its likeliest opponent
 * with the chance of that exact game. The home team still goes last.
 */
function focusRows(game, here) {
  const { focus } = bracketData;
  const opp = opponentsFor(game, focus, bracketData.mode);
  const top = opp[0];
  // A set game (both teams locked in) draws each with the helmet set for it, if there is one.
  const set = Boolean(lockedTeam(game.side_a) && lockedTeam(game.side_b)) && top;
  const teams = set
    ? { [focus]: gameTeam(focus, top.opponent), [top.opponent]: gameTeam(top.opponent, focus) }
    : bracketData.teams;
  // First round: each side is one region/seed, so say which finish puts the
  // team (and its opponent) here.
  const firstRound = game.side_a.feeders.length === 1 && game.side_b.feeders.length === 1;
  const mySide = here.sides[0] === "a" ? game.side_a : game.side_b;
  const theirSide = here.sides[0] === "a" ? game.side_b : game.side_a;
  const teamSub = firstRound ? esc(positionName(mySide.feeders[0])) : "Chance to play here";
  const oppSub = firstRound ? esc(positionName(theirSide.feeders[0])) : "Likeliest opponent";
  const teamRow = (gutter) => treeLine(gutter, focus, focus, teams, teamSub, oddsCell(here.p) + spoken(" chance to play here"), " is-focus");
  if (byeSide(game)) return `${teamRow("")}${treeLine("", null, "BYE", teams, "", "", " trow--bye")}`;
  // Every pairing here is under the API's 0.5% listing floor: too many long shots to name one.
  if (!top) return `${teamRow("")}${treeLine("vs", null, "Many opponents", teams, "Each under 0.5%", "", " trow--empty")}`;
  const oppRow = (gutter) => treeLine(gutter, top.opponent, top.opponent, teams, oppSub, oddsCell(top.p) + spoken(` chance of facing them if ${focus} gets here`), "");
  if (top.hosts === "team") return `${oppRow("")}${teamRow("at")}`;
  if (top.hosts === "opponent") return `${teamRow("")}${oppRow("at")}`;
  return `${teamRow("")}${oppRow("vs")}`;
}

/** The team known on *sideKey* of *game*: its locked team, or once played, the winner or loser there. */
function knownTeam(game, sideKey, result) {
  return lockedTeam(sideKey === "a" ? game.side_a : game.side_b) ?? (result ? (sideKey === "a" ? result.winner : result.loser) : null);
}

/** *team* as drawn in its game against *opponent* (null: not known yet): the helmet set for that game, else its own. */
function gameTeam(team, opponent) {
  return teamInGameHelmet(bracketData.teams, bracketData.helmets, team, opponent);
}

/** One row of a compact card. */
function treeLine(gutter, team, name, teams, sub, value, cls) {
  return `<span class="trow${cls}">
      <span class="trow__gutter">${gutter}</span>${team ? teamMark(team, teams[team], { size: 22 }) : '<span class="mark"></span>'}
      <span class="trow__text"><span class="trow__name">${esc(name)}</span>${sub ? `<span class="trow__sub">${sub}</span>` : ""}</span>
      <span class="trow__value">${value}</span>
    </span>`;
}

/** One side of a compact card: the result, the locked team, or the likeliest (or picked) team with its odds. */
function treeRow(game, sideKey, result, gutter) {
  const { mode, focus, teams } = bracketData;
  const side = sideKey === "a" ? game.side_a : game.side_b;
  // Once both teams are known, each one's mark is the helmet set for this game, if there is one.
  const opponent = knownTeam(game, sideKey === "a" ? "b" : "a", result);
  const row = (cls, team, name, sub, value) => treeLine(gutter, team, name, team ? { [team]: gameTeam(team, opponent) } : teams, sub, value, `${cls}${team && team === focus ? " is-focus" : ""}`);
  if (result) {
    const team = lockedTeam(side) ?? (sideKey === "a" ? result.winner : result.loser);
    const won = team === result.winner;
    const score = won ? result.winnerScore : result.loserScore;
    // The seed it played as, still worth knowing once the game's played.
    const seed = seedLabel(team);
    return row(` trow--result${won ? " is-winner" : ""}`, team, team, `${seed ? esc(seed) : ""}${recordTag(team, Boolean(seed))}`, score != null ? esc(score) : "");
  }
  const locked = lockedTeam(side);
  if (locked) {
    return row(" trow--locked", locked, locked, `${LOCK}<span class="visually-hidden">Locked in: </span>${esc(seedLabel(locked) ?? "Clinched a playoff spot")}${recordTag(locked, true)}`, "");
  }
  if (side.bye) return row(" trow--bye", null, "BYE", "", "");
  const list = occupants(side, mode);
  const firstRound = side.feeders.length === 1;
  if (!list.length) return row(" trow--empty", null, "No team can get here", "", "");
  const pick = bracketData.picks?.get(`${game.id}:${sideKey}`);
  const shown = (focus && list.find((o) => o.team === focus)) || list.find((o) => o.team === pick) || shownFirst(list);
  // First round: the region/seed this slot is for. Later: how many others could be here instead.
  const sub = firstRound ? esc(positionName(side.feeders[0])) : list.length > 1 ? `+${list.length - 1} more` : "";
  return row("", shown.team, shown.team, sub, oddsCell(shown.p) + spoken(" chance to play here"));
}

/** Words for screen readers only. */
const spoken = (text) => `<span class="visually-hidden">${esc(text)}</span>`;

/** A team's record as of the bracket's snapshot, "10–1 (4–0)" (overall, then region), or null. */
function recordLabel(team) {
  const r = bracketData.records?.[team];
  return r ? `${recordText(r.wins, r.losses, r.ties)} (${recordText(r.region_wins, r.region_losses, r.region_ties)})` : null;
}

/** A card row's record after its seed (" · 10–1 (4–0)"), hidden when the cards are too narrow for every one (fitRecords). */
function recordTag(team, after) {
  const label = recordLabel(team);
  return label ? `<span class="trow__rec">${after ? " · " : ""}${spoken("Record ")}${esc(label)}</span>` : "";
}

/**
 * The cards' records, shown only when every one fits on its line: when any would be cut off, none is
 * (a half-shown record reads worse than none; the game's sheet always has them).
 */
function fitRecords() {
  if (!tree?.strip.isConnected) return;
  tree.strip.classList.remove("no-records");
  const cut = [...tree.strip.querySelectorAll(".trow__sub")].some((el) => el.querySelector(".trow__rec") && el.scrollWidth > el.clientWidth + 1);
  tree.strip.classList.toggle("no-records", cut);
}

// ---------------------------------------------------- tree layout + lines

let tree = null; // the rendered tree: elements and measurements
let bracketOpened = null; // which bracket (season:class:date:team) was last opened, for openingColumn

/**
 * The round a phone's bracket opens at (its column): a picked team's next game, or its last if it's out;
 * else the earliest round with a game not yet played (its scores not in yet, as of the snapshot). Before
 * the playoffs, and once the championship is played, the first round.
 */
function openingColumn() {
  const { cols, results, focus, mode } = bracketData;
  const games = cols.flatMap((col, r) => col.games.map(({ game }) => ({ r, game, result: results[game.id] ?? null })));
  if (focus) {
    const next = games.find(({ game, result }) => !result && !byeSide(game) && (teamInGame(game, focus, mode)?.p ?? 0) > 0);
    const played = games.filter(({ result }) => result && (result.winner === focus || result.loser === focus));
    if (next) return next.r;
    if (played.length) return played[played.length - 1].r;
  }
  if (!games.some(({ result }) => result)) return 0;
  return games.find(({ game, result }) => !result && !byeSide(game))?.r ?? 0;
}
let treeFrame = 0;

/** Hook up the tree after it's in the page (and the open game sheet, if any). */
function wireBracket() {
  const host = document.getElementById("bracket-host");
  if (!host) {
    tree = null;
    return;
  }
  const strip = host.querySelector(".tree");
  tree = {
    strip,
    colsEl: host.querySelector(".tree__cols"),
    cols: [...host.querySelectorAll(".tcol")],
    bodies: [...host.querySelectorAll(".tcol__body")],
    slots: [...host.querySelectorAll(".tcol")].map((c) => [...c.querySelectorAll(".tslot")]),
    svg: host.querySelector(".tree__lines"),
    tabs: [...host.querySelectorAll("[data-round-jump]")],
  };
  measureTree();
  layoutTree();
  fitRecords();
  document.fonts?.ready.then(fitRecords); // (measured again once the fonts are in: they set the widths)
  strip.addEventListener("scroll", scheduleTree, { passive: true });
  refreshSheet();
}

function scheduleTree() {
  if (!treeFrame) treeFrame = requestAnimationFrame(() => { treeFrame = 0; layoutTree(); });
}

window.addEventListener("resize", () => {
  if (!tree?.strip.isConnected) return;
  measureTree();
  layoutTree();
  fitRecords();
});

/** Column positions, and on phones room after the final so it can scroll to the front. */
function measureTree() {
  const { strip, colsEl, cols } = tree;
  colsEl.style.paddingRight = "";
  tree.x = cols.map((c) => ({ left: c.offsetLeft, right: c.offsetLeft + c.offsetWidth }));
  tree.step = cols.length > 1 ? cols[1].offsetLeft - cols[0].offsetLeft : 1;
  tree.narrow = narrow();
  if (tree.narrow && cols.length) {
    const room = strip.clientWidth - cols[cols.length - 1].offsetWidth - 32;
    colsEl.style.paddingRight = `${Math.max(0, room)}px`;
  }
}

/** Place every card for the current scroll position, and redraw the lines. */
function layoutTree() {
  if (!tree?.strip.isConnected) return;
  const { strip, bodies, slots, svg, tabs, x } = tree;
  const cols = bracketData.cols;
  const focus = tree.narrow ? strip.scrollLeft / tree.step : 0;
  const { centers, height } = treeLayout(cols, focus, PITCH, CARD_H);
  slots.forEach((col, r) => col.forEach((el, i) => { el.style.transform = `translateY(${centers[r][i] - CARD_H / 2}px)`; }));
  for (const b of bodies) b.style.height = `${height}px`;
  // The final's note (where it's played, the projected champion) hangs under its card, out of the flow:
  // leave room under the column only for as much of it as reaches past the bottom (on phones, once the
  // rounds condense), so no gap sits under the bracket otherwise.
  bodies.forEach((b, r) => {
    const note = b.querySelector(".tfinal");
    const i = note ? slots[r].indexOf(note.closest(".tslot")) : -1;
    const over = i < 0 ? 0 : centers[r][i] + CARD_H / 2 + note.offsetTop - CARD_H + note.offsetHeight - height;
    b.style.marginBottom = over > 0 ? `${Math.ceil(over)}px` : "";
  });

  const path = bracketData.path;
  const plain = [];
  const lit = [];
  const firstShown = Math.floor(focus); // rounds left of this have scrolled away, and so have their lines
  cols.forEach((col, r) => {
    if (r - 1 < firstShown) return;
    col.games.forEach(({ game, feeders }, i) => {
      for (const j of feeders) {
        const x1 = x[r - 1].right;
        const x2 = x[r].left;
        const xm = (x1 + x2) / 2;
        const y1 = centers[r - 1][j];
        const y2 = centers[r][i];
        const d = `M${x1} ${y1.toFixed(1)}H${xm}V${y2.toFixed(1)}H${x2}`;
        const onPath = path && path.has(game.id) && path.has(cols[r - 1].games[j].game.id);
        (onPath ? lit : plain).push(d);
      }
    });
  });
  svg.style.top = `${bodies[0]?.offsetTop ?? 0}px`;
  svg.setAttribute("width", tree.colsEl.scrollWidth);
  svg.setAttribute("height", Math.max(height, 1));
  svg.innerHTML = `<path d="${plain.join("")}"/>${lit.length ? `<path class="is-path" d="${lit.join("")}"/>` : ""}`;

  const current = Math.round(focus);
  tabs.forEach((t, i) => t.setAttribute("aria-current", String(i === current)));
}

/** Re-render the bracket in place (half control). */
function rerenderBracket() {
  const host = document.getElementById("bracket-host");
  if (!host || !bracketData) return;
  host.innerHTML = bracketHtml();
  wireBracket();
}

// ------------------------------------------------------------ share
// "Share this bracket" and "Share this region" open a sheet to pick one of the
// images the server drew (for a bracket: which half, Projected odds or blank;
// for a region: which image, which odds; light or dark for both), see it, and
// send it: the device's share sheet with the image attached where the browser
// can, else a download, or the image's link copied. Each page describes its
// images with a spec (bracketShareSpec, regionShareSpec); the sheet is one.

// SHARE_ICON is components.js's (the page's own Share sections use it too).

let shareSheet = null;
let shareSpec = null; // what the open sheet shares (a page's spec)
const shareUi = { choice: null, page: 1, status: "", image: null }; // image: see loadShareImage
let regionShare = null; // the region page's images, when it offers them (set by regionView)
let shareOpener = null; // the button that opened the sheet, for focus when it closes

/** The share button at the right of a page's title; *what* names it ("bracket", "region"). */
function shareButton(what) {
  return `<button type="button" class="share-button" data-share-open="${what}" aria-haspopup="dialog" aria-label="Share this ${what}" title="Share this ${what}">${SHARE_ICON}</button>`;
}

/** The share button in a team's expanded row, with its name: "Share Magee". */
function teamShareButton(school) {
  return `<p class="detail__share"><button type="button" class="share-sheet__secondary" data-share-open="team" data-team="${esc(school)}" aria-haspopup="dialog">${SHARE_ICON}Share ${esc(school)}</button></p>`;
}

function shareDialog() {
  if (shareSheet) return shareSheet;
  shareSheet = document.createElement("dialog");
  shareSheet.className = "game-sheet share-sheet";
  shareSheet.setAttribute("aria-labelledby", "share-sheet-title");
  document.body.append(shareSheet);
  shareSheet.addEventListener("click", onShareClick);
  shareSheet.addEventListener("change", onShareSubject);
  shareSheet.addEventListener("change", (e) => {
    const pick = e.target.closest("[data-share-pick]");
    if (pick) chooseShare(pick.dataset.sharePick, pick.value);
  });
  // Back to the button that opened it (a page has several: the region's, a team's).
  shareSheet.addEventListener("close", () => (shareOpener?.isConnected ? shareOpener : document.querySelector("[data-share-open]"))?.focus({ preventScroll: true }));
  return shareSheet;
}

/** The latest update's date, as the page's controls give it ("Oct 30"), or null. */
function latestDate(summary) {
  return summary?.date?.replace(/^(Latest update|Updated) /, "") ?? null;
}

/** The bracket's images: which half (or both), Projected odds or blank, light or dark. */
function bracketShareSpec() {
  const { mode, share, season, clazz, asOf, currentSeason, summary, results } = bracketData;
  const latest = season === currentSeason;
  return {
    title: latest ? `Share the Class ${clazz}A bracket` : `Share the ${season} Class ${clazz}A bracket`,
    // "Class 3A · as of Oct 30" (the images' own footer says the same); a past season's, "Class 6A · 2025 season · Final".
    when: latest
      ? `Class ${clazz}A · ${latestDate(summary) ? `as of ${latestDate(summary)}` : "as of the latest update"}`
      : [`Class ${clazz}A`, `${season} season`, results.final?.winner ? "Final" : null].filter(Boolean).join(" · "),
    groups: () => [
      ...(SHARE_VIEWS.length > 1 ? [{ label: "Show", key: "view", options: SHARE_VIEWS }] : []),
      ...(share.length > 1 ? [{ label: "Odds", key: "version", options: SHARE_VERSIONS }] : []),
      { label: "Theme", key: "theme", options: SHARE_THEMES },
    ],
    defaults: shareDefaults({ half: bracketUi.half, mode, versions: share, dark: document.documentElement.classList.contains("dark") }),
    pages: () => 1,
    path: (c) => bracketImagePath(season, clazz, c),
    version: asOf,
    name: (c) => bracketImageName(season, clazz, c),
    label: (c) => bracketImageLabel(clazz, c),
    page: `${location.origin}/brackets/${clazz}a${latest ? "" : `/${season}`}`,
    latest,
    track: (c, method) => track("bracket_image_shared", { class: clazz, season, view: c.view, version: c.version, theme: c.theme, method }),
  };
}

/** A region or team choice with its image as drawn: the scenarios on one image are "scenarios-all". */
const shown = (c) => ({ ...c, image: shownImage(c) });

/** What the region page's share sheet can share, for its first control: the region, or one of its teams. */
function shareSubjects() {
  const { clazz, region, teams } = regionShare;
  return [{ key: "", label: `Region ${region}-${clazz}A` }, ...teams.map((school) => ({ key: school, label: school }))];
}

/**
 * The region's images: which image (the overview, its scenarios when it has them), Projected or
 * Toss-up odds, light or dark. Its index (written with the images) says which there are and how
 * many pages each has; without one, the overview alone.
 */
async function regionShareSpec() {
  const { season, current, clazz, region, asOf, modes, mode, summary } = regionShare;
  const index = await regionIndex();
  return {
    title: `Share Region ${region}-${clazz}A`,
    subjects: shareSubjects(),
    subject: "",
    when: latestDate(summary) ? `As of ${latestDate(summary)}` : "As of the latest update", // (the title names the region)
    groups: (c) => {
      const images = regionImages(index, c);
      const oneImage = c.image === "scenarios" && regionPages(index, { ...c, image: "scenarios-all" }) > 0;
      return [
        ...(images.length > 1 ? [{ label: "Image", key: "image", options: images }] : []),
        ...(oneImage ? [{ label: "Layout", key: "layout", options: SHARE_LAYOUTS }] : []),
        ...(modes.length > 1 ? [{ label: "Odds", key: "mode", options: REGION_MODES }] : []),
        { label: "Theme", key: "theme", options: SHARE_THEMES },
      ];
    },
    defaults: { ...regionShareDefaults({ mode, modes, dark: document.documentElement.classList.contains("dark") }), layout: "pages" },
    // An image a mode or theme doesn't have (none to show there) falls back to the overview; the
    // scenarios on one image, to their pages.
    fix: (c) => {
      const laid = regionPages(index, shown(c)) > 0 ? c : { ...c, layout: "pages" };
      return regionPages(index, shown(laid)) > 0 ? laid : { ...laid, image: "overview" };
    },
    pages: (c) => Math.max(1, regionPages(index, shown(c))),
    path: (c, page, pages) => regionImagePath(season, clazz, region, shown(c), page, pages),
    version: asOf,
    name: (c, page, pages) => regionImageName(season, clazz, region, shown(c), page, pages),
    label: (c) => regionImageLabel(clazz, region, shown(c)),
    page: `${location.origin}/standings/${clazz}a/${region}${current ? "" : `/${season}`}`,
    latest: true,
    track: (c, method) => track("region_image_shared", { class: clazz, region, season, image: shownImage(c), mode: c.mode, theme: c.theme, method }),
  };
}

/** The region's index of its images (see regionShareSpec), or null without one. */
async function regionIndex() {
  const { season, clazz, region, asOf } = regionShare;
  try {
    const res = await fetch(`${regionIndexPath(season, clazz, region)}${asOf ? `?v=${encodeURIComponent(asOf)}` : ""}`);
    return res.ok ? await res.json() : null;
  } catch {
    return null;
  }
}

/**
 * A team's images, from its row on the region page: its season (games, odds, standings, playoff
 * road) and, while there's something left to decide for it, what has to happen; in Projected or
 * Toss-up odds, light or dark. Its region's index says which there are and how many pages each has.
 */
async function teamShareSpec(school) {
  const { season, current, clazz, region, asOf, modes, mode, summary } = regionShare;
  const index = await regionIndex();
  return {
    title: `Share ${school}`,
    subjects: shareSubjects(),
    subject: school,
    when: `Region ${region}-${clazz}A · ${latestDate(summary) ? `as of ${latestDate(summary)}` : "as of the latest update"}`,
    groups: (c) => {
      const images = teamImages(index, school, c);
      const oneImage = c.image === "scenarios" && teamPages(index, school, { ...c, image: "scenarios-all" }) > 0;
      return [
        ...(images.length > 1 ? [{ label: "Image", key: "image", options: images }] : []),
        ...(oneImage ? [{ label: "Layout", key: "layout", options: SHARE_LAYOUTS }] : []),
        ...(modes.length > 1 ? [{ label: "Odds", key: "mode", options: REGION_MODES }] : []),
        { label: "Theme", key: "theme", options: SHARE_THEMES },
      ];
    },
    defaults: { ...regionShareDefaults({ mode, modes, dark: document.documentElement.classList.contains("dark") }), image: "season", layout: "pages" },
    // An image a mode or theme doesn't have (nothing to show there) falls back to the season; what has
    // to happen on one image, to its pages.
    fix: (c) => {
      const laid = teamPages(index, school, shown(c)) > 0 ? c : { ...c, layout: "pages" };
      return teamPages(index, school, shown(laid)) > 0 ? laid : { ...laid, image: "season" };
    },
    pages: (c) => Math.max(1, teamPages(index, school, shown(c))),
    path: (c, page, pages) => teamImagePath(season, clazz, region, school, shown(c), page, pages),
    version: asOf,
    name: (c, page, pages) => teamImageName(season, school, shown(c), page, pages),
    label: (c) => teamImageLabel(season, school, shown(c)),
    page: `${location.origin}/standings/${clazz}a/${region}${current ? "" : `/${season}`}?team=${slugify(school)}`,
    latest: true,
    track: (c, method) => track("team_image_shared", { class: clazz, region, season, team: school, image: shownImage(c), mode: c.mode, theme: c.theme, method }),
  };
}

/** Open the share sheet on *spec*; *carry* keeps choices from the sheet it replaces (its odds and theme). */
function openShare(spec, carry = {}) {
  shareSpec = spec;
  const choice = { ...spec.defaults, ...carry };
  shareUi.choice = spec.fix ? spec.fix(choice) : choice;
  shareUi.page = 1;
  shareUi.status = "";
  const s = shareDialog();
  s.innerHTML = shareHtml();
  if (!s.open) s.showModal();
  loadShareImage();
}

/** How many pages the chosen image has. */
const sharePages = () => shareSpec.pages(shareUi.choice);

/** A page's address, fresh for this update (the file at its address is replaced each update). */
function shareSrc(page = shareUi.page) {
  const { path, version } = shareSpec;
  return `${path(shareUi.choice, page, sharePages())}${version ? `?v=${encodeURIComponent(version)}` : ""}`;
}

/**
 * Fetch every page of the chosen image ahead of a tap on Share, which must hand them over at once to
 * keep the tap's permission. shareUi.image: { key, blobs } once loaded, or { key, failed }.
 */
async function loadShareImage() {
  const pages = sharePages();
  const key = `${shareSrc(1)}|${pages}`;
  if (shareUi.image?.key === key) return;
  shareUi.image = { key };
  try {
    const blobs = await Promise.all(Array.from({ length: pages }, async (_, i) => {
      const res = await fetch(shareSrc(i + 1));
      if (!res.ok) throw new Error(String(res.status));
      return res.blob();
    }));
    if (shareUi.image?.key === key) shareUi.image = { key, blobs };
  } catch {
    if (shareUi.image?.key === key) shareUi.image = { key, failed: true };
  }
  if (shareUi.image?.key === key) refreshShare();
}

const canShareFiles = () => {
  try {
    return Boolean(navigator.canShare?.({ files: [new File([""], "x.png", { type: "image/png" })] }));
  } catch {
    return false;
  }
};

/** The share sheet's first control on a region page: share the region, or one of its teams. */
function subjectControl(spec) {
  const options = spec.subjects.map((o) => `<option value="${esc(o.key)}"${o.key === spec.subject ? " selected" : ""}>${esc(o.label)}</option>`);
  return `<div class="share-sheet__group">
      <label class="share-sheet__label" for="share-subject">Share</label>
      <select class="share-sheet__select" id="share-subject" data-share-subject>${options.join("")}</select>
    </div>`;
}

/** A spec field that's either fixed or follows the choice (a function of it). */
const byChoice = (value, c) => (typeof value === "function" ? value(c) : value);

function shareHtml() {
  const spec = shareSpec;
  const c = shareUi.choice;
  const pages = sharePages();
  const note = (text) => (text ? `<p class="share-sheet__note muted">${esc(text)}</p>` : "");
  // A row of buttons, or a dropdown (select: true); either can carry a note. An option with no image
  // (disabled) isn't offered at all.
  const group = ({ label, key, options: all, select = false, note: why = "" }) => {
    const options = all.filter((o) => !o.disabled);
    return select
    ? `<div class="share-sheet__group">
      <label class="share-sheet__label" for="share-pick-${esc(key)}">${esc(label)}</label>
      <select class="share-sheet__select" id="share-pick-${esc(key)}" data-share-pick="${esc(key)}">${options.map((o) => `<option value="${esc(o.key)}"${c[key] === o.key ? " selected" : ""}>${esc(o.label)}</option>`).join("")}</select>
      ${note(why)}
    </div>`
    : `<div class="share-sheet__group" role="group" aria-label="${esc(label)}">
      <p class="share-sheet__label" aria-hidden="true">${esc(label)}</p>
      <div class="half-control">${options.map((o) => `<button type="button" class="half-control__item" data-share-opt="${key}:${o.key}" aria-pressed="${c[key] === o.key}">${esc(o.label)}</button>`).join("")}</div>
      ${note(why)}
    </div>`;
  };
  const img = shareUi.image;
  const ready = Boolean(img?.blobs);
  const label = spec.label(c);
  const preview = img?.failed
    ? '<p class="share-sheet__missing muted">This image isn’t available yet. It’s drawn after each update, so try again later.</p>'
    : `<img class="share-sheet__preview" src="${esc(shareSrc())}" alt="${esc(pages > 1 ? `${label}, page ${shareUi.page} of ${pages}` : label)}">`;
  const pager = pages > 1
    ? `<div class="share-sheet__pager">
        <button type="button" class="share-sheet__secondary" data-share-page="prev"${shareUi.page === 1 ? " disabled" : ""} aria-label="Previous page">‹</button>
        <span aria-live="polite">Page ${shareUi.page} of ${pages}</span>
        <button type="button" class="share-sheet__secondary" data-share-page="next"${shareUi.page === pages ? " disabled" : ""} aria-label="Next page">›</button>
      </div>`
    : "";
  const disabled = ready ? "" : " disabled";
  return `<div class="game-sheet__head">
      <div><h2 class="game-sheet__title" id="share-sheet-title" tabindex="-1" autofocus>${esc(byChoice(spec.title, c))}</h2>
        <p class="game-sheet__prov provenance">${esc(byChoice(spec.when, c))}</p></div>
      <button type="button" class="game-sheet__close" data-share-close>${CLOSE}<span class="visually-hidden">Close</span></button>
    </div>
    <div class="game-sheet__body share-sheet__body">
      ${spec.subjects ? subjectControl(spec) : ""}
      ${spec.groups(c).map(group).join("")}
      <div class="share-sheet__frame">${preview}</div>
      ${pager}
      <div class="share-sheet__actions">
        ${canShareFiles() ? `<button type="button" class="share-sheet__primary" data-share-act="share"${disabled}>${SHARE_ICON}Share${pages > 1 ? ` ${pages} images` : ""}</button>` : ""}
        <button type="button" class="share-sheet__secondary" data-share-act="download"${disabled}>${pages > 1 ? `Download ${pages} images` : "Download image"}</button>
        <button type="button" class="share-sheet__secondary" data-share-act="copy"${img?.failed ? " disabled" : ""}>${pages > 1 ? "Copy this page’s link" : "Copy image link"}</button>
      </div>
      <p class="share-sheet__status muted" role="status">${esc(shareUi.status)}</p>
    </div>`;
}

/**
 * Redraw the open share sheet (an option chosen, the image loaded), keeping focus on the same control,
 * and the preview steady: the same image keeps its element (drawing it again would blank it a moment),
 * and a new one waits, the old one faded in its place, until it can be drawn.
 */
function refreshShare() {
  if (!shareSheet?.open) return;
  const focused = document.activeElement?.closest?.("[data-share-opt], [data-share-act], [data-share-page], [data-share-pick]");
  const key = focused?.dataset.shareOpt ?? focused?.dataset.shareAct ?? focused?.dataset.sharePage ?? focused?.dataset.sharePick;
  const shown = shareSheet.querySelector(".share-sheet__preview");
  shareSheet.innerHTML = shareHtml();
  steadyPreview(shown);
  const again = key && shareSheet.querySelector(
    `[data-share-opt="${CSS.escape(key)}"], [data-share-act="${CSS.escape(key)}"], [data-share-page="${CSS.escape(key)}"], [data-share-pick="${CSS.escape(key)}"]`,
  );
  (again && !again.disabled ? again : shareSheet.querySelector(".game-sheet__title"))?.focus({ preventScroll: true });
}

/** The preview just drawn, in place of *shown* (the one before it, or null): see refreshShare. */
function steadyPreview(shown) {
  const next = shareSheet.querySelector(".share-sheet__preview");
  if (!shown || !next || !shown.complete || !shown.naturalWidth) return;
  if (shown.getAttribute("src") === next.getAttribute("src")) {
    shown.alt = next.alt;
    shown.classList.remove("is-stale");
    next.replaceWith(shown);
    return;
  }
  if (next.complete && next.naturalWidth) return; // already loaded: nothing to wait for
  shown.classList.add("is-stale");
  shown.alt = "";
  next.replaceWith(shown);
  const swap = () => {
    if (shown.isConnected) shown.replaceWith(next);
  };
  (next.decode ? next.decode() : Promise.reject()).then(swap, () => {
    // Couldn't be drawn (or no decode()): swap once it's loaded, or it failed, whichever comes.
    if (next.complete) {
      swap();
    } else {
      next.addEventListener("load", swap, { once: true });
      next.addEventListener("error", swap, { once: true });
    }
  });
}

/** The region page's sheet switched between the region and one of its teams: the same sheet, for that. */
async function onShareSubject(e) {
  const select = e.target.closest("[data-share-subject]");
  if (!select || !regionShare) return;
  const school = select.value;
  const { mode, theme } = shareUi.choice;
  const { clazz, region } = regionShare;
  if (school) track("team_share_opened", { class: clazz, region, team: school });
  else track("region_share_opened", { class: clazz, region });
  openShare(school ? await teamShareSpec(school) : await regionShareSpec(), { mode, theme });
  shareSheet.querySelector("[data-share-subject]")?.focus({ preventScroll: true });
}

/** One of the sheet's choices changed (a button, or a dropdown): the image it now names. */
function chooseShare(key, value) {
  const next = { ...shareUi.choice, [key]: value };
  shareUi.choice = shareSpec.fix ? shareSpec.fix(next) : next;
  shareUi.page = 1;
  shareUi.status = "";
  refreshShare();
  loadShareImage();
}

function onShareClick(e) {
  if (e.target === shareSheet || e.target.closest("[data-share-close]")) {
    shareSheet.close();
    return;
  }
  const opt = e.target.closest("[data-share-opt]");
  if (opt) {
    const at = opt.dataset.shareOpt.indexOf(":");
    chooseShare(opt.dataset.shareOpt.slice(0, at), opt.dataset.shareOpt.slice(at + 1));
    return;
  }
  const turn = e.target.closest("[data-share-page]");
  if (turn && !turn.disabled) {
    shareUi.page = Math.min(sharePages(), Math.max(1, shareUi.page + (turn.dataset.sharePage === "next" ? 1 : -1)));
    shareUi.status = "";
    refreshShare();
    return;
  }
  const act = e.target.closest("[data-share-act]");
  if (act && !act.disabled) shareAction(act.dataset.shareAct);
}

async function shareAction(how) {
  const spec = shareSpec;
  const c = shareUi.choice;
  const pages = sharePages();
  const names = Array.from({ length: pages }, (_, i) => spec.name(c, i + 1, pages));
  const done = (status) => {
    spec.track(c, how);
    shareUi.status = status;
    refreshShare();
  };
  if (how === "copy") {
    try {
      await navigator.clipboard.writeText(`${location.origin}${spec.path(c, shareUi.page, pages)}`);
      const what = pages > 1 ? `Link to page ${shareUi.page} copied.` : "Link copied.";
      done(spec.latest ? `${what} It always shows the latest update.` : what);
    } catch {
      shareUi.status = "Couldn’t copy the link here.";
      refreshShare();
    }
    return;
  }
  const blobs = shareUi.image?.blobs;
  if (!blobs) return;
  if (how === "share") {
    const files = blobs.map((blob, i) => new File([blob], names[i], { type: "image/png" }));
    try {
      await navigator.share({ files, title: spec.label(c), text: `${spec.label(c)}: ${byChoice(spec.page, c)}` });
      done("");
    } catch (err) {
      if (err?.name === "AbortError") return; // closed the share sheet
      shareUi.status = `Couldn’t open sharing here; download the ${pages > 1 ? "images" : "image"} instead.`;
      refreshShare();
    }
    return;
  }
  for (const [i, blob] of blobs.entries()) {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = names[i];
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
    if (i < blobs.length - 1) await new Promise((r) => setTimeout(r, 300)); // one at a time, so none is dropped
  }
  done(pages > 1 ? `Downloaded ${pages} images.` : "Downloaded.");
}

// ------------------------------------------------------------ game sheet
// Tapping a game opens a sheet (a bottom sheet on phones, a dialog on wide
// screens) with every team that could fill each side and the likeliest
// matchups, or a picked team's possible opponents there.

let sheet = null;
let sheetFocus = null; // a selector to focus once the sheet re-renders (the team just picked)

function gameSheet() {
  if (sheet) return sheet;
  sheet = document.createElement("dialog");
  sheet.className = "game-sheet";
  sheet.setAttribute("aria-labelledby", "game-sheet-title");
  document.body.append(sheet);
  sheet.addEventListener("click", onSheetClick);
  sheet.addEventListener("close", () => {
    const id = bracketUi.open;
    bracketUi.open = null;
    if (id) document.querySelector(`[data-game-open="${CSS.escape(id)}"]`)?.focus({ preventScroll: true });
  });
  return sheet;
}

function openSheet(id) {
  bracketUi.open = id;
  const s = gameSheet();
  s.innerHTML = sheetHtml(id);
  if (!s.open) s.showModal();
  s.scrollTop = 0; // the whole sheet scrolls when the screen is small (or zoomed in), else just its body
  s.querySelector(".game-sheet__body").scrollTop = 0;
}

/** After a re-render (a team picked in the sheet, odds changed), show the open game's new numbers. */
function refreshSheet() {
  if (!sheet?.open || !bracketUi.open) return;
  const body = sheet.querySelector(".game-sheet__body");
  const top = body?.scrollTop ?? 0;
  const outer = sheet.scrollTop;
  const how = document.activeElement?.closest?.("[data-how]")?.dataset.how;
  if (how && !sheetFocus) sheetFocus = `[data-how="${CSS.escape(how)}"]`;
  sheet.innerHTML = sheetHtml(bracketUi.open);
  sheet.querySelector(".game-sheet__body").scrollTop = top;
  sheet.scrollTop = outer;
  // The control that was focused was just replaced; keep focus in the sheet,
  // on the same team if one was just picked.
  const want = sheetFocus && sheet.querySelector(sheetFocus);
  sheetFocus = null;
  if (!sheet.contains(document.activeElement)) (want ?? sheet.querySelector(".game-sheet__title"))?.focus({ preventScroll: true });
}

function sheetHtml(id) {
  const game = bracketData.games.find((g) => g.id === id);
  if (!game) return "";
  const result = bracketData.results[game.id] ?? null;
  const state = gameState(game, result);
  const host = settledHost(game);
  const bye = byeSide(game);
  const { order, joiner } = gameOrder(game);
  const sideOf = (k) => (k === "a" ? game.side_a : game.side_b);
  const known = order.map((k) => lockedTeam(sideOf(k)) ?? (result ? (k === "a" ? result.winner : result.loser) : null));
  const title = bye ? "Bye" : known[0] && known[1] ? `${known[0]} ${joiner} ${known[1]}` : "Who might play here";
  // Both teams known and not yet played: shown as a played game is (who hosts and why, under the two
  // teams), not as a list of one possible matchup.
  const set = !result && !bye && Boolean(lockedTeam(game.side_a) && lockedTeam(game.side_b));
  // Both teams known (set or played): the two helmets facing each other, each team under its helmet.
  const matchup = (set || (result && !bye)) && known[0] && known[1];
  // The odds mode only when the sheet shows odds: a played game's shows none, a set game's only its
  // chances to win it all and the projected champion.
  const odds = !result && (!set || Boolean(titleOdds(game)) || Boolean(shownChampion(game)));
  // A bye's title already says so.
  const kicker = [game.round, game.id !== "final" ? HALF_NAMES[game.half] : null, bye ? null : STATE_LABEL[state] || null].filter(Boolean).join(" · ");
  return `<div class="game-sheet__head">
      <div>
        <p class="game-sheet__kicker">${esc(kicker)}</p>
        <h2 class="game-sheet__title${title === "Who might play here" ? " visually-hidden" : ""}" id="game-sheet-title" tabindex="-1" autofocus>${esc(title)}</h2>
        <p class="game-sheet__prov provenance">${contextHtml(`Class ${bracketData.clazz}A`, bracketData.summary, odds ? bracketData.mode : null)}</p>
      </div>
      <button type="button" class="game-sheet__close" data-sheet-close>${CLOSE}<span class="visually-hidden">Close</span></button>
    </div>
    <div class="game-sheet__body">
      ${matchup ? matchupHelmets(known[0], gameTeam(known[0], known[1]), known[1], gameTeam(known[1], known[0]), joiner, known.map((t) => matchupTeam(t, result))) : ""}
      <div class="bgame bgame--sheet">
        ${matchup ? "" : bracketSide(game, order[0], result, host)}
        ${bye || matchup ? "" : `<div class="bgame__vs" aria-hidden="true"><span>${joiner}</span></div>
        ${bracketSide(game, order[1], result, host)}`}
        ${host === "neutral" && !bye ? siteLine(game) : ""}
        ${playedReason(game, result, set)}
        ${shownChampion(game) ? championLine(shownChampion(game)) : ""}
      </div>
      ${result ? "" : set ? (titleOdds(game) ? `<div class="bgame__detail">${titleOdds(game)}</div>` : "") : `<div class="bgame__detail">${gameDetail(game)}</div>`}
      <p class="game-sheet__hint muted">Pick a team to follow its path through the bracket.</p>
      ${!result && lockedTeam(game.side_a) && lockedTeam(game.side_b) ? `<p class="report-line"><button type="button" class="link-button" data-playoff-report="${esc(game.id)}">Already played? Report the final score.</button></p>` : ""}
      <p class="report-line"><button type="button" class="link-button" data-feedback="odds" data-about="${esc(game.round)}">Does something look wrong in this game? Let us know.</button></p>
    </div>`;
}

function onSheetClick(e) {
  if (e.target === sheet || e.target.closest("[data-sheet-close]")) {
    sheet.close();
    return;
  }
  const how = e.target.closest("[data-how]");
  if (how) {
    bracketUi.how.set(how.dataset.how, how.getAttribute("aria-expanded") !== "true");
    refreshSheet();
    return;
  }
  // A link to a region leaves the bracket: close the sheet and go there in place.
  const link = e.target.closest("a[data-sheet-link]");
  if (link && !e.metaKey && !e.ctrlKey && !e.shiftKey && e.button === 0) {
    e.preventDefault();
    sheet.close();
    navigate(link.getAttribute("href"), { scroll: true });
    return;
  }
  const more = e.target.closest("[data-show-all]");
  if (more) {
    const k = more.dataset.showAll;
    if (bracketUi.showAll.has(k)) bracketUi.showAll.delete(k);
    else bracketUi.showAll.add(k);
    refreshSheet();
    sheet.querySelector(`[data-show-all="${CSS.escape(k)}"]`)?.focus({ preventScroll: true });
    return;
  }
  const report = e.target.closest("[data-playoff-report]");
  if (report) {
    const game = bracketData.games.find((g) => g.id === report.dataset.playoffReport);
    const { order, joiner } = gameOrder(game);
    const sideTeam = (k) => lockedTeam(k === "a" ? game.side_a : game.side_b);
    openFeedback({
      playoffGame: {
        season: bracketData.season, clazz: bracketData.clazz, id: game.id, round: game.round, joiner,
        teamA: sideTeam("a"), teamB: sideTeam("b"), order, scheduled: scheduledDay(game),
      },
    });
    return;
  }
  const pick = e.target.closest("[data-pick-team]");
  if (pick) {
    const team = pick.dataset.pickTeam;
    if (bracketData?.focus !== team) track("team_picked", { from: "bracket", team });
    else setPick(route.clazz, null);
    sheetFocus = `[data-pick-team="${CSS.escape(team)}"]`;
    navigate(hrefWith({ team: bracketData?.focus === team ? null : team }), { replace: true });
  }
}

/**
 * The day a playoff game was scheduled, when that's already past (the score report's date starts on it):
 * its round's day in the season's dates ("Second Round" -> "second_round"), or for the championship
 * game before the schedule has it, its kickoff's day; else null.
 */
function scheduledDay(game) {
  const key = game.round.toLowerCase().replace(/ /g, "_");
  const day = roundDays.get(`${bracketData.season}:${bracketData.clazz}`)?.[key]
    ?? (game.id === "final" ? centralDay(bracketData.venue?.kickoff) : null);
  return day && day <= today() ? day : null;
}

/** A team name that picks the team when tapped (shared with the standings via ?team=). */
function pickTeam(team) {
  const { teams, focus } = bracketData;
  const mine = team === focus;
  return `<button type="button" class="bteam__name${mine ? " is-focus" : ""}" data-pick-team="${esc(team)}" aria-pressed="${mine}">${teamMark(team, teams[team])}<span class="team-name">${esc(team)}</span></button>`;
}

/**
 * A team under its helmet in a game with both teams known (matchupHelmets): its name (which picks it),
 * once *result* is in its score (the winner's name and score in bold, the loser's muted), its seed (locked
 * in, before the game) and its record.
 */
function matchupTeam(team, result) {
  const { focus } = bracketData;
  const won = result ? team === result.winner : null;
  const score = result ? (won ? result.winnerScore : result.loserScore) : null;
  const seed = seedLabel(team);
  const record = recordLabel(team);
  const cls = won === true ? " is-winner" : won === false ? " is-loser" : "";
  return `<div class="matchup__team${cls}">`
    + `<button type="button" class="matchup__name${team === focus ? " is-focus" : ""}" data-pick-team="${esc(team)}" aria-pressed="${team === focus}">${esc(team)}${won ? spoken(", won") : ""}</button>`
    + (score != null ? `<span class="matchup__score">${spoken("Score ")}${esc(score)}</span>` : "")
    + (seed ? `<span class="matchup__fact">${result ? "" : `${LOCK}<span class="visually-hidden">Locked in: </span>`}${esc(seed)}</span>` : "")
    + (record ? `<span class="matchup__fact">${spoken("Record ")}${esc(record)}</span>` : "")
    + "</div>";
}

/** One side of a game card: a result row, a locked team, or the list of who might fill it. */
/** A team's record in the game's sheet, on a line of its own. */
function sheetRecord(team) {
  const label = recordLabel(team);
  return label ? `<span class="bteam__fact bteam__record">${spoken("Record ")}${esc(label)}</span>` : "";
}

function bracketSide(game, sideKey, result, host) {
  const { mode } = bracketData;
  const side = sideKey === "a" ? game.side_a : game.side_b;
  const homeTag = host === sideKey ? '<span class="bteam__home"><span class="visually-hidden">, </span>Home</span>' : "";
  if (result) {
    const team = lockedTeam(side) ?? (sideKey === "a" ? result.winner : result.loser);
    const won = team === result.winner;
    const score = won ? result.winnerScore : result.loserScore;
    const seed = seedLabel(team);
    return `<div class="bteam bteam--result${won ? " is-winner" : ""}">${pickTeam(team)}${score != null ? `<span class="bteam__score">${esc(score)}</span>` : ""}${seed ? `<span class="bteam__fact">${esc(seed)}</span>` : ""}${sheetRecord(team)}</div>`;
  }
  const locked = lockedTeam(side);
  if (locked) {
    const label = seedLabel(locked);
    return `<div class="bteam bteam--locked">${pickTeam(locked)}<span class="bteam__fact">${LOCK}<span class="visually-hidden">Locked in: </span>${label ? esc(label) : "Clinched a playoff spot"}</span>${homeTag}${sheetRecord(locked)}</div>`;
  }
  const list = occupants(side, mode);
  const allKey = `${game.id}:${sideKey}`;
  const showAll = bracketUi.showAll.has(allKey);
  const shown = showAll ? list : list.slice(0, LIST_CAP);
  // Where the side comes from ("Region 2 #4 Seed", "Region 1 or 2 (Any Seed)"), over who might fill it.
  const label = `<p class="bside__label">${esc(sideLabel(side.feeders))}${homeTag}</p>`;
  const more = list.length > LIST_CAP
    ? `<button type="button" class="bside__more" data-show-all="${esc(allKey)}" aria-expanded="${showAll}">${showAll ? "Show fewer" : `Show all ${list.length}`}</button>`
    : "";
  if (!list.length) return `<div class="bside">${label}<p class="bside__empty muted">No team can get here</p></div>`;
  const items = shown.map((o) => {
    const how = sideHow(game, sideKey, o.team);
    return `<li><div class="bteam">${pickTeam(o.team)}${how?.iff ? IF_TAG : ""}${oddsCell(o.p)}${how?.button ?? ""}</div>${how?.panel ?? ""}</li>`;
  });
  return `<div class="bside">${label}<ul class="bside__list">${items.join("")}</ul>${more}</div>`;
}

/** Host wording for a pairing, from whichever team is likelier to host: "60% chance Raleigh hosts". */
function hostText(team, opponent, hosts, pTeamHosts) {
  if (hosts === "neutral") return siteName(true);
  if (hosts !== "split") return "";
  return pTeamHosts >= 0.5
    ? `${formatPct(pTeamHosts)} chance ${team} hosts`
    : `${formatPct(1 - pTeamHosts)} chance ${opponent} hosts`;
}

/** "at" when the opponent would host; "vs" otherwise (the picked team hosts, either could, or a neutral site). */
const oppJoiner = (hosts) => (hosts === "opponent" ? "at" : "vs");

/** A way's host reason (bracket.js's hostReason), or "": in the past tense once the game is played, the present once it's set. */
function wayReason(game, w, a, b) {
  if (!w.why) return "";
  const state = gameState(game, bracketData.results[game.id]);
  const tense = state === "played" ? "past" : state === "determined" ? "set" : "future";
  return hostReason(w.why, w.a.feeder, w.b.feeder, a, b, bracketData.season, tense);
}

/** A played (or *set*: both teams known) game's line saying why its host hosts ("Okolona hosted; …"), or "". */
function playedReason(game, result, set = false) {
  if (!result && !set) return "";
  const team = (side) => lockedTeam(side) ?? null;
  const [a, b] = [team(game.side_a), team(game.side_b)];
  const reason = a && b ? matchupReason(game, a, b) : "";
  return reason ? `<p class="bgame__why">${esc(reason)}</p>` : "";
}

/**
 * Why the host of a pairing (side A's `a`, side B's `b`) hosts, when the host is settled and every way
 * here gives it by the same rule: one sentence, else "". The first round's host is the slot's home seed.
 */
function matchupReason(game, a, b) {
  const { games, results, mode, season } = bracketData;
  if (game.id === "final") return "";
  if (game.round === "First Round") {
    const [x, y] = [game.side_a.feeders[0], game.side_b.feeders[0]];
    const tense = results[game.id] ? "past" : "future";
    return x && y ? hostReason(hostRule("First Round", x, y, season), x, y, a, b, season, tense) : "";
  }
  const ways = matchupWays(games, results, game, a, b, mode, season);
  const reasons = new Set(ways.map((w) => wayReason(game, w, a, b)));
  return ways.length && reasons.size === 1 && !reasons.has("") ? [...reasons][0] : "";
}

// ------------------------------------------------- first-round "How?"
// A first-round side is one region's seed, so what a team needs to be there
// is its path to that seed, as the region page states it; a matchup needs
// both teams' paths. The two regions load when the sheet asks for them.

const IF_TAG = '<span class="scenario__if">IF</span>';
const regionCache = new Map(); // season:class:region:date -> { status: "loading" | "ok" | "error", data }

/** One region's standings with team scenarios, as of the bracket's date; loads it the first time, then redraws the sheet. */
function regionNeeds(region) {
  const { season, clazz, date } = bracketData;
  const key = `${season}:${clazz}:${region}:${date ?? ""}`;
  let entry = regionCache.get(key);
  if (!entry) {
    entry = { status: "loading", data: null };
    regionCache.set(key, entry);
    getJSON(`/standings/${clazz}/${region}?season=${season}&include_team_scenarios=true${date ? `&date=${date}` : ""}`)
      .then((data) => Object.assign(entry, { status: "ok", data }), () => { entry.status = "error"; })
      .then(() => refreshSheet());
  }
  return entry;
}

/** A first-round game not yet played: the only games with a "How?". */
function hasHow(game) {
  return game.round === "First Round" && game.side_a.feeders.length === 1 && game.side_b.feeders.length === 1
    && !bracketData.results[game.id];
}

/**
 * A "How?" toggle and, when open, its panel: { open, iff, button, panel }.
 * `label` says what it explains, for screen readers. `body()` gives the
 * panel as { html, iff }; `iff` when it's exactly the conditions, so the
 * row can say IF before them.
 */
function howToggle(key, label, open, body) {
  const id = `how-${key.replace(/[^a-z0-9]+/gi, "-")}`;
  const shown = open ? body() : null;
  return {
    open,
    iff: Boolean(shown?.iff),
    button: `<button type="button" class="how-toggle" data-how="${esc(key)}" aria-expanded="${open}" aria-controls="${id}">How?<span class="visually-hidden"> ${esc(label)}</span>${chevronIcon}</button>`,
    panel: shown ? `<div class="how" id="${id}">${shown.html}</div>` : "",
  };
}

/** "Region 1-6A": the region a first-round position is in, for a link to it. */
const regionName = (feeder) => `Region ${feeder.region}-${bracketData.clazz}A`;

/** A link to a region's page (with this team picked), which closes the sheet. */
function regionLink(feeder, team) {
  const href = hrefWith({ page: "region", clazz: bracketData.clazz, region: feeder.region, team });
  return `<a href="${esc(href)}" data-sheet-link>See ${esc(regionName(feeder))}</a>`;
}

/**
 * What `team` needs to be `feeder`'s seed, in parts: { state, html, iff } for
 * "loading", "error" or "exact" (its conditions, or that it's clinched, with
 * `groups`: [[]] when clinched), else
 * "open" (no exact list yet) with the region page's `caveat`, the related
 * key insight `cards` (HTML, maybe empty) and the region `link`.
 */
function needsParts(feeder, team) {
  const entry = regionNeeds(feeder.region);
  const link = `<p class="how__note">${regionLink(feeder, team)}</p>`;
  if (entry.status === "loading") return { state: "loading", html: '<p class="how__note muted">Loading…</p>' };
  if (entry.status === "error") return { state: "error", html: `<p class="how__note">This couldn't be loaded. ${regionLink(feeder, team)}</p>` };
  const needs = seedNeeds(entry.data, team, feeder.seed);
  const { teams } = bracketData;
  if (needs.kind === "paths") return { state: "exact", html: conditionGroups(needs.groups, teams), iff: true, groups: needs.groups };
  if (needs.kind === "clinched") return { state: "exact", html: `<p class="how__note">${esc(team)} has clinched this spot.</p>`, groups: [[]] };
  const cards = needs.kind === "insights"
    ? needs.cards.map((c) => `<p class="how__title">${esc(c.title)} ${IF_TAG}</p>${conditionGroups(c.groups, teams)}`).join("")
    : "";
  // The region page's own words for why there's no exact list yet.
  const left = entry.data.remaining_games?.length ?? 0;
  const caveat = entry.data.scenarios_available ? "" : `Full scenarios appear once five or fewer region games remain; ${left} are left.`;
  return { state: "open", cards, caveat, link };
}

/** The region page's caveat as a note, with its "Until then" when insights follow. */
const caveatNote = (caveat, withCards) => (caveat
  ? `<p class="how__note muted">${caveat}${withCards ? " Until then, these are results that settle a spot no matter what else happens." : ""}</p>`
  : "");

/** What `team` needs to be the side's seed, as a panel ({ html, iff }; see howToggle). */
function needsHtml(feeder, team) {
  const parts = needsParts(feeder, team);
  if (parts.state !== "open") return parts;
  return { html: `${caveatNote(parts.caveat, Boolean(parts.cards))}${parts.cards}${parts.link}` };
}

/**
 * A side's team "How?", open by default for the picked team. In the first
 * round, what it needs to be this seed; later, to get here: a seed that leads
 * here, then each playoff game on the way.
 */
function sideHow(game, sideKey, team) {
  const side = sideKey === "a" ? game.side_a : game.side_b;
  if (bracketData.results[game.id] || side.bye || lockedTeam(side)) return null;
  // By side too: in a later round a team can be on both sides (by different seeds).
  const key = `${game.id}:${sideKey}:${team}`;
  const open = bracketUi.how.get(key) ?? team === bracketData.focus;
  if (hasHow(game)) {
    const feeder = side.feeders[0];
    return howToggle(key, `What ${team} needs to be the ${positionName(feeder)}`, open, () => needsHtml(feeder, team));
  }
  const ways = pathTo(bracketData.games, bracketData.results, game, sideKey, team, bracketData.mode);
  if (!ways.length) return null;
  return howToggle(key, `What ${team} needs to reach this ${game.round.replace(/s$/, "")} game`, open, () => pathHtml(ways, team));
}

/**
 * A team's ways to a later-round game (bracket.js's `pathTo`) as a panel:
 * each seed that leads here, labeled, with its conditions and the playoff
 * games it has to win, one chip each; several seeds are alternatives
 * separated by OR (no "ONE OF" box: they're the whole answer, so "one of
 * them" goes without saying).
 */
function pathHtml(ways, team) {
  const { teams } = bracketData;
  const parts = ways.map((w) => (w.seedLocked ? { state: "exact", groups: [[]] } : needsParts(w.feeder, team)));
  if (parts.some((x) => x.state === "loading" || x.state === "error")) return parts.find((x) => x.state === "loading") ?? parts.find((x) => x.state === "error");
  const shown = ways.map((w, i) => {
    // Which seed it's by, while that's still open; a clinched seed goes without saying.
    const label = w.seedLocked ? "" : `<p class="how__as">As the ${esc(positionName(w.feeder))}</p>`;
    const wins = w.wins.map((x) => ({ type: "playoff_win", school: team, ...x }));
    const part = parts[i];
    if (part.state === "exact") {
      // The regular season first, then the playoff games: in the order they're played.
      return `${label}<div>${conditionsThen(allOf([part.groups]), wins, teams)}</div>`;
    }
    // No exact list for this seed yet: what there is, then the games.
    return `${label}${part.cards}${wins.length ? `<p class="how__note">With this seed, it has to win:</p>${conditionGroups([wins], teams)}` : ""}`;
  });
  // A team's seeds are all in its own region, so the region's caveat and link are said once.
  const open = parts.filter((x) => x.state === "open");
  const before = open.length ? caveatNote(open[0].caveat, open.some((x) => x.cards)) : "";
  const after = open.length ? open[0].link : "";
  const iff = !open.length;
  const body = shown.length === 1 ? `<div>${shown[0]}</div>` : alternatives(shown);
  return { html: `${before}${body}${after}`, iff };
}

/**
 * Ways that are the whole of a "How?" panel (or of one host's section), as
 * alternatives separated by OR. No "ONE OF" box: with nothing else around
 * them, that any one of them will do goes without saying.
 */
function alternatives(ways) {
  return `<div class="conditions">${ways.map((x) => `<div class="how__way">${x}</div>`).join('<div class="or"><span>OR</span></div>')}</div>`;
}

/** A matchup's "How?" (`a` from side A, `b` from side B): both teams' paths at once, when both are known. */
function matchupHow(game, a, b, note = "") {
  if (bracketData.results[game.id]) return null;
  if (!hasHow(game)) return laterMatchupHow(game, a, b, note);
  const parts = [[game.side_a, a], [game.side_b, b]].filter(([side]) => !lockedTeam(side));
  if (!parts.length) return null;
  const key = `${game.id}:${a}|${b}`;
  const open = bracketUi.how.get(key) ?? false;
  return howToggle(key, `What it takes for ${a} and ${b} to meet here`, open, () => {
    const loaded = parts.map(([side, team]) => ({ side, team, entry: regionNeeds(side.feeders[0].region) }));
    if (loaded.some((x) => x.entry.status === "loading")) return { html: '<p class="how__note muted">Loading…</p>' };
    const needs = loaded.map((x) => (x.entry.status === "ok" ? seedNeeds(x.entry.data, x.team, x.side.feeders[0].seed) : null));
    // Both paths known: one set of conditions, everything joined by AND.
    if (needs.every((n) => n && (n.kind === "paths" || n.kind === "clinched"))) {
      // One block, so the panel's spacing doesn't pull the "AND ONE OF" box off the line joining it to what's above.
      const all = allOfConditions(allOf(needs.map((n) => (n.kind === "paths" ? n.groups : [[]]))), bracketData.teams);
      return { html: `<div>${all}</div>`, iff: true };
    }
    // Otherwise each team's part on its own.
    const blocks = loaded.map((x) => `<p class="how__title">${esc(x.team)} as the ${esc(positionName(x.side.feeders[0]))}</p>${needsHtml(x.side.feeders[0], x.team).html}`);
    return { html: blocks.join("") };
  });
}

/**
 * A later-round matchup's "How?": each pairing of the two teams' ways here
 * (bracket.js's `matchupWays`), its regular-season results first, then each
 * playoff game in the order they're played. When the host depends on the
 * way, one section per host, "{team} hosts IF", likelier host first.
 * Pairings of two teams of one region that its scenarios never have
 * together are left out. Without exact scenarios, each team's own way.
 */
function laterMatchupHow(game, a, b, note = "") {
  const { games, results, mode, season, teams } = bracketData;
  const all = matchupWays(games, results, game, a, b, mode, season);
  if (!all.length) return null;
  const key = `${game.id}:${a}|${b}`;
  const open = bracketUi.how.get(key) ?? false;
  return howToggle(key, `What it takes for ${a} and ${b} to meet here`, open, () => {
    const part = (w, team) => (w.seedLocked ? { state: "exact", groups: [[]] } : needsParts(w.feeder, team));
    const parts = all.map((w) => [part(w.a, a), part(w.b, b)]);
    if (parts.flat().some((x) => x.state === "loading")) return { html: '<p class="how__note muted">Loading…</p>' };
    if (parts.flat().some((x) => x.state !== "exact")) {
      // No exact list yet for a seed: each team's own way here.
      const own = [["a", a], ["b", b]].map(([k, team]) => {
        const ways = pathTo(games, results, game, k, team, mode);
        return `<p class="how__title">${esc(team)}</p>${ways.length ? pathHtml(ways, team).html : ""}`;
      });
      return { html: own.join("") };
    }
    const possible = all.map((w, i) => ({ w, i })).filter(({ w }) => {
      if (w.a.feeder.region !== w.b.feeder.region || (w.a.seedLocked && w.b.seedLocked)) return true;
      return seedsTogether(regionNeeds(w.a.feeder.region).data, a, w.a.feeder.seed, b, w.b.feeder.seed) !== false;
    });
    const drawn = ({ w, i }) => {
      // Each team's seed while it's still open; a clinched one goes without saying.
      const seeds = [[w.a, a], [w.b, b]].filter(([x]) => !x.seedLocked).map(([x, team]) => `${esc(team)} as the ${esc(positionName(x.feeder))}`);
      const label = seeds.length ? `<p class="how__as">${seeds.join(" · ")}</p>` : "";
      const wins = [...w.a.wins.map((x) => ({ type: "playoff_win", school: a, ...x })), ...w.b.wins.map((x) => ({ type: "playoff_win", school: b, ...x }))]
        .sort((x, y) => x.depth - y.depth);
      // (Not the line under the matchup again: a reason of its own only when the ways differ.)
      const why = wayReason(game, w, a, b);
      return `${label}<div>${conditionsThen(allOf([parts[i][0].groups, parts[i][1].groups]), wins, teams)}</div>${why && why !== note ? `<p class="how__why">${esc(why)}</p>` : ""}`;
    };
    const block = (list) => (list.length === 1 ? `<div>${drawn(list[0])}</div>` : alternatives(list.map(drawn)));
    const hosts = [...new Set(possible.map(({ w }) => w.host))];
    if (hosts.length < 2) return { html: block(possible), iff: true };
    // Likelier host first.
    const hostA = gameMatchups(game, mode).find((m) => m.a === a && m.b === b)?.hostA ?? 0.5;
    const order = hostA >= 0.5 ? ["a", "b"] : ["b", "a"];
    const sections = order.map((h) => `<p class="how__title">${esc(h === "a" ? a : b)} hosts ${IF_TAG}</p>${block(possible.filter(({ w }) => w.host === h))}`);
    return { html: sections.join("") };
  });
}

/** Expanded game: a picked team's opponents here, or both sides and their possible matchups. */
function gameDetail(game) {
  const { mode, focus, teams } = bracketData;
  const bye = byeSide(game);
  if (bye) {
    const [mine, missing] = bye === "a" ? [game.side_b, game.side_a] : [game.side_a, game.side_b];
    const who = lockedTeam(mine) ?? `the ${positionName(mine.feeders[0])}`;
    return `<p class="bgame__note">There is no ${esc(positionName(missing.feeders[0]))}, so ${esc(who)} gets a bye.</p>`;
  }
  if (game.matchups == null) {
    return `<p class="bgame__note muted">Matchup odds aren’t available for this game yet.</p>${titleOdds(game)}`;
  }
  const here = focus ? teamInGame(game, focus, mode) : null;
  if (here && (here.p > 0 || here.locked)) {
    const opp = opponentsFor(game, focus, mode);
    const intro = here.locked ? `${focus}’s possible opponents here` : `If ${focus} gets here (${formatPct(here.p)} chance)`;
    // These are conditional odds; say so, so they aren't read as the chance the game happens.
    const measure = here.locked ? "Chance of facing each one" : `Chance of facing each one, if ${focus} gets here`;
    return `<h3 class="bgame__heading">${esc(intro)}</h3>
      <p class="muted bgame__count">${esc(measure)}</p>
      <ol class="opp-list">${opp.map((o) => {
        // Which side each is on, from the matchup itself: in a later round the picked team can be on either.
        const aFirst = (game.matchups ?? []).some((m) => m.team_a === focus && m.team_b === o.opponent);
        const settled = o.hosts === "team" || o.hosts === "opponent";
        const reason = settled ? (aFirst ? matchupReason(game, focus, o.opponent) : matchupReason(game, o.opponent, focus)) : "";
        const note = hostText(focus, o.opponent, o.hosts, o.pTeamHosts) || reason;
        const how = aFirst || (here.sides[0] === "a" && !(game.matchups ?? []).some((m) => m.team_a === o.opponent && m.team_b === focus))
          ? matchupHow(game, focus, o.opponent, note) : matchupHow(game, o.opponent, focus, note);
        return `<li><span class="mu__teams"><span class="mu__line"><span class="vs">${oppJoiner(o.hosts)}</span>${teamLabel(o.opponent, teams)}${how?.iff ? IF_TAG : ""}</span></span>${oddsCell(o.p)}${how?.button ?? ""}${note ? `<span class="opp-list__host">${esc(note)}</span>` : ""}${how?.panel ?? ""}</li>`;
      }).join("")}</ol>${titleOdds(game)}`;
  }
  const ms = gameMatchups(game, mode);
  const hidden = game.other?.count ?? 0; // possible pairings under 0.5% in both modes, not listed
  const rows = ms.map((m) => {
    // Home team last ("Clinton at Booneville"); "vs" when the host isn't settled or the site is neutral.
    const h = hosting(m.hostA);
    const [away, home] = h.host === "a" ? [m.b, m.a] : [m.a, m.b];
    const joiner = h.host === "a" || h.host === "b" ? "at" : "vs";
    const note = hostText(m.a, m.b, h.host === "a" ? "team" : h.host === "b" ? "opponent" : h.host, h.p)
      || (h.host === "a" || h.host === "b" ? matchupReason(game, m.a, m.b) : "");
    const how = matchupHow(game, m.a, m.b, note);
    return `<li><span class="mu__teams"><span class="mu__line"><span class="vs"></span>${teamLabel(away, teams)}</span><span class="mu__line"><span class="vs">${joiner}</span>${teamLabel(home, teams)}${how?.iff ? IF_TAG : ""}</span></span>${oddsCell(m.p)}${how?.button ?? ""}${note ? `<span class="opp-list__host">${esc(note)}</span>` : ""}${how?.panel ?? ""}</li>`;
  });
  if (!ms.length) {
    return `<p class="muted bgame__count">So many teams could still meet here that ${hidden ? `none of the ${hidden} possible pairings has` : "no single matchup has"} even a 0.5% chance yet.</p>${titleOdds(game)}`;
  }
  // Each side's teams are listed above it, so the matchups follow directly.
  return `<h3 class="bgame__heading bgame__heading--section">Possible matchups</h3>
    <ol class="opp-list opp-list--matchups">${rows.join("")}</ol>
    ${hidden ? `<p class="muted bgame__count">Not showing ${hidden} other possible ${hidden === 1 ? "pairing" : "pairings"}, each under 0.5%</p>` : ""}
    ${titleOdds(game)}`;
}

/** The championship game, still to play: each team's chance to win it all, likeliest first. */
function titleOdds(game) {
  const { mode, teams, results } = bracketData;
  if (results[game.id]) return "";
  const list = championOdds(game, mode);
  if (!list.length) return "";
  const allKey = `${game.id}:title`;
  const showAll = bracketUi.showAll.has(allKey);
  const shown = showAll ? list : list.slice(0, LIST_CAP);
  const more = list.length > LIST_CAP
    ? `<button type="button" class="bside__more" data-show-all="${esc(allKey)}" aria-expanded="${showAll}">${showAll ? "Show fewer" : `Show all ${list.length}`}</button>`
    : "";
  return `<h3 class="bgame__heading bgame__heading--section">Chance to win the state championship</h3>
    <ol class="opp-list">${shown.map((o) => `<li><span class="mu__teams"><span class="mu__line">${teamLabel(o.team, teams)}</span></span>${oddsCell(o.p)}</li>`).join("")}</ol>${more}`;
}

app.addEventListener("click", (e) => {
  const explain = e.target.closest("[data-explain-open]");
  if (explain) {
    const i = Number(explain.dataset.explainOpen);
    track("scenario_explanation_opened", { place: explainData?.place, scenario: explainData?.cards[i]?.label });
    openExplanation(i);
    return;
  }
  // A region's heading on the Regions page, to its standings.
  const regionLink = e.target.closest(".regions-list__name a");
  if (regionLink && regionsState) {
    const region = Number(regionLink.getAttribute("href").match(/\/standings\/[1-7]a\/(\d+)/)?.[1]) || null;
    track("regions_region_opened", { class: regionsState.clazz, region, season: regionsState.season });
  }
  const shareOpen = e.target.closest("[data-share-open]");
  if (shareOpen) {
    shareOpener = shareOpen;
    if (shareOpen.dataset.shareOpen === "team" && regionShare) {
      track("team_share_opened", { class: regionShare.clazz, region: regionShare.region, team: shareOpen.dataset.team });
      teamShareSpec(shareOpen.dataset.team).then(openShare);
    } else if (shareOpen.dataset.shareOpen === "map" && route.page === "counties") {
      track("regions_share_opened", { class: null, team: null, view: route.countyName ? sheetView() : "counties", county: route.countyName ?? null });
      countiesSheetSpec().then(openShare);
    } else if (shareOpen.dataset.shareOpen === "map" && regionsState) {
      track("regions_share_opened", { class: regionsState.clazz, team: route.teamName ?? regionsState.picked?.school ?? null, view: sheetView() });
      regionsSheetSpec().then(openShare);
    } else if (shareOpen.dataset.shareOpen === "region" && regionShare) {
      track("region_share_opened", { class: regionShare.clazz, region: regionShare.region });
      regionShareSpec().then(openShare);
    } else if (bracketData?.share) {
      track("bracket_share_opened", { class: bracketData.clazz });
      openShare(bracketShareSpec());
    }
    return;
  }
  const card = e.target.closest("[data-game-open]");
  if (card) {
    const game = bracketData?.games.find((g) => g.id === card.dataset.gameOpen);
    track("bracket_game_opened", { class: bracketData?.clazz, round: game?.round, game: card.dataset.gameOpen });
    openSheet(card.dataset.gameOpen);
    return;
  }
  const half = e.target.closest(".half-control [data-half]");
  if (half) {
    track("bracket_half_changed", { half: half.dataset.half });
    bracketUi.half = half.dataset.half;
    rerenderBracket();
    return;
  }
  const jump = e.target.closest("[data-round-jump]");
  if (jump && tree) {
    const smooth = !matchMedia("(prefers-reduced-motion: reduce)").matches;
    tree.strip.scrollTo({ left: Number(jump.dataset.roundJump) * tree.step, behavior: smooth ? "smooth" : "auto" });
  }
});

// ------------------------------------------------------------- regions
// A class's regions on a map (regions.js). Its data are files the share-assets step writes, not the
// API, and its season is a regions season: the regions of the season the site treats as current
// (backend/season.py; regions/index.json's default) unless the address names another.

let regionsDefault = null; // the current season's regions: the Regions page's season when none is named
let regionsState = null; // { clazz, season, option, payload, picked: school or null, map }

async function renderRegions(token) {
  document.body.classList.remove("is-wide");
  sheet?.close();
  showContext(null);
  app.setAttribute("aria-busy", "true");
  try {
    const index = await regionsFile("index.json");
    regionsDefault = index.default;
    // The header's search opens a team's standings: this season's teams, as on every other page.
    if (index.current_season) loadTeamSearch(index.current_season);
    if (route.view === "compare") {
      await renderCompare(token, index);
      return;
    }
    if (route.view === "timeline") {
      await renderTimeline(token, index);
      return;
    }
    const option = pickOption(index, route.season);
    const [base, payload, teams, follow] = await Promise.all([
      regionsFile("map.json"),
      regionsFile(`${option.season}.json`),
      teamsBySchool(option.season).catch(() => ({})), // helmets; the page draws without them
      followedTeam(index, route.team, option.season),
    ]);
    if (token !== renderToken) return;
    route.season = option.season === index.default ? null : option.season;
    // A followed team: the map is of its class this season (or, not in a region this season, the
    // page's class, saying so).
    const row = follow && rowAs(payload.schools, follow.name, follow.season, option.season);
    if (row) route.clazz = row.class;
    const mine = payload.schools.filter((s) => s.class === route.clazz);
    const picked = row ?? null;
    route.teamName = follow?.name ?? null;
    regionsState = { clazz: route.clazz, season: option.season, option, payload, picked, teamClasses: new Set(row ? [row.class] : []) };
    const seasons = index.options.length > 1
      ? boxSelect("regions-season", "Seasons", index.options.map((o) => ({ value: o.season, label: o.label })), option.season)
      : "";
    const finder = regionsFinder("Find a team on the map");
    app.innerHTML = regionsPage(route.clazz, base, payload, index.current_season, {
      controls: `<div class="regions-controls">${seasons}${finder}</div>`,
      share: shareButton("map"),
      teams,
      views: mapsViews("map", mapsViewHrefs()),
    });
    const findable = payload.schools.map((s) => ({ ...teams[s.school], ...s, class_: s.class }));
    teamCombobox(app.querySelector("[data-regions-find]"), () => findable, (team, input) => {
      input.value = "";
      track("team_search_used", { team: team.school, from: "regions" });
      findRegionsTeam(team.school);
    });
    regionsState.map = wireRegionsMap(app, base, payload, route.clazz, {
      picked: picked?.slug ?? (follow ? "-" : null),
      teams,
      elsewhere: () => notOnMapHtml(follow.name, null, option.label),
      onPick: (slug, via) => {
        const school = mine.find((s) => s.slug === slug) ?? null;
        regionsState.picked = school;
        regionsState.teamClasses = new Set(school ? [school.class] : []);
        route.teamName = school?.school ?? null;
        if (school) track("team_picked", { from: "regions", via, team: school.school });
        mapsAddress({ team: route.teamName });
        renderScrubber(route.clazz); // the class picker's links keep the team only for its class
      },
      onMove: (how) => track("regions_map_moved", { class: route.clazz, how }),
      // Full screen keeps the header and the picker's bar, the bar saying what's on screen, and stays
      // on when the class or season changes (mapsFullScreen); the header's search finds teams on the map.
      onFull: (on) => {
        if (on && !mapsFullScreen) mapsScrolledBeforeFull = scrubberBar?.classList.contains("is-scrolled") ?? false;
        mapsFullScreen = on ? "regions" : false;
        setScrolled(on || mapsScrolledBeforeFull);
        headerMapSearch(on ? { teams: () => findable, pick: (team) => findRegionsTeam(team.school) } : null);
      },
    });
    if (mapsFullScreen) regionsState.map?.full(true);
    renderScrubber(route.clazz);
    showContext(contextHtml(regionsTitle(route.clazz), { week: seasonsLabel(option.seasons) }, null, { bar: true }));
    history.replaceState(null, "", hrefWith({}));
  } catch {
    if (token !== renderToken) return;
    setNoindex(true);
    app.innerHTML = notice("The regions couldn’t load right now. Please try again in a moment.");
  } finally {
    if (token === renderToken) app.removeAttribute("aria-busy");
  }
  document.title = pageTitle(route.clazz, null, "regions");
}

/**
 * The Counties pages: /maps/counties, every county shaded by its MHSAA schools, to pick one; and
 * /maps/counties/{county}, its schools (each with its class and region) on the map and by class. One
 * season of regions at a time (?season=), as on the Regions pages; ?team= picks one of its schools.
 */
async function renderCounties(token) {
  document.body.classList.remove("is-wide");
  sheet?.close();
  showContext(null);
  app.setAttribute("aria-busy", "true");
  regionsState = null;
  route.countyName = null;
  try {
    const index = await regionsFile("index.json");
    regionsDefault = index.default;
    if (index.current_season) loadTeamSearch(index.current_season);
    const option = pickOption(index, route.season);
    const [base, payload, teams] = await Promise.all([
      regionsFile("map.json"),
      regionsFile(`${option.season}.json`),
      teamsBySchool(option.season).catch(() => ({})),
    ]);
    if (token !== renderToken) return;
    route.season = option.season === index.default ? null : option.season;
    const seasons = index.options.length > 1
      ? boxSelect("regions-season", "Seasons", index.options.map((o) => ({ value: o.season, label: o.label })), option.season)
      : "";
    const counties = [...base.counties].map((c) => c.name);
    const county = route.county ? counties.find((name) => countiesPath(name) === countiesPath(route.county)) ?? null : null;
    if (route.county && !county) {
      setNoindex(true);
      renderScrubber(null);
      app.innerHTML = notice("There’s no Mississippi county at this address. Pick one on the Counties map.");
      document.title = `Page not found — ${SITE}`;
      return;
    }
    route.countyName = county;
    const counts = countyCounts(base, payload);
    const findable = counties.map((name) => ({ school: countyTitle(name), county: name, count: counts[name] ?? 0 }));
    const finder = countyFinder();
    // A county in the results: its shape, shaded as on the map by its count of schools, as a team's helmet.
    const countySearch = {
      one: "county", many: "counties", meta: (item) => schoolsCount(item.count),
      mark: (item) => countyMark(base, item.county, { size: 24, shade: countShade(item.count) }),
    };
    const goTo = (name, via) => {
      track("county_opened", { county: name, via });
      navigate(hrefWith({ page: "counties", county: countiesPath(name).split("/").pop(), team: null }), { scroll: true });
    };
    const views = county ? mapsViews(route.view, mapsViewHrefs()) : "";
    if (county && route.view === "compare") {
      await renderCountyCompare(token, index, base, county, { finder, views });
      if (token !== renderToken) return; // another page since: it's on screen, not this one
    } else if (county && route.view === "timeline") {
      await renderCountyTimeline(token, index, base, county, { finder, views });
      if (token !== renderToken) return;
    } else if (!county) {
      app.innerHTML = countiesPage(base, payload, { controls: `<div class="regions-controls">${seasons}${finder}</div>`, share: shareButton("map") });
      wireCountiesMap(app, counts, goTo);
    } else {
      const has = payload.schools.some((r) => r.county === county);
      app.innerHTML = countyPage(county, base, payload, { controls: `<div class="regions-controls">${seasons}${finder}</div>`, teams, views, share: has ? shareButton("map") : "" });
      const layer = countyLayer(payload, county);
      const wanted = teamSlug(route.team, payload.schools);
      const picked = wanted ? layer.schools.find((s) => s.slug === wanted) ?? null : null;
      // A school elsewhere, in none of the county's regions: kept, and said where it is.
      const away = !picked && wanted ? payload.schools.find((s) => s.slug === wanted) ?? null : null;
      route.teamName = (picked ?? away)?.school ?? null;
      if (layer.schools.length) {
        const map = wireRegionsMap(app, base, payload, null, {
          layer,
          home: countyHome(base, county),
          href: countiesPath(county),
          picked: picked?.slug ?? (away ? "-" : null),
          // (A school elsewhere: where it is instead, with a link to its county.)
          elsewhere: () => (away ? `<p class="picked__facts"><strong>${esc(away.school)}</strong> isn’t in ${esc(countyTitle(county))}: `
            + (away.county ? `it’s in <a href="${esc(countiesPath(away.county))}">${esc(countyTitle(away.county))}</a>, ` : "it’s in ")
            + `${esc(regionPlace(away))}.</p>` : ""),
          teams,
          onPick: (slug, via) => {
            const school = layer.schools.find((s) => s.slug === slug) ?? null;
            route.teamName = school?.school ?? null;
            if (school) track("team_picked", { from: "county", via, team: school.school });
            mapsAddress({ team: route.teamName });
          },
          onMove: (how) => track("regions_map_moved", { class: null, how, view: "county" }),
          otherCounty: (name) => countyJumpHtml(base, name, county, counts[name] ?? 0),
          // Full screen hides the page's search, so the header's finds the counties instead.
          onFull: (on) => {
            if (on && !mapsFullScreen) mapsScrolledBeforeFull = scrubberBar?.classList.contains("is-scrolled") ?? false;
            mapsFullScreen = on ? "counties" : false;
            setScrolled(on || mapsScrolledBeforeFull);
            headerMapSearch(on ? { teams: () => findable, pick: (item) => goTo(item.county, "search"), words: "Go to a county", options: countySearch } : null);
          },
        });
        if (mapsFullScreen) map.full(true); // left on from the county before
      } else mapsFullScreen = false;
    }
    // Another county from this one's page: its link under the map (one tapped on the map), or a nearby
    // county's.
    if (county) {
      app.querySelector(".county-page")?.addEventListener("click", (e) => {
        const a = e.target.closest(".county-jump__open, .county-nearby a");
        if (!a || e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
        e.preventDefault();
        goTo(a.dataset.county, a.closest(".county-nearby") ? "nearby" : "map");
      });
    }
    teamCombobox(app.querySelector("[data-regions-find]"), () => findable, (item, input) => {
      input.value = "";
      goTo(item.county, "search");
    }, countySearch);
    if (token !== renderToken) return;
    renderScrubber(null);
    const when = route.view === "compare" && county ? countyCompareLine : route.view === "timeline" && county ? countyTimelineLine : seasonsLabel(option.seasons);
    showContext(contextHtml(county ? countyTitle(county) : "Counties", { week: when }, null, { bar: true }));
    history.replaceState(null, "", hrefWith({}));
  } catch {
    if (token !== renderToken) return;
    setNoindex(true);
    app.innerHTML = notice("The counties couldn’t load right now. Please try again in a moment.");
  } finally {
    if (token === renderToken) app.removeAttribute("aria-busy");
  }
  const named = route.countyName;
  document.title = named && route.view === "compare" ? `${viewTitle(countyTitle(named), "compare", countyCompareLine)} — ${SITE}`
    : named && route.view === "timeline" ? `${viewTitle(countyTitle(named), "timeline", countyTimelineWords)} — ${SITE}`
      : pageTitle(null, null, "counties");
}

// A county's Compare: the second map's season (?vs=, or by default compareDefault's), and
// what the bar says each view shows.
let countyCompareVs = null;
let countyCompareLine = "";
let countyTimelineLine = "";
let countyTimelineWords = ""; // the same seasons in the page's title: "2015 to 2028"

/**
 * A county's Compare: the county in two seasons side by side (the first: the page's season; the second:
 * ?vs=, by default compareDefault's: the next regions, or the regions before), and what changed. A school picked on either map, or in the list,
 * is shown on both (or where it was, when it isn't on one).
 */
async function renderCountyCompare(token, index, base, county, { finder, views }) {
  const first = pickOption(index, route.season);
  const before = compareDefault(index, first);
  const second = route.vs ? index.options.find((o) => o.seasons.includes(route.vs)) ?? before : before;
  const [pa, pb, ta, tb] = await Promise.all([
    regionsFile(`${first.season}.json`),
    regionsFile(`${second.season}.json`),
    teamsBySchool(first.season).catch(() => ({})),
    teamsBySchool(second.season).catch(() => ({})),
  ]);
  if (token !== renderToken) return;
  route.season = first.season === index.default ? null : first.season;
  route.vs = second === before ? null : second.season;
  countyCompareVs = second.season;
  const teams = { ...tb, ...ta };
  const sides = [{ key: "a", option: first, payload: pa }, { key: "b", option: second, payload: pb }];
  const [older, newer] = second.season < first.season ? [second, first] : [first, second];
  countyCompareLine = `${older.label} vs. ${newer.label}`;
  // Something to share: the county had a school on one of the maps (its images are drawn then).
  const shareable = sides.some((x) => x.payload.schools.some((r) => r.county === county));
  app.innerHTML = countyComparePage(county, base, sides[0], sides[1], index, {
    controls: `<div class="regions-controls">${finder}</div>`, teams, views, share: shareable ? shareButton("map") : "",
  });
  // A school by its name in a season: picked on each map it's on, where it is said on the other.
  const rowIn = (side, p) => namesIn(p.name, p.season, side.option.season)
    .map((n) => side.payload.schools.find((r) => r.school === n)).find(Boolean) ?? null;
  let picked = null;
  const pickBoth = (p, via) => {
    picked = p;
    for (const side of sides) {
      const row = p && rowIn(side, p);
      const onMap = row && side.layer?.schools.some((r) => r.slug === row.slug);
      side.map?.pick(onMap ? row.slug : p ? "-" : null, { reveal: false });
    }
    for (const a of app.querySelectorAll(".compare-changes [data-school]")) {
      const mine = p && namesIn(a.dataset.school, Number(a.dataset.season), p.season).includes(p.name);
      if (mine) a.setAttribute("aria-current", "true");
      else a.removeAttribute("aria-current");
    }
    route.teamName = p?.name ?? null;
    if (p && via) track("team_picked", { from: "county-compare", via, team: p.name });
    if (p && via) announce(whereOnMaps(p.name, sides.map((side) => [rowIn(side, p), side.option.label])));
    mapsAddress({ team: route.teamName });
  };
  for (const side of sides) {
    if (!side.payload.schools.some((r) => r.county === county)) continue;
    side.layer = countyLayer(side.payload, county);
    side.map = wireRegionsMap(app.querySelector(`[data-side="${side.key}"]`), base, side.payload, null, {
      layer: side.layer,
      home: countyHome(base, county),
      href: countiesPath(county),
      teams,
      elsewhere: () => notOnMapHtml(picked.name, rowIn(side, picked), side.option.label),
      onPick: (slug, via) => {
        const row = slug && side.layer.schools.find((r) => r.slug === slug);
        pickBoth(row ? { name: row.school, season: side.option.season } : null, via);
      },
      onMove: (how) => track("regions_map_moved", { class: null, how, view: "county-compare" }),
    });
  }
  app.querySelector(".compare-changes")?.addEventListener("click", (e) => {
    const a = e.target.closest("a[data-school]");
    if (!a || e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
    e.preventDefault();
    pickBoth({ name: a.dataset.school, season: Number(a.dataset.season) }, "changes");
    app.querySelector(".compare")?.scrollIntoView({ block: "nearest", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  });
  // ?team=: a school by its slug in either season.
  const wanted = teamSlug(route.team, ...sides.map((side) => side.payload.schools));
  for (const side of sides) {
    const row = wanted && side.payload.schools.find((r) => r.slug === wanted);
    if (row) {
      pickBoth({ name: row.school, season: side.option.season }, null);
      break;
    }
  }
}

/** A county's Timeline: its map every season, oldest first, and its schools season by season. */
async function renderCountyTimeline(token, index, base, county, { finder, views }) {
  const options = [...index.options].sort((a, b) => a.season - b.season);
  const [payloads, helmets] = await Promise.all([
    Promise.all(options.map((o) => regionsFile(`${o.season}.json`))),
    Promise.all(options.map((o) => teamsBySchool(o.season).catch(() => ({})))),
  ]);
  if (token !== renderToken) return;
  // (Every season is on the Timeline; the one in the address stays, for the Season view's link.)
  const teams = Object.assign({}, ...helmets); // the newest season's helmet wins
  // Seasons in a row whose schools, classes and regions in the county are the same are one map.
  const seasons = mergeSameSeasons(options.map((option, i) => ({ option, payload: payloads[i] })), (s) => countySeasonKey(s.payload, county));
  // Each season's map in its own looks (a school's mascot and colors then); merged seasons, the newest's.
  for (const x of seasons) x.teams = helmets[options.findIndex((o) => o.season === x.option.season)] ?? {};
  countyTimelineLine = timelineSpan(seasons);
  countyTimelineWords = spanWords(seasons);
  const has = seasons.some((x) => x.payload.schools.some((r) => r.county === county));
  app.innerHTML = countyTimelinePage(county, base, seasons, { controls: `<div class="regions-controls">${finder}${timelineSteps()}</div>`, views, teams, share: has ? shareButton("map") : "" });
  // A school picked on one map is picked on every map it's on (by its name that season), and the others
  // say where it was, as Compare's two maps do.
  const rowIn = (side, p) => namesIn(p.name, p.season, side.option.season)
    .map((n) => side.payload.schools.find((r) => r.school === n)).find(Boolean) ?? null;
  let picked = null;
  const pickAll = (p, via) => {
    picked = p;
    for (const side of seasons) {
      const row = p && rowIn(side, p);
      const onMap = row && side.layer?.schools.some((r) => r.slug === row.slug);
      side.map?.pick(onMap ? row.slug : p ? "-" : null, { reveal: false });
    }
    route.teamName = p?.name ?? null;
    if (p && via) track("team_picked", { from: "county-timeline", via, team: p.name });
    if (p && via) announce(whereOnMaps(p.name, seasons.map((side) => [rowIn(side, p), side.option.label])));
    mapsAddress({ team: route.teamName });
  };
  for (const [i, side] of seasons.entries()) {
    if (!side.payload.schools.some((r) => r.county === county)) continue;
    side.layer = countyLayer(side.payload, county);
    side.map = wireRegionsMap(app.querySelector(`.timeline__season[data-index="${i}"]`), base, side.payload, null, {
      layer: side.layer,
      home: countyHome(base, county),
      href: countiesPath(county),
      teams: side.teams ?? teams,
      elsewhere: () => notOnMapHtml(picked.name, rowIn(side, picked), side.option.label),
      onPick: (slug, via) => {
        const row = slug && side.layer.schools.find((r) => r.slug === slug);
        pickAll(row ? { name: row.school, season: side.option.season } : null, via);
      },
      onMove: (how) => track("regions_map_moved", { class: null, how, view: "county-timeline" }),
      swipe: true, // one finger moves the row of seasons
    });
  }
  // ?team=: a school by its slug in any season, the newest first.
  const wanted = teamSlug(route.team, ...seasons.map((side) => side.payload.schools));
  const found = wanted && [...seasons].reverse().map((side) => [side, side.payload.schools.find((r) => r.slug === wanted)]).find(([, r]) => r);
  if (found) pickAll({ name: found[1].school, season: found[0].option.season }, null);
  wireTimelineSteps(app);
}

/**
 * The Timeline's row of seasons: opened at the oldest, or, drawn again for another team or class, at
 * the season the row was showing (timelineAt); when they don't all fit, its Older and Newer buttons
 * step a season at a time (one at the end the row has reached is dimmed and does nothing).
 */
let timelineObserver = null;
let timelineAt = null; // the first season the row's first map in view covers
function wireTimelineSteps(root) {
  const row = root.querySelector(".timeline");
  const group = root.querySelector(".timeline-steps");
  if (!row) return;
  const cards = [...row.querySelectorAll(".timeline__season")];
  // The map covering that season: the last that starts at or before it (the first map, before them all).
  const at = timelineAt == null ? null : cards.filter((c) => Number(c.dataset.first) <= timelineAt).pop();
  row.scrollLeft = at ? at.offsetLeft - cards[0].offsetLeft : 0;
  row.addEventListener("scroll", () => {
    const shown = cards.find((c) => c.offsetLeft - cards[0].offsetLeft + c.offsetWidth / 2 > row.scrollLeft);
    if (shown) timelineAt = Number(shown.dataset.first);
  }, { passive: true });
  if (!group) return;
  const buttons = [...group.querySelectorAll("[data-step]")];
  const update = () => {
    group.hidden = row.scrollWidth - row.clientWidth <= 1;
    for (const b of buttons) {
      const end = Number(b.dataset.step) < 0 ? row.scrollLeft <= 1 : row.scrollLeft + row.clientWidth >= row.scrollWidth - 1;
      b.setAttribute("aria-disabled", String(end));
    }
  };
  group.addEventListener("click", (e) => {
    const b = e.target.closest("[data-step]");
    if (!b || b.getAttribute("aria-disabled") === "true") return;
    const season = row.querySelector(".timeline__season");
    const by = (season?.offsetWidth ?? row.clientWidth) + (parseFloat(getComputedStyle(row).columnGap) || 0);
    row.scrollBy({ left: Number(b.dataset.step) * by, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  });
  row.addEventListener("scroll", update, { passive: true });
  timelineObserver?.disconnect(); // the row before this one's
  timelineObserver = new ResizeObserver(update);
  timelineObserver.observe(row);
  update();
}

/**
 * A school picked on a page of several maps, in one sentence for the page's status line: where it is
 * on each (*sides*: [its row there or null, the map's seasons]).
 */
function whereOnMaps(name, sides) {
  return `${name}: ${sides.map(([row, label]) => (row ? `${regionPlace(row)} in ${label}` : `not in a region in ${label}`)).join("; ")}.`;
}
// A pick that draws the page again (a Timeline follow, a Compare pick in another class): said once it's drawn.
let pickAnnounce = false;

/**
 * The Counties pages' search box: the team search's field and list, for a county. Picking one opens
 * its page, from the statewide map or another county's, so it says "Go to" (docs/design/CONTROLS.md).
 */
function countyFinder() {
  return regionsFinder("Go to a county").replace('aria-label="Teams"', 'aria-label="Counties"');
}

/** The statewide map: a county's name and count on hover, and a click (or its list link) opens it. */
function wireCountiesMap(root, counts, goTo) {
  const frame = root.querySelector(".counties-map__frame");
  const hover = frame?.querySelector(".regions-map__hover");
  if (!frame) return;
  frame.addEventListener("pointermove", (e) => {
    const a = e.target.closest?.("[data-county]");
    if (!a || e.pointerType !== "mouse") {
      hover.hidden = true;
      return;
    }
    tip(a, e.clientX, e.clientY);
  });
  // A county's name and count by the pointer, or (focused) by the county's middle.
  const tip = (a, x, y) => {
    const name = a.dataset.county;
    hover.innerHTML = `<span class="map-tip"><strong class="map-tip__name">${esc(countyTitle(name))}</strong><span>${esc(schoolsCount(counts[name] ?? 0))}</span></span>`;
    hover.hidden = false;
    const box = frame.getBoundingClientRect();
    const spot = hoverSpot(x - box.left, y - box.top, 8, { w: hover.offsetWidth, h: hover.offsetHeight }, { w: box.width, h: box.height });
    hover.style.left = `${spot.left}px`;
    hover.style.top = `${spot.top}px`;
  };
  frame.addEventListener("focusin", (e) => {
    const a = e.target.closest?.("[data-county]");
    if (!a) return;
    const r = a.getBoundingClientRect();
    tip(a, r.left + r.width / 2, r.top + r.height / 2);
  });
  frame.addEventListener("focusout", () => { hover.hidden = true; });
  frame.addEventListener("pointerleave", () => { hover.hidden = true; });
  // The county pointed at or focused, outlined on top of its neighbors.
  const ring = frame.querySelector(".county-pick__ring");
  const outline = (a) => ring?.setAttribute("d", a?.querySelector("path")?.getAttribute("d") ?? "");
  frame.addEventListener("pointerover", (e) => outline(e.target.closest?.("[data-county]")));
  frame.addEventListener("pointerleave", () => outline(null));
  frame.addEventListener("focusin", (e) => outline(e.target.closest?.("[data-county]")));
  frame.addEventListener("focusout", () => outline(null));
  root.addEventListener("click", (e) => {
    const a = e.target.closest("a[data-county]");
    if (!a || e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
    e.preventDefault();
    goTo(a.dataset.county, a.closest("svg") ? "map" : "list");
  });
}

// Maps follow one team at a time (?team=), across their views and classes: each map shows the class
// the team was in that season. These are the Maps' state beyond the address.
let mapsFullScreen = false; // a Season map in full screen ("regions" or "counties"): kept as its class, county or season changes
let mapsScrolledBeforeFull = false;

/**
 * The team ?team= names (a slug, an old one included), as { name, season }: its name in the newest
 * season of regions that has it. Null for none, or a slug no season has.
 */
async function followedTeam(index, slug, prefer = null) {
  if (!slug) return null;
  // The season shown first, then the newest first.
  const options = [...index.options].sort((a, b) => (b.season === prefer) - (a.season === prefer));
  const payloads = await Promise.all(options.map((o) => regionsFile(`${o.season}.json`)));
  const wanted = teamSlug(slug, ...payloads.map((p) => p.schools));
  for (const [i, o] of options.entries()) {
    const row = payloads[i].schools.find((r) => r.slug === wanted);
    if (row) return { name: row.school, season: o.season };
  }
  return null;
}

/**
 * The school a ?team= slug means among *rowLists* (seasons' schools): itself, when a season has it
 * (Walnut in 2026), else, for a school since renamed or merged, the one it became (FORMER_SLUGS).
 */
function teamSlug(value, ...rowLists) {
  if (!value) return null;
  if (rowLists.some((rows) => rows.some((r) => r.slug === value))) return value;
  return FORMER_SLUGS[value] ? slugify(FORMER_SLUGS[value]) : value;
}

/** A school (*name*, as *season* knows it) as another season's row: under the name it had then, or, for
 * schools merged since, the first of those it was made from that's there. */
function rowAs(rows, name, season, other) {
  return namesIn(name, season, other).map((n) => rows.find((r) => r.school === n)).find(Boolean) ?? null;
}

/** The header's search box, here for the map (or maps): the same field, list and keys. */
function regionsFinder(placeholder) {
  return comboboxForm({ id: "regions-team", placeholder, attrs: " data-regions-find" });
}

/**
 * A Maps page's address after a change made in place (a team picked): written over the current one,
 * and the links that carry it (the views', the menu's) brought up to date.
 */
function mapsAddress(changes) {
  history.replaceState(null, "", hrefWith(changes));
  const hrefs = mapsViewHrefs();
  for (const a of app.querySelectorAll(".maps-views__item[data-view]")) a.setAttribute("href", hrefs[a.dataset.view]);
  syncNav();
}

/** Each view's address (Season, Compare, Timeline), keeping the class, the season and the picked team. */
function mapsViewHrefs() {
  return {
    map: hrefWith({ view: "map", vs: null, vsClass: null }),
    compare: hrefWith({ view: "compare" }),
    timeline: hrefWith({ view: "timeline", vs: null, vsClass: null }),
  };
}

/**
 * The Timeline view: a map for each season of regions, oldest first, all of the page's class; or,
 * following a team (?team=), each of the class it was in that season, zoomed to its region. Picking a
 * team on any map follows it (the page is drawn again: its maps' classes can change); an empty spot
 * stops following.
 */
async function renderTimeline(token, index) {
  const options = index.options;
  const [base, ...payloads] = await Promise.all([regionsFile("map.json"), ...options.map((o) => regionsFile(`${o.season}.json`))]);
  const helmets = await Promise.all(options.map((o) => teamsBySchool(o.season).catch(() => ({}))));
  if (token !== renderToken) return;
  const teams = Object.assign({}, ...[...helmets].reverse()); // the newest season's helmet wins
  // The team asked for (?team=, a slug): its name in the newest season that has it.
  const wanted = teamSlug(route.team, ...payloads.map((p) => p.schools));
  let follow = null;
  for (const [i, o] of options.entries()) { // index.options run newest first
    const row = wanted && payloads[i].schools.find((r) => r.slug === wanted);
    if (row) {
      follow = { name: row.school, season: o.season, slug: row.slug };
      break;
    }
  }
  const seasons = timelineSeasons(options, payloads, route.clazz, follow);
  // Each season's map and row in its own looks (a school's mascot and colors then); merged seasons, the newest's.
  for (const x of seasons) x.teams = helmets[options.findIndex((o) => o.season === x.option.season)] ?? {};
  // (Every season is on the Timeline; the one in the address stays, for the Season view's link.)
  route.teamName = follow?.name ?? null;
  const newest = seasons[seasons.length - 1];
  regionsState = {
    clazz: route.clazz, season: newest.option.season, option: newest.option, payload: newest.payload,
    picked: newest.row && newest.row.class === route.clazz ? newest.row : null,
    teamClasses: new Set(seasons.map((x) => x.row?.class).filter(Boolean)),
    timeline: { follow, span: timelineSpan(seasons) },
  };
  app.innerHTML = timelinePage(route.clazz, base, seasons, {
    controls: `<div class="regions-controls">${regionsFinder("Find a team on the maps")}${timelineSteps()}</div>`,
    share: shareButton("map"),
    views: mapsViews("timeline", mapsViewHrefs()),
    follow: follow?.name ?? null,
    teams,
  });
  const followTeam = (name, via) => {
    if (name && via) track("team_picked", { from: "timeline", via, team: name });
    pickAnnounce = Boolean(name && via); // said once the Timeline is drawn for it
    navigate(hrefWith({ team: name }), { replace: true, scroll: false });
  };
  for (const [i, side] of seasons.entries()) {
    const map = wireRegionsMap(app.querySelector(`.timeline__season[data-index="${i}"]`), base, side.payload, side.clazz, {
      teams: side.teams ?? teams,
      elsewhere: () => notOnMapHtml(follow.name, null, side.option.label),
      onPick: (slug, via) => {
        const row = slug && side.payload.schools.find((r) => r.slug === slug);
        if ((row?.school ?? null) !== (follow?.name ?? null)) followTeam(row?.school ?? null, via);
      },
      onMove: (how) => track("regions_map_moved", { class: side.clazz, how, view: "timeline" }),
      swipe: true, // one finger moves the row of seasons
      resetToPicked: Boolean(follow), // its reset button goes back to the team's region, not the state
    });
    // Each map shows the followed team where it was that season (or says it wasn't in a region).
    if (follow) map?.pick(side.row ? side.row.slug : "-", { reveal: false });
  }
  const findable = [];
  const names = new Set();
  for (const [i, o] of options.entries()) {
    for (const r of payloads[i].schools) {
      if (names.has(r.school)) continue;
      names.add(r.school);
      findable.push({ ...teams[r.school], ...r, class_: r.class, season: o.season });
    }
  }
  teamCombobox(app.querySelector("[data-regions-find]"), () => findable, (team, input) => {
    input.value = "";
    track("team_search_used", { team: team.school, from: "timeline" });
    followTeam(team.school, "search");
  });
  wireTimelineSteps(app); // more seasons than fit: the row opens at the oldest, or the season it showed
  if (pickAnnounce && follow) announce(whereOnMaps(follow.name, seasons.map((s) => [s.rows?.[0] ?? null, s.option.label])));
  pickAnnounce = false;
  renderScrubber(route.clazz);
  const title = follow ? teamRegionsTitle(follow.name) : regionsTitle(route.clazz);
  showContext(contextHtml(title, { week: timelineSpan(seasons) }, null, { bar: true }));
  history.replaceState(null, "", hrefWith({}));
  // Its seasons: every one, or a followed team's from its first to its last (those it has a row in).
  const words = spanWords(follow ? seasons.filter((x) => x.row) : seasons);
  document.title = `${viewTitle(title, "timeline", words)} — ${SITE}`;
}

/**
 * The Compare view: two maps side by side, each with its own season and class (the first: the page's
 * class and season; the second: ?vs= and ?vsclass=, by default the same class in compareDefault's regions),
 * a team picked on either shown on both, and what changed between them under them.
 */
async function renderCompare(token, index) {
  const first = pickOption(index, route.season);
  const before = compareDefault(index, first); // the next regions, or those before
  const second = route.vs ? index.options.find((o) => o.seasons.includes(route.vs)) ?? before : before;
  const [base, pa, pb, ta, tb, follow] = await Promise.all([
    regionsFile("map.json"),
    regionsFile(`${first.season}.json`),
    regionsFile(`${second.season}.json`),
    teamsBySchool(first.season).catch(() => ({})),
    teamsBySchool(second.season).catch(() => ({})),
    followedTeam(index, route.team, first.season),
  ]);
  if (token !== renderToken) return;
  // A followed team: each map is of its class that season (a map of a season it wasn't in a region
  // keeps its own class, saying so).
  const followRow = (option, payload) => follow && rowAs(payload.schools, follow.name, follow.season, option.season);
  const rowA = followRow(first, pa);
  const rowB = followRow(second, pb);
  const askedSecond = route.vsClass ?? route.clazz;
  if (rowA) route.clazz = rowA.class;
  const secondClass = rowB ? rowB.class : askedSecond;
  route.season = first.season === index.default ? null : first.season;
  route.vs = second === before ? null : second.season;
  route.vsClass = secondClass === route.clazz ? null : secondClass;
  const teams = { ...tb, ...ta };
  const sides = [
    { key: "a", option: first, payload: pa, clazz: route.clazz },
    { key: "b", option: second, payload: pb, clazz: secondClass },
  ];
  regionsState = {
    clazz: route.clazz, season: first.season, option: first, payload: pa, picked: rowA ?? null,
    teamClasses: new Set([rowA, rowB].filter(Boolean).map((r) => r.class)),
  };
  app.innerHTML = comparePage(route.clazz, base, sides[0], sides[1], index, {
    controls: `<div class="regions-controls">${regionsFinder("Find a team on the maps")}</div>`,
    share: shareButton("map"),
    teams,
    views: mapsViews("compare", mapsViewHrefs()),
  });

  // The followed team, by its name in a season: shown on each map it's on, and where it is on the other.
  // Following one whose class differs from a map's draws the page again, each map in its class.
  let picked = null; // { name, season }
  const rowIn = (side, p) => rowAs(side.payload.schools, p.name, p.season, side.option.season);
  const pickBoth = (p, via) => {
    if (p && sides.some((side) => {
      const row = rowIn(side, p);
      return row && row.class !== side.clazz;
    })) {
      if (via) track("team_picked", { from: "compare", via, team: p.name });
      pickAnnounce = Boolean(via); // said once the page is drawn for it
      navigate(hrefWith({ team: p.name, vs: second.season }), { replace: true });
      return;
    }
    picked = p;
    for (const side of sides) {
      const row = p && rowIn(side, p);
      side.map?.pick(row && row.class === side.clazz ? row.slug : p ? "-" : null, { reveal: false });
    }
    for (const a of app.querySelectorAll(".compare-changes [data-school]")) {
      if (p && namesIn(a.dataset.school, Number(a.dataset.season), p.season).includes(p.name)) a.setAttribute("aria-current", "true");
      else a.removeAttribute("aria-current");
    }
    route.teamName = p?.name ?? null;
    if (p && via) track("team_picked", { from: "compare", via, team: p.name });
    if (p && via) announce(whereOnMaps(p.name, sides.map((side) => [rowIn(side, p), side.option.label])));
    regionsState.teamClasses = new Set(p ? sides.map((side) => rowIn(side, p)?.class).filter(Boolean) : []);
    regionsState.compare.rows = sides.map((side) => (p ? rowIn(side, p) : null));
    // Unfollowed, each map keeps the class it shows (written out, so it doesn't follow the other's).
    mapsAddress({ team: route.teamName, vsClass: sides[1].clazz });
    renderScrubber(route.clazz);
  };
  for (const side of sides) {
    side.map = wireRegionsMap(app.querySelector(`[data-side="${side.key}"]`), base, side.payload, side.clazz, {
      teams,
      elsewhere: () => notOnMapHtml(picked.name, rowIn(side, picked), side.option.label),
      onPick: (slug, via) => {
        const row = slug && side.payload.schools.find((r) => r.slug === slug);
        pickBoth(row ? { name: row.school, season: side.option.season } : null, via);
      },
      onMove: (how) => track("regions_map_moved", { class: side.clazz, how, view: "compare" }),
    });
  }
  app.querySelector(".compare-changes")?.addEventListener("click", (e) => {
    const a = e.target.closest("a[data-school]");
    if (!a || e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
    e.preventDefault();
    pickBoth({ name: a.dataset.school, season: Number(a.dataset.season) }, "changes");
    app.querySelector(".compare")?.scrollIntoView({ block: "nearest", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  });
  const findable = [];
  const names = new Set();
  for (const side of sides) {
    for (const r of side.payload.schools) {
      if (names.has(r.school)) continue;
      names.add(r.school);
      findable.push({ ...teams[r.school], ...r, class_: r.class, season: side.option.season });
    }
  }
  teamCombobox(app.querySelector("[data-regions-find]"), () => findable, (team, input) => {
    input.value = "";
    track("team_search_used", { team: team.school, from: "compare" });
    const row = findable.find((r) => r.school === team.school);
    if (row) pickBoth({ name: row.school, season: row.season }, "search");
  });
  regionsState.compare = { vs: second.season, vsClass: secondClass, sides: sides.map((x) => ({ season: x.option.season, option: x.option, clazz: x.clazz })), rows: [rowA ?? null, rowB ?? null] };
  if (follow) pickBoth(follow, null);
  if (pickAnnounce && follow) announce(whereOnMaps(follow.name, sides.map((side) => [rowIn(side, follow), side.option.label])));
  pickAnnounce = false;
  renderScrubber(route.clazz);
  const [older, newer] = second.season < first.season ? [sides[1], sides[0]] : sides;
  showContext(contextHtml(regionsTitle(route.clazz), { week: `${older.option.label} ${older.clazz}A vs. ${newer.option.label} ${newer.clazz}A` }, null, { bar: true }));
  history.replaceState(null, "", hrefWith({ vs: second.season === before.season ? null : second.season }));
  const pair = older.clazz === newer.clazz ? `${older.option.label} vs. ${newer.option.label}`
    : `${older.option.label} ${older.clazz}A vs. ${newer.option.label} ${newer.clazz}A`;
  document.title = `${viewTitle(regionsTitle(route.clazz), "compare", pair)} — ${SITE}`;
}

/** The team typed into the map's search: picked here, or its class's map opened with it picked. */
function findRegionsTeam(name) {
  const school = regionsState?.payload.schools.find((s) => s.school.toLowerCase() === name.trim().toLowerCase());
  if (!school) return;
  if (school.class === regionsState.clazz) {
    regionsState.map?.pick(school.slug);
    route.teamName = school.school;
    regionsState.picked = school;
    regionsState.teamClasses = new Set([school.class]);
    mapsAddress({ team: school.school });
    renderScrubber(route.clazz);
  } else {
    navigate(hrefWith({ clazz: school.class, team: school.school }), { scroll: false });
  }
}

/**
 * A Maps or Counties page's share sheet, from its model (mapshare.js): the same rows on every view.
 * Share (a dropdown: the class or a team; every county or one), Show (One season | Compare | Timeline),
 * the season (or the two, or every season), and the theme. *initial* is what the page shows: { subject,
 * view, season }. Every option names an image that's drawn; one that isn't is greyed out, with a note.
 */
function mapsSheetSpec(model, initial, event) {
  return {
    title: (c) => model.title(c),
    when: (c) => model.when(c),
    groups: (c) => [
      { label: "Share", key: "subject", options: model.subjects, select: true },
      { label: "Show", key: "view", options: model.viewOptions(c) },
      { label: c.view === "season" ? "Season" : "Seasons", key: c.view === "timeline" ? "span" : "season", options: model.seasons(c) },
      { label: "Theme", key: "theme", options: SHARE_THEMES },
    ],
    defaults: { ...initial, span: "all", theme: document.documentElement.classList.contains("dark") ? "dark" : "light" },
    fix: (c) => model.fix(c),
    pages: () => 1,
    path: (c) => `/static/regions/${model.file(c)}-${c.theme}.png`,
    version: null,
    name: (c) => `${model.name(c)}.png`,
    label: (c) => model.label(c),
    page: (c) => `${location.origin}${model.page(c)}`,
    latest: true,
    track: (c, method) => track("regions_image_shared", {
      ...event, ...model.track(c), season: c.view === "timeline" ? null : Number(c.season), view: c.view, theme: c.theme, method,
    }),
  };
}

/** Every season's regions file, by season. */
async function regionsPayloads(index) {
  const all = await Promise.all(index.options.map((o) => regionsFile(`${o.season}.json`)));
  return Object.fromEntries(index.options.map((o, i) => [o.season, all[i]]));
}

/** The view a Maps address shows, as the share sheet names it. */
const sheetView = () => (route.view === "compare" ? "compare" : route.view === "timeline" ? "timeline" : "season");

/**
 * The Maps page's share sheet: the page's class (Compare's two), any of their teams, opened on what
 * the page shows (its view, its season or the newer of the two, the team it follows).
 */
async function regionsSheetSpec() {
  const index = await regionsFile("index.json");
  const payloads = await regionsPayloads(index);
  const view = sheetView();
  const compare = view === "compare" ? regionsState.compare : null;
  const newer = compare ? [...compare.sides].sort((a, b) => b.season - a.season)[0] : null;
  const classes = compare ? [...new Set([newer.clazz, ...compare.sides.map((x) => x.clazz)])] : [regionsState.clazz];
  const model = regionsShareModel(index, payloads, classes);
  // The team the page follows, under its newest name, if it's one the sheet offers.
  const name = view === "timeline" ? regionsState.timeline?.follow?.name : route.teamName ?? regionsState.picked?.school;
  const newest = Math.max(...index.options.map((o) => o.season));
  const team = name ? index.options.map((o) => `team:${nameIn(name, o.season, newest)}`).find((k) => model.subjects.some((x) => x.key === k)) : null;
  const season = String(newer?.season ?? (view === "timeline" ? route.season ?? index.default : regionsState.season));
  return mapsSheetSpec(model, { subject: team ?? `class:${newer?.clazz ?? regionsState.clazz}`, view, season: String(pickOption(index, Number(season)).season) }, {});
}

/** The Counties page's share sheet: every county's map, or any county's, opened on what the page shows. */
async function countiesSheetSpec() {
  const index = await regionsFile("index.json");
  const [payloads, base] = await Promise.all([regionsPayloads(index), regionsFile("map.json")]);
  const model = countiesShareModel(index, payloads, base.counties.map((c) => c.name));
  const view = route.countyName ? sheetView() : "season";
  const first = pickOption(index, route.season).season;
  const season = view === "compare" && countyCompareVs ? Math.max(first, countyCompareVs) : first;
  const subject = route.countyName && model.subjects.some((x) => x.key === `county:${route.countyName}`) ? `county:${route.countyName}` : "all";
  return mapsSheetSpec(model, { subject, view, season: String(pickOption(index, season).season) }, { class: null, team: null });
}

// ------------------------------------------------------------- feedback
// One form for every kind of report, in a sheet over the page it's about
// (or on its own at /feedback). A score correction for a specific game goes
// to /submissions/scores with the corrected score; everything else to
// /submissions/feedback with a category and what it's about. Both land in
// the moderation queue. Flood guards: the API's per-visitor and daily
// limits, duplicate suppression and circuit breaker, nginx's request rate
// limit, a honeypot field people never see, and a minimum time to fill in.

let feedbackSheet = null;

/** "Region 6-3A · Raleigh": what a report from this page is about. */
function feedbackContext({ team = null, about = null } = {}) {
  const parts = [];
  if (route.page === "region") parts.push(`Region ${route.region}-${route.clazz}A`);
  else if (route.page === "class") parts.push(`Class ${route.clazz}A`);
  else if (route.page === "bracket") parts.push(`Class ${route.clazz}A Bracket`);
  else if (route.page === "regions") parts.push(regionsTitle(route.clazz));
  if (about) parts.push(about);
  if (team) parts.push(team);
  return parts.join(" · ") || null;
}

/**
 * The form. `game` (a region game) makes it a score report: a correction for
 * a finished game, or the final score for one with none yet. Otherwise it's
 * a general report starting on `category`, about `context`.
 */
function feedbackForm({ game = null, dateGame = null, locationGame = null, playoffGame = null, category = "other", context = null, page = "/" } = {}) {
  const honeypot = `<div class="fb-hp" aria-hidden="true"><label>Leave this empty<input type="text" name="website" tabindex="-1" autocomplete="off"></label></div>`;
  const opened = Date.now();
  // The fields a problem is about point at this line (sendFeedback), so it's read with them.
  const status = `<p class="fb-status" id="fb-status-${opened}" role="status" aria-live="polite"></p>`;
  if (playoffGame) {
    const g = playoffGame;
    const team = (k) => (k === "a" ? g.teamA : g.teamB);
    const scoreInput = (k) => `<label class="fb-score">
        <span class="fb-score__team">${esc(team(k))}</span>
        <input type="text" name="points_${k}" inputmode="numeric" pattern="[0-9]*" maxlength="3" autocomplete="off" required>
      </label>`;
    return `<form class="fb-form" novalidate data-fb-form data-mode="playoff" data-opened="${opened}" data-page="${esc(page)}" data-game="${esc(JSON.stringify(g))}">
      <p class="fb-about">${esc(team(g.order[0]))} ${esc(g.joiner)} ${esc(team(g.order[1]))} · ${esc(g.round)}</p>
      <label class="fb-field"><span>The date it was played</span>
        <input type="date" name="date" min="${esc(g.season)}-01-01" max="${esc(today())}"${g.scheduled ? ` value="${esc(g.scheduled)}"` : ""} required>
      </label>
      <fieldset class="fb-scores">
        <legend>The final score</legend>
        ${scoreInput(g.order[0])}
        ${scoreInput(g.order[1])}
      </fieldset>
      <label class="fb-field"><span>Where did you see it? <span class="muted">(optional)</span></span>
        <textarea name="note" rows="2" maxlength="${NOTE_MAX}" placeholder="A link to the box score, a school’s post, etc."></textarea>
      </label>
      ${honeypot}
      <div class="fb-turnstile"></div>
      ${status}
      <div class="fb-actions"><button type="submit" class="fb-submit">Send score</button></div>
      <p class="fb-fine muted">A moderator checks every score before it changes the bracket.</p>
    </form>`;
  }
  if (locationGame) {
    const g = locationGame;
    const choices = locationChoices(g).map((c) => `<label class="fb-cat"><input type="radio" name="where" value="${c.value}" required><span>${esc(c.label)}</span></label>`).join("");
    return `<form class="fb-form" novalidate data-fb-form data-mode="location" data-opened="${opened}" data-page="${esc(page)}" data-game="${esc(JSON.stringify(g))}"${context ? ` data-context="${esc(context)}"` : ""}>
      <p class="fb-about">${esc(g.away)} ${esc(g.joiner)} ${esc(g.home)} · ${esc(gameDate(g.date))}</p>
      <fieldset class="fb-cats"><legend>Where was it played?</legend>${choices}</fieldset>
      <label class="fb-field"><span>Anything else? <span class="muted">(optional)</span></span>
        <textarea name="note" rows="2" maxlength="${NOTE_MAX}" placeholder="The stadium’s name, a link to the schedule, etc."></textarea>
      </label>
      ${honeypot}
      <div class="fb-turnstile"></div>
      ${status}
      <div class="fb-actions"><button type="submit" class="fb-submit">Send correction</button></div>
      <p class="fb-fine muted">A moderator checks every correction before it changes the schedule.</p>
    </form>`;
  }
  if (dateGame) {
    const g = dateGame;
    return `<form class="fb-form" novalidate data-fb-form data-mode="date" data-opened="${opened}" data-page="${esc(page)}" data-game="${esc(JSON.stringify(g))}">
      <p class="fb-about">${esc(g.away)} ${esc(g.joiner)} ${esc(g.home)} · shown on ${esc(gameDate(g.date))}</p>
      <label class="fb-field"><span>The right date</span>
        <input type="date" name="new_date" value="${esc(g.date)}" min="${esc(g.date.slice(0, 4))}-01-01" max="${esc(g.date.slice(0, 4))}-12-31" required>
      </label>
      <label class="fb-field"><span>Where did you see it? <span class="muted">(optional)</span></span>
        <textarea name="note" rows="2" maxlength="${NOTE_MAX}" placeholder="A link to the school’s schedule, a post, etc."></textarea>
      </label>
      ${honeypot}
      <div class="fb-turnstile"></div>
      ${status}
      <div class="fb-actions"><button type="submit" class="fb-submit">Send correction</button></div>
      <p class="fb-fine muted">A moderator checks every correction before it changes the schedule.</p>
    </form>`;
  }
  if (game) {
    const scoreInput = (name, team, value) => `<label class="fb-score">
        <span class="fb-score__team">${esc(team)}</span>
        <input type="text" name="${name}" inputmode="numeric" pattern="[0-9]*" maxlength="3" value="${esc(value)}" autocomplete="off" required>
      </label>`;
    const played = game.awayScore != null && game.homeScore != null;
    const about = played
      ? `${game.away} ${game.awayScore}, ${game.home} ${game.homeScore}`
      : `${game.away} ${game.joiner} ${game.home}`;
    return `<form class="fb-form" novalidate data-fb-form data-mode="score" data-opened="${opened}" data-page="${esc(page)}" data-game="${esc(JSON.stringify(game))}">
      <p class="fb-about">${esc(about)} · ${esc(gameDate(game.date))}</p>
      <fieldset class="fb-scores">
        <legend>${played ? "The correct final score" : "The final score"}</legend>
        ${scoreInput("away", game.away, game.awayScore)}
        ${scoreInput("home", game.home, game.homeScore)}
      </fieldset>
      <label class="fb-field"><span>Where did you see it? <span class="muted">(optional)</span></span>
        <textarea name="note" rows="2" maxlength="${NOTE_MAX}" placeholder="A link to the box score, a school’s post, etc."></textarea>
      </label>
      ${honeypot}
      <div class="fb-turnstile"></div>
      ${status}
      <div class="fb-actions"><button type="submit" class="fb-submit">${played ? "Send correction" : "Send score"}</button></div>
      <p class="fb-fine muted">A moderator checks every ${played ? "correction" : "score"} before it changes the standings.</p>
    </form>`;
  }
  const cats = CATEGORIES.map((c) => `<label class="fb-cat"><input type="radio" name="category" value="${c.value}"${c.value === category ? " checked" : ""}><span>${esc(c.label)}</span></label>`).join("");
  return `<form class="fb-form" novalidate data-fb-form data-mode="feedback" data-opened="${opened}" data-page="${esc(page)}"${context ? ` data-context="${esc(context)}"` : ""}>
    ${context ? `<p class="fb-about">About: ${esc(context)}</p>` : ""}
    <fieldset class="fb-cats"><legend>What’s it about?</legend>${cats}</fieldset>
    <label class="fb-field"><span>What’s wrong, or what would you like to tell us?</span>
      <textarea name="message" rows="5" maxlength="${MESSAGE_MAX}" required placeholder="${esc(MESSAGE_HINTS[category] ?? MESSAGE_HINTS.other)}"></textarea>
    </label>
    <label class="fb-field"><span>Email <span class="muted">(optional, only if you’d like a reply)</span></span>
      <input type="email" name="email" maxlength="254" autocomplete="email" inputmode="email">
    </label>
    ${honeypot}
    <div class="fb-turnstile"></div>
    ${status}
    <div class="fb-actions"><button type="submit" class="fb-submit">Send</button></div>
  </form>`;
}

function feedbackPage() {
  return `<div class="page">
    <header class="entry-head">
      <h1 class="title">Send feedback</h1>
      <p class="prose">Spotted a wrong score, see odds or a scenario that can’t be right, or have an idea? Let us know.
        To correct a region game’s score, date or location, open its region and select “Something wrong?” beside the game’s day. For any other game, choose “A score” below.</p>
    </header>
    <div class="fb-page">${feedbackForm({ page: "/feedback" })}</div>
  </div>`;
}

/** The feedback dialog, made once: the forms and a day's report list share it. */
function feedbackDialog() {
  if (sheet?.open) sheet.close(); // from the bracket's game sheet: one sheet at a time
  if (!feedbackSheet) {
    feedbackSheet = document.createElement("dialog");
    feedbackSheet.className = "game-sheet feedback-sheet";
    feedbackSheet.setAttribute("aria-labelledby", "feedback-title");
    document.body.append(feedbackSheet);
    feedbackSheet.addEventListener("click", (e) => {
      if (e.target === feedbackSheet || e.target.closest("[data-sheet-close]")) feedbackSheet.close();
    });
  }
  removeTurnstile(feedbackSheet.querySelector("[data-fb-form]"));
  return feedbackSheet;
}

/** A dated game day's report list: each game with what can be reported about it (reportButtons). */
function openDayReport(day, games) {
  const dialog = feedbackDialog();
  track("feedback_opened", { kind: "day" });
  const now = today();
  dialog.innerHTML = `<div class="game-sheet__head">
      <div>
        <p class="game-sheet__kicker">Feedback · ${esc(day)}</p>
        <h2 class="game-sheet__title" id="feedback-title" tabindex="-1" autofocus>Which game?</h2>
      </div>
      <button type="button" class="game-sheet__close" data-sheet-close>${CLOSE}<span class="visually-hidden">Close</span></button>
    </div>
    <div class="game-sheet__body"><ul class="day-report">${games.map((g) => `<li class="day-report__game">
      <span class="day-report__label">${esc(gameLabel(g))}</span>${reportButtons(g, now)}</li>`).join("")}</ul></div>`;
  if (!dialog.open) dialog.showModal();
}

function openFeedback({ game = null, dateGame = null, locationGame = null, playoffGame = null, category = "other", team = null, about = null } = {}) {
  feedbackDialog();
  // A location report goes to the feedback queue, so it carries the page's context (the region).
  const context = game || dateGame || playoffGame ? null : feedbackContext({ team, about });
  track("feedback_opened", { kind: game || playoffGame ? "score" : dateGame ? "date" : locationGame ? "location" : category });
  const page = location.pathname + location.search;
  feedbackSheet.innerHTML = `<div class="game-sheet__head">
      <div>
        <p class="game-sheet__kicker">Feedback</p>
        <h2 class="game-sheet__title" id="feedback-title" tabindex="-1" autofocus>${dateGame ? "Report the right date" : locationGame ? "Report the right location" : playoffGame ? "Report a final score" : !game ? "Send feedback" : game.awayScore == null ? "Report a final score" : "Report a wrong score"}</h2>
      </div>
      <button type="button" class="game-sheet__close" data-sheet-close>${CLOSE}<span class="visually-hidden">Close</span></button>
    </div>
    <div class="game-sheet__body">${feedbackForm({ game, dateGame, locationGame, playoffGame, category, context, page })}</div>`;
  if (!feedbackSheet.open) feedbackSheet.showModal(); // already open when picked from a day's list
  mountTurnstile(feedbackSheet.querySelector("[data-fb-form]"), API);
}

/** Check, send, and report back. Nothing is sent until the form is valid. */
async function sendFeedback(form) {
  const status = form.querySelector(".fb-status");
  const button = form.querySelector(".fb-submit");
  const data = new FormData(form);
  const page = form.dataset.page || "/";
  const website = String(data.get("website") || "");
  let path;
  let body;
  let problem;
  if (form.dataset.mode === "score") {
    const game = JSON.parse(form.dataset.game);
    const values = { awayScore: data.get("away"), homeScore: data.get("home"), note: String(data.get("note") || "") };
    problem = scoreProblem(game, values);
    body = scoreBody(game, { ...values, page, website });
    path = "/submissions/scores";
  } else if (form.dataset.mode === "playoff") {
    const game = JSON.parse(form.dataset.game);
    const values = {
      date: String(data.get("date") || ""), pointsA: data.get("points_a"), pointsB: data.get("points_b"),
      note: String(data.get("note") || ""), today: today(),
    };
    problem = playoffScoreProblem(game, values);
    body = playoffScoreBody(game, { ...values, page, website });
    path = "/submissions/playoff-scores";
  } else if (form.dataset.mode === "location") {
    const game = JSON.parse(form.dataset.game);
    const values = { where: String(data.get("where") || ""), note: String(data.get("note") || "") };
    problem = locationProblem(game, values);
    body = locationBody(game, { ...values, context: form.dataset.context || null, page, website });
    path = "/submissions/feedback";
  } else if (form.dataset.mode === "date") {
    const game = JSON.parse(form.dataset.game);
    const values = { newDate: data.get("new_date"), note: String(data.get("note") || "") };
    problem = dateProblem(game, values);
    body = dateBody(game, { ...values, page, website });
    path = "/submissions/dates";
  } else {
    const values = {
      category: String(data.get("category") || "other"),
      context: form.dataset.context || null,
      message: String(data.get("message") || ""),
      email: String(data.get("email") || ""),
    };
    problem = feedbackProblem(values);
    body = feedbackBody({ ...values, page, website });
    path = "/submissions/feedback";
  }
  status.classList.toggle("is-error", Boolean(problem));
  status.textContent = problem ?? "";
  markProblem(form, problem ? problemFields(form, data) : [], status.id);
  if (problem) return;
  const label = button.textContent;
  button.disabled = true;
  button.textContent = "Sending…";
  // Sent within moments of opening the form: wait out the rest of the minimum, then send.
  // A quick real correction still goes through; the honeypot, Turnstile and the API's limits
  // handle scripts.
  const wait = MIN_FILL_MS - (Date.now() - Number(form.dataset.opened));
  if (wait > 0) await new Promise((resolve) => { setTimeout(resolve, wait); });
  const check = await turnstileToken(form);
  if (check.problem) {
    status.classList.add("is-error");
    status.textContent = check.problem;
    button.disabled = false;
    button.textContent = label;
    return;
  }
  if (check.token) body.turnstile_token = check.token;
  try {
    const res = await fetch(API + path, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify(body),
    });
    if (res.ok) {
      feedbackSent(form);
      return;
    }
    const detail = (await res.json().catch(() => null))?.detail;
    status.classList.add("is-error");
    status.textContent = submissionError(res.status, detail);
  } catch {
    status.classList.add("is-error");
    status.textContent = submissionError(0);
  }
  resetTurnstile(form); // the token was used up
  button.disabled = false;
  button.textContent = label;
}

/**
 * The fields a form problem is about: both scores for a score correction
 * (they're checked as a pair); else the message, or the email when the
 * message is fine.
 */
function problemFields(form, data) {
  if (form.dataset.mode === "score") return [form.elements.away, form.elements.home];
  if (form.dataset.mode === "date") return [form.elements.new_date];
  if (form.dataset.mode === "location") return [form.querySelector("[name=where]")];
  if (form.dataset.mode === "playoff") {
    const dateOk = /^\d{4}-\d{2}-\d{2}$/.test(String(data.get("date") || ""));
    return dateOk ? [form.elements.points_a, form.elements.points_b] : [form.elements.date];
  }
  const messageOk = !feedbackProblem({ message: String(data.get("message") || ""), email: "" });
  return [messageOk ? form.elements.email : form.elements.message];
}

/** Mark `fields` invalid, tie them to the problem's sentence, and put the cursor in the first. */
function markProblem(form, fields, statusId) {
  for (const el of form.querySelectorAll("[aria-invalid]")) {
    el.removeAttribute("aria-invalid");
    el.removeAttribute("aria-describedby");
  }
  for (const el of fields) {
    el.setAttribute("aria-invalid", "true");
    el.setAttribute("aria-describedby", statusId);
  }
  fields[0]?.focus();
}

function feedbackSent(form) {
  const { mode } = form.dataset;
  track("feedback_sent", { kind: mode === "score" || mode === "playoff" ? "score" : mode === "date" ? "date" : mode === "location" ? "location" : "feedback" });
  const inSheet = Boolean(form.closest("dialog"));
  const done = document.createElement("div");
  done.className = "fb-sent";
  done.setAttribute("role", "status");
  done.innerHTML = `<p class="fb-sent__title">Thanks, we’ve got it.</p>
    <p class="muted">${{
    score: "A moderator will check the score. Once it’s approved, the standings and odds pick it up at the next update.",
    playoff: "A moderator will check the score. Once it’s approved, the bracket picks it up at the next update.",
    date: "A moderator will check the date. Once it’s approved, the game moves to it, and the standings and odds pick it up at the next update.",
    location: "A moderator will check where the game was played and correct it if it’s wrong.",
  }[mode] ?? "A moderator will read it. If you left an email, we may follow up."}</p>
    ${inSheet ? '<button type="button" class="fb-submit" data-sheet-close>Done</button>' : '<a href="/feedback" class="fb-again">Send something else</a>'}`;
  removeTurnstile(form);
  form.replaceWith(done);
  done.querySelector("button, a")?.focus({ preventScroll: true });
}

// The message's hint follows the category: a score report needs the game and the score.
const MESSAGE_HINTS = {
  score: "Which game, and what was the final score?",
  odds: "What looks wrong?",
  other: "The more specific, the faster we can fix it!",
};

document.addEventListener("change", (e) => {
  if (e.target.name !== "category" || !e.target.closest("[data-fb-form]")) return;
  const message = e.target.form.querySelector('textarea[name="message"]');
  if (message) message.placeholder = MESSAGE_HINTS[e.target.value] ?? MESSAGE_HINTS.other;
});

document.addEventListener("submit", (e) => {
  const form = e.target.closest("[data-fb-form]");
  if (!form) return;
  e.preventDefault();
  sendFeedback(form);
});

document.addEventListener("click", (e) => {
  const dayReport = e.target.closest("[data-day-report]");
  if (dayReport) {
    openDayReport(dayReport.dataset.day, JSON.parse(dayReport.dataset.games));
    return;
  }
  const dateReport = e.target.closest("[data-date-report]");
  if (dateReport) {
    const d = dateReport.dataset;
    openFeedback({ dateGame: { date: d.date, away: d.away, home: d.home, joiner: d.joiner } });
    return;
  }
  const locationReport = e.target.closest("[data-location-report]");
  if (locationReport) {
    const d = locationReport.dataset;
    openFeedback({ locationGame: { date: d.date, away: d.away, home: d.home, joiner: d.joiner } });
    return;
  }
  const report = e.target.closest("[data-score-report]");
  if (report) {
    const d = report.dataset;
    const score = (v) => (v == null ? null : Number(v)); // no score yet: reporting the final
    openFeedback({
      game: { date: d.date, away: d.away, home: d.home, joiner: d.joiner, awayScore: score(d.awayScore), homeScore: score(d.homeScore) },
    });
    return;
  }
  const trigger = e.target.closest("[data-feedback]");
  if (!trigger || e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
  e.preventDefault();
  openFeedback({ category: trigger.dataset.feedback, team: trigger.dataset.team || null, about: trigger.dataset.about || null });
});

// --------------------------------------------------------------- boot

// Following a link on the front page: where it goes, and which part of the page it was in
// (a section's heading id, or "classes" for the class buttons at the top).
app?.addEventListener("click", (e) => {
  const link = e.target.closest(".page.landing a[href]");
  if (!link || e.button !== 0) return;
  const to = new URL(link.href, location.href);
  if (to.origin !== location.origin) return;
  const section = link.closest(".landing-classes")
    ? "classes"
    : link.closest("section[aria-labelledby]")?.getAttribute("aria-labelledby").replace(/^landing-/, "") ?? null;
  track("home_link_clicked", { to: to.pathname, section }, { leaving: true });
});

// Opening a folded group of scenarios (a click on its heading; groups that start open don't count).
app?.addEventListener("click", (e) => {
  const summary = e.target.closest("details.scenario-group > summary");
  if (summary && !summary.parentElement.open) {
    track("scenarios_opened", { section: summary.querySelector("h2, h3")?.textContent.trim() ?? null });
  }
});

if (app) {
  // Back and Forward move between pages, so focus goes to the page's heading.
  window.addEventListener("popstate", async () => {
    const token = renderToken + 1;
    await render();
    if (token === renderToken) settleFocus(null);
  });
  startAnalytics(API);
  render();
}
