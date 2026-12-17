// /moderate: sign in with Auth0, then review the submission queue.
// The pieces that don't touch the page are in moderation.js and auth.js.

import { clientConfig } from "./config.js";
import { completeSignIn, forgetToken, logoutUrl, signIn, storedToken } from "./auth.js";
import { escapeHtml as esc } from "./format.js";
import { STATUSES, decisionRequest, flagsHtml, flagsSummary, itemHtml, typeFilters } from "./moderation.js";
import { schoolsTab } from "./moderate-schools.js";
import { gamesTab, overridesTab, venuesTab } from "./moderate-tabs.js";

const API = "/api/v1";
const PAGE_SIZE = 50;
const RETURN_KEY = "mshsf.mod.return"; // the filters to come back to after signing in
const TITLE = "Moderation — Mississippi High School Football";

const root = document.getElementById("mod");
const redirectUri = `${location.origin}/moderate`;
const store = (() => {
  try {
    return window.sessionStorage;
  } catch {
    const memory = new Map();
    return { getItem: (k) => memory.get(k) ?? null, setItem: (k, v) => memory.set(k, v), removeItem: (k) => memory.delete(k) };
  }
})();

const state = { cfg: null, token: null, status: "pending", type: "", items: [], counts: {}, more: false, flags: [] };

class SignedOut extends Error {}

// ------------------------------------------------------------ data

async function api(path, { method = "GET", body } = {}) {
  const headers = { Accept: "application/json", Authorization: `Bearer ${state.token}` };
  if (body) headers["Content-Type"] = "application/json";
  const res = await fetch(API + path, { method, headers, body: body ? JSON.stringify(body) : undefined });
  if (res.status === 401) {
    forgetToken(store);
    state.token = null;
    throw new SignedOut("Your sign-in has expired. Please sign in again.");
  }
  return res;
}

/** Upload *file* (multipart, as the images endpoints take it) to *path*. */
async function upload(path, file) {
  const body = new FormData();
  body.append("file", file);
  const res = await fetch(API + path, { method: "POST", headers: { Authorization: `Bearer ${state.token}` }, body });
  if (res.status === 401) {
    forgetToken(store);
    state.token = null;
    throw new SignedOut("Your sign-in has expired. Please sign in again.");
  }
  return res;
}

// ------------------------------------------------------------ tabs
// The queue, and the tabs that correct the data (moderate-schools.js, moderate-tabs.js). The address
// says which is open, and what it opened: ?tab=schools&school=Shaw, ?tab=games&school=Shaw&season=2025.

const TABS = ["queue", "schools", "games", "venues", "overrides"];
const started = new Set(["queue"]);

/** Keep *params* (the open tab and what it shows) in the address, the queue's filters with them. */
function address(tab, params = {}) {
  const q = new URLSearchParams(location.search);
  for (const k of ["tab", "school", "season"]) q.delete(k);
  if (tab !== "queue") q.set("tab", tab);
  for (const [k, v] of Object.entries(params)) if (v != null) q.set(k, v);
  history.replaceState(null, "", `/moderate${q.size ? `?${q}` : ""}`);
}

function showTab(tab, { push = true } = {}) {
  if (!TABS.includes(tab)) tab = "queue";
  for (const a of root.querySelectorAll("[data-tab-link]")) {
    if (a.dataset.tabLink === tab) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  for (const t of TABS) root.querySelector(`[data-tab=${t}]`).hidden = t !== tab;
  if (push) address(tab);
  if (started.has(tab)) return;
  started.add(tab);
  const box = root.querySelector(`[data-tab=${tab}]`);
  const q = new URLSearchParams(location.search);
  if (tab === "schools") {
    schoolsTab(box, { api, upload, start: q.get("school"), onSchool: (school) => address("schools", { school }) });
  } else if (tab === "games") {
    gamesTab(box, { api, start: { school: q.get("school"), season: q.get("season") }, onOpen: ({ school, season }) => address("games", { school, season }) });
  } else if (tab === "venues") {
    venuesTab(box, { api });
  } else if (tab === "overrides") {
    overridesTab(box, { api });
  }
}

function readFilters() {
  const q = new URLSearchParams(location.search);
  const status = q.get("status");
  state.status = STATUSES.some((s) => s.value === status) ? status : "pending";
  state.type = /^[a-z_]{1,40}$/.test(q.get("type") ?? "") ? q.get("type") : "";
}

function writeFilters() {
  const q = new URLSearchParams();
  if (state.status !== "pending") q.set("status", state.status);
  if (state.type) q.set("type", state.type);
  const query = q.toString();
  history.replaceState(null, "", `/moderate${query ? `?${query}` : ""}`);
}

// ------------------------------------------------------------ views

function message(title, text, actions = "") {
  root.innerHTML = `<section class="mod-message-card">
      <h2 class="sub-title">${esc(title)}</h2>
      ${text ? `<p class="prose muted">${esc(text)}</p>` : ""}
      ${actions}
    </section>`;
  root.querySelector("button")?.focus({ preventScroll: true });
}

function showSignedOut(note = "") {
  document.title = TITLE;
  message("Sign in to review submissions", note || "Moderators and owners only.",
    '<button type="button" class="fb-submit" data-signin>Sign in</button>');
}

const REFRESH_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 4v7h-7"/></svg>';

function chip(name, value, label, count, checked) {
  const badge = count ? ` <span class="mod-count">${count}<span class="visually-hidden"> pending</span></span>` : "";
  return `<label class="fb-cat"><input type="radio" name="${name}" value="${esc(value)}"${checked ? " checked" : ""}><span>${esc(label)}${badge}</span></label>`;
}

function shell() {
  const docs = state.cfg.api_docs_url
    ? `<a class="mod-button" href="${esc(state.cfg.api_docs_url)}" target="_blank" rel="noopener">API Docs</a>`
    : "";
  // The owner's links: the pipeline (Prefect) and, when this server sends visit counts, its PostHog
  // dashboards (web analytics, and the "Site activity" one of feature use).
  const ownerLink = (url, label) => (url
    ? `<a class="mod-button" href="${esc(url)}" target="_blank" rel="noopener" data-owner-only hidden>${label}</a>`
    : "");
  const analytics = ownerLink(state.cfg.posthog_dashboard_url, "Analytics")
    + ownerLink(state.cfg.posthog_activity_url, "Activity");
  root.innerHTML = `<div class="mod-account">
      <a class="mod-button" href="/prefect/" target="_blank" rel="noopener" data-prefect data-owner-only hidden>Prefect</a>
      ${analytics}
      ${docs}
      <button type="button" class="mod-button" data-signout>Sign out</button>
    </div>
    <nav class="half-control mod-tabs" aria-label="Moderation">
      <a class="half-control__item" href="/moderate" data-tab-link="queue" aria-current="page">Queue</a>
      <a class="half-control__item" href="/moderate?tab=schools" data-tab-link="schools">Schools</a>
      <a class="half-control__item" href="/moderate?tab=games" data-tab-link="games">Games</a>
      <a class="half-control__item" href="/moderate?tab=venues" data-tab-link="venues">Venues</a>
      <a class="half-control__item" href="/moderate?tab=overrides" data-tab-link="overrides">Overrides</a>
    </nav>
    <div data-tab="queue">
    <div data-flags-slot></div>
    <div class="mod-filters">
      <fieldset class="mod-filter">
        <legend>Status</legend>
        <div class="fb-cats" data-filter="status"></div>
      </fieldset>
      <button type="button" class="mod-refresh" data-refresh aria-label="Refresh the queue" title="Refresh">${REFRESH_ICON}</button>
      <fieldset class="mod-filter">
        <legend>Type</legend>
        <div class="fb-cats" data-filter="type"></div>
      </fieldset>
    </div>
    <div class="mod-list" aria-live="polite"></div>
    <div class="mod-more"></div>
    </div>
    <div data-tab="schools" class="ms" hidden></div>
    <div data-tab="games" class="ms" hidden></div>
    <div data-tab="venues" class="ms" hidden></div>
    <div data-tab="overrides" class="ms" hidden></div>`;
}

/** Redraw both chip rows (keeping focus on the chosen chip) and the tab title's count. */
function renderCounts() {
  const pending = Object.values(state.counts).reduce((a, b) => a + b, 0);
  const focused = document.activeElement?.name;
  const statusRow = root.querySelector('[data-filter="status"]');
  const typeRow = root.querySelector('[data-filter="type"]');
  if (statusRow) {
    statusRow.innerHTML = STATUSES.map((s) => chip("status", s.value, s.label, s.value === "pending" ? pending : 0, s.value === state.status)).join("");
  }
  if (typeRow) {
    // Counts are pending ones, so they only show while looking at pending.
    typeRow.innerHTML = typeFilters(state.counts, state.type)
      .map((t) => chip("type", t.value, t.label, state.status === "pending" ? t.count : 0, t.value === state.type))
      .join("");
  }
  if (focused === "status" || focused === "type") root.querySelector(`input[name="${focused}"]:checked`)?.focus();
  document.title = pending ? `(${pending}) ${TITLE}` : TITLE;
}

function renderList() {
  const list = root.querySelector(".mod-list");
  const now = Date.now();
  list.innerHTML = state.items.length
    ? state.items.map((item) => itemHtml(item, now)).join("")
    : `<p class="mod-empty muted">${state.status === "pending" ? "Nothing waiting. All caught up." : "Nothing here."}</p>`;
  root.querySelector(".mod-more").innerHTML = state.more
    ? '<button type="button" class="link-button" data-more>Load more</button>'
    : "";
}

// ------------------------------------------------------------ actions

async function load({ append = false } = {}) {
  const list = root.querySelector(".mod-list");
  const refresh = root.querySelector("[data-refresh]");
  list.setAttribute("aria-busy", "true");
  refresh?.classList.add("is-loading");
  const q = new URLSearchParams({
    status_filter: state.status,
    limit: String(PAGE_SIZE),
    offset: String(append ? state.items.length : 0),
  });
  if (state.type) q.set("type", state.type);
  try {
    const res = await api(`/moderation/queue?${q}`);
    if (res.status === 403) {
      message("This account isn’t a moderator", "Ask the site owner to give your account the moderator role, then sign in again.",
        '<button type="button" class="fb-submit" data-signout>Sign out</button>');
      return;
    }
    if (!res.ok) throw new Error(`The queue didn’t load (HTTP ${res.status}).`);
    const page = await res.json();
    state.items = append ? [...state.items, ...page.items] : page.items;
    state.counts = page.pending_counts;
    state.more = page.items.length === PAGE_SIZE;
    renderCounts();
    renderList();
  } catch (err) {
    if (err instanceof SignedOut) return showSignedOut(err.message);
    list.innerHTML = `<p class="fb-status is-error">${esc(err.message || "The queue didn’t load.")}</p>`;
  } finally {
    list.removeAttribute("aria-busy");
    refresh?.classList.remove("is-loading");
  }
}

/** The owner's feature flags: list them in their section (left empty if they don't load). */
async function loadFlags() {
  const res = await api("/feature-flags");
  if (!res.ok) return;
  state.flags = await res.json();
  const slot = root.querySelector("[data-flags-slot]");
  if (slot) slot.innerHTML = flagsHtml(state.flags);
}

/** Set a flag to the state its chips now show; on failure, put the chips back and say why. */
async function setFlag(input) {
  const box = input.closest("[data-flag]");
  const name = box.dataset.flag;
  const status = box.querySelector(".fb-status");
  const flag = state.flags.find((f) => f.name === name);
  const inputs = box.querySelectorAll("input");
  inputs.forEach((i) => (i.disabled = true));
  status.classList.remove("is-error");
  status.textContent = "Saving…";
  try {
    const res = await api(`/feature-flags/${encodeURIComponent(name)}`, { method: "PUT", body: { state: input.value } });
    if (!res.ok) {
      const detail = (await res.json().catch(() => null))?.detail;
      throw new Error(typeof detail === "string" && detail ? detail : `That didn’t save (HTTP ${res.status}).`);
    }
    Object.assign(flag, await res.json());
    status.textContent = "Saved. Pages show it the next time they load.";
  } catch (err) {
    if (err instanceof SignedOut) return showSignedOut(err.message);
    box.querySelector(`input[value="${flag.state}"]`).checked = true;
    status.classList.add("is-error");
    status.textContent = err.message || "That didn’t save.";
  } finally {
    inputs.forEach((i) => (i.disabled = false));
    const summary = root.querySelector("[data-flags-summary]");
    if (summary) summary.textContent = `· ${flagsSummary(state.flags)}`;
  }
}

async function decide(form, button) {
  const id = Number(form.dataset.decide);
  const status = form.querySelector(".fb-status");
  const buttons = form.querySelectorAll("button");
  const { decision, body, error } = decisionRequest(form, button);
  if (error) {
    status.classList.add("is-error");
    status.textContent = error;
    return;
  }
  buttons.forEach((b) => (b.disabled = true));
  status.classList.remove("is-error");
  status.textContent = decision === "approve" ? "Applying…" : "Saving…";
  try {
    const res = await api(`/moderation/submissions/${id}/${decision}`, { method: "POST", body });
    if (!res.ok) {
      const detail = (await res.json().catch(() => null))?.detail;
      // The API says what went wrong ("Submission 7 has already been approved", "Oxford already has
      // another game on 2026-10-10", the daily update running): show it as is.
      throw new Error(typeof detail === "string" && detail ? detail : `That didn’t work (HTTP ${res.status}).`);
    }
    const updated = await res.json();
    const index = state.items.findIndex((i) => i.id === id);
    const before = state.items[index];
    state.items[index] = { ...before, ...updated };
    if (before.status === "pending" && state.counts[before.type]) state.counts[before.type] -= 1;
    renderCounts();
    const card = document.getElementById(`submission-${id}`);
    card.outerHTML = itemHtml(state.items[index]);
    const next = document.getElementById(`submission-${id}`)?.nextElementSibling?.querySelector("textarea");
    (next ?? document.getElementById(`submission-${id}-title`))?.focus({ preventScroll: false });
  } catch (err) {
    if (err instanceof SignedOut) return showSignedOut(err.message);
    status.classList.add("is-error");
    status.textContent = err.message;
    buttons.forEach((b) => (b.disabled = false));
  }
}

function signOut() {
  forgetToken(store);
  fetch(`${API}/auth/session`, { method: "DELETE" }).catch(() => {});
  location.assign(logoutUrl(state.cfg, redirectUri));
}

root.addEventListener("click", (e) => {
  const tab = e.target.closest("[data-tab-link]");
  if (tab) {
    e.preventDefault();
    showTab(tab.dataset.tabLink);
    return;
  }
  if (e.target.closest("[data-signin]")) {
    store.setItem(RETURN_KEY, location.search);
    signIn(state.cfg, redirectUri, store);
  } else if (e.target.closest("[data-signout]")) signOut();
  else if (e.target.closest("[data-refresh]")) load();
  else if (e.target.closest("[data-more]")) load({ append: true });
});

root.addEventListener("change", (e) => {
  if (e.target.closest("[data-flag]")) {
    setFlag(e.target);
    return;
  }
  if (e.target.name === "status") state.status = e.target.value;
  else if (e.target.name === "type") state.type = e.target.value;
  else return;
  writeFilters();
  load();
});

root.addEventListener("submit", (e) => {
  const form = e.target.closest("[data-decide]");
  if (!form) return;
  e.preventDefault();
  decide(form, e.submitter?.value ?? "reject");
});

// ------------------------------------------------------------ boot

async function boot() {
  state.cfg = await clientConfig(API);
  if (!state.cfg.auth0_client_id || !state.cfg.auth0_domain || !state.cfg.auth0_audience) {
    message("Sign-in isn’t set up on this server", "Set AUTH0_SPA_CLIENT_ID for the API (see docs/operations/AUTH0_SETUP.md).");
    return;
  }
  const params = new URLSearchParams(location.search);
  if (params.has("code") || params.has("error")) {
    const back = store.getItem(RETURN_KEY) ?? "";
    store.removeItem(RETURN_KEY);
    try {
      await completeSignIn(state.cfg, redirectUri, location.href, store);
    } catch (err) {
      history.replaceState(null, "", `/moderate${back}`);
      showSignedOut(err.message);
      return;
    }
    history.replaceState(null, "", `/moderate${back}`);
  }
  readFilters();
  state.token = storedToken(store);
  if (!state.token) {
    showSignedOut();
    return;
  }
  shell();
  const tab = new URLSearchParams(location.search).get("tab");
  if (tab) showTab(tab, { push: false });
  await load();
  // Prefect is the owner's alone (the API refuses anyone else), so only the
  // owner sees its link (and the analytics dashboard's) and the feature flags,
  // and only the owner gets the first-party cookie that lets the link open
  // without a Bearer header (and lets the site's pages show flags on for "Only me").
  api("/users/me")
    .then((res) => (res.ok ? res.json() : null))
    .then((me) => {
      if (me?.role !== "owner") return;
      for (const link of root.querySelectorAll("[data-owner-only]")) link.removeAttribute("hidden");
      loadFlags().catch(() => {});
      return api("/auth/session", { method: "POST" });
    })
    .catch(() => {});
}

boot();
