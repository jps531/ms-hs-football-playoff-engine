// Reusable view components. Each returns an HTML string, so they render
// identically in the browser and under `node --test`.

import {
  escapeHtml as esc, formatPct, oddsBucket, initials, teamUiColors, teamRawColors, helmetDecal, marginText, isCertain, kickoffText,
} from "./format.js";
import { playoffStatus } from "./standings.js";

// ----------------------------------------------------------------- icons
// Icons appear only where they carry meaning (brief §2.1).

const ICONS = {
  check: '<svg viewBox="0 0 16 16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 8.5l3 3 6-7"/></svg>',
  cross: '<svg viewBox="0 0 16 16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M4.5 4.5l7 7M11.5 4.5l-7 7"/></svg>',
  bulb: '<svg class="outcome__explain-icon" viewBox="0 0 16 16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M6 11.5h4M6.5 14h3"/><path d="M6 11.5c0-1.6-2.5-2.8-2.5-5.5a4.5 4.5 0 0 1 9 0c0 2.7-2.5 3.9-2.5 5.5"/></svg>',
  coin: '<svg viewBox="0 0 16 16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6"><circle cx="8" cy="8" r="6"/><circle cx="8" cy="8" r="3.2"/></svg>',
  // Odds-mode glyphs: the mode is never told apart by color (brief §3.4).
  trend: '<svg class="mode__glyph" viewBox="0 0 16 16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12l4-4 3 3 5-6"/><path d="M10 5h4v4"/></svg>',
  dice: '<svg class="mode__glyph" viewBox="0 0 16 16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.5"><rect x="2.5" y="2.5" width="11" height="11" rx="2.5"/><circle cx="5.8" cy="5.8" r=".9" fill="currentColor" stroke="none"/><circle cx="10.2" cy="10.2" r=".9" fill="currentColor" stroke="none"/><circle cx="10.2" cy="5.8" r=".9" fill="currentColor" stroke="none"/><circle cx="5.8" cy="10.2" r=".9" fill="currentColor" stroke="none"/></svg>',
  chevron: '<svg class="row-toggle__chev" viewBox="0 0 16 16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 3.5l4.5 4.5L6 12.5"/></svg>',
};

// ------------------------------------------------------------- odds cell

/** Odds cell: ramp background, honest-rounded percentage. */
export function oddsCell(p) {
  return `<span class="odds odds--${oddsBucket(p)}">${esc(formatPct(p))}</span>`;
}

// ------------------------------------------------------- provenance line

export const ODDS_MODES = {
  projected: { label: "Projected odds", glyph: ICONS.trend },
  tossup: { label: "Toss-up odds", glyph: ICONS.dice },
};

/** The odds-mode segment: trend glyph for Projected, dice + italic for Toss-up. */
export function modeLabel(mode) {
  const m = ODDS_MODES[mode];
  return m ? `<span class="mode mode--${mode}">${m.glyph}${m.label}</span>` : "";
}

/**
 * The odds mode over a table's odds columns ("Projected odds"), so a table
 * cropped from the page still says which odds it shows. Screen readers get
 * the mode from the caption's own words.
 */
export function tableMode(mode) {
  return ODDS_MODES[mode] ? `<span class="table-mode" aria-hidden="true">${modeLabel(mode)}</span>` : "";
}

/**
 * What the reader is looking at. Each segment owns its leading separator so
 * an omitted segment never leaves an orphaned dot.
 *   { label: "Week 9", date: "2025-10-24" }  -> "Through Week 9 · Oct 24"
 *   { ..., mode: "projected" }               -> "... · Projected odds" (trend glyph)
 *   { live: true, label: "Week 9" }          -> "● LIVE · Week 9"
 */
export function provenance({ label, date, live = false, mode = null } = {}, formatDate = (d) => d) {
  const segments = [];
  if (live) {
    segments.push('<span class="provenance__live"><span class="provenance__pulse" aria-hidden="true"></span>LIVE</span>');
    if (label) segments.push(esc(label));
  } else if (label) {
    segments.push(`Through ${esc(label)}`);
    if (date) segments.push(esc(formatDate(date)));
  } else if (date) {
    segments.push(`Updated ${esc(formatDate(date))}`);
  }
  if (mode && ODDS_MODES[mode]) segments.push(modeLabel(mode));
  if (!segments.length) return "";
  const body = segments.map((s, i) => (i === 0 ? s : `<span aria-hidden="true"> · </span>${s}`)).join("");
  return `<p class="provenance">${body}</p>`;
}

// --------------------------------------------------------- status badge

/**
 * Every status that applies to a standings row, most important first: the
 * clinch (the specific seed when locked) or elimination, then a coin flip,
 * which can sit alongside a clinch. The coin flip shows only once region play
 * is complete: before that, possible coin-flip ties are everywhere and almost
 * always get settled on the field.
 *
 * Once a playoff team has played in the bracket (`clazz` given), its run
 * replaces the clinch: "Advanced to Semifinals" while it lasts, then how far it
 * got, in neutral grey ("Lost in First Round" to "Runner-Up"), or "State Champion".
 * A team out of the playoffs is "Eliminated" while its region is still playing,
 * and "Missed Playoffs" once region play is complete.
 */
export function teamStatuses(entry, { regionComplete = false, clazz = null } = {}) {
  if (!entry) return [];
  const statuses = [];
  const o = entry.odds ?? {};
  const seed = [1, 2, 3, 4].find((s) => isCertain(o[`p${s}`]));
  const run = clazz ? playoffStatus(entry, clazz) : null;
  if (run?.kind === "lost") statuses.push({ kind: "ended", label: RUN_ENDS[run.round] ?? run.label });
  else if (run?.kind === "champion") statuses.push({ kind: "champion", label: "State Champion" });
  else if (run) statuses.push({ kind: "clinched", label: run.label });
  else if (entry.eliminated) statuses.push({ kind: "eliminated", label: regionComplete ? "Missed Playoffs" : "Eliminated" });
  else if (seed) statuses.push({ kind: "clinched", label: `Clinched #${seed}` });
  else if (entry.clinched) statuses.push({ kind: "clinched", label: "Clinched" });
  if (regionComplete && entry.coin_flip_needed) statuses.push({ kind: "coinflip", label: "Coin flip" });
  return statuses;
}

// How far a playoff run got, by the round it ended in.
const RUN_ENDS = { Quarterfinals: "Quarterfinalist", Semifinals: "Semifinalist", "Championship Game": "Runner-Up" };

// A run that ended is a fact, not good or bad news: its neutral badge has no icon.
const BADGE_ICONS = { clinched: ICONS.check, champion: ICONS.check, eliminated: ICONS.cross, coinflip: ICONS.coin, ended: "" };

export function statusBadges(entry, options) {
  return teamStatuses(entry, options)
    .map((st) => `<span class="badge badge--${st.kind}">${BADGE_ICONS[st.kind]}${esc(st.label)}</span>`)
    .join("");
}

/** A small "i" button that opens an inline note (never hover-only). */
export function infoButton(controls, label) {
  return `<button type="button" class="info-button" aria-expanded="false" aria-controls="${esc(controls)}">`
    + '<svg viewBox="0 0 16 16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.5"><circle cx="8" cy="8" r="6.5"/><path d="M8 7.2v4" stroke-linecap="round"/><circle cx="8" cy="4.9" r=".9" fill="currentColor" stroke="none"/></svg>'
    + `<span class="visually-hidden">${esc(label)}</span></button>`;
}

// ---------------------------------------------------------- team identity

/** The default helmet's drawing: its shapes and letters, by id (the file's comment says which is which). */
const HELMET_DRAWING = "/static/helmet-default.svg";

/**
 * The default helmet, for a team whose own helmet hasn't been drawn: the
 * shell in its primary, a grey facemask, and an oval in its first secondary
 * with its initials (*name*'s), in colors that read on it (helmetDecal).
 * Decorative: always beside the team name. Team colors are artwork here, so
 * they're not clamped. *facing* "left" turns the helmet, not the letters.
 * static_pages.py's generic_helmet() writes the same, and marks.py's helmet()
 * draws it for the share images.
 */
export function genericHelmet({ shell, second }, name, size = 24, facing = "right") {
  const { oval, letters, ring } = helmetDecal(shell, second);
  const left = facing === "left";
  const part = (id, attrs = "") => `<use href="${HELMET_DRAWING}#${id}"${attrs}/>`;
  const marks = [...initials(name)].filter((c) => /[A-Z]/.test(c));
  const word = marks.length === 2 ? part(`${marks[0]}1`) + part(`${marks[1]}2`) : marks.map((c) => part(c)).join("");
  const decal = word && `<g transform="${left ? "translate(76 0) rotate(8 62 58)" : "rotate(-8 62 58)"}">`
    + (ring ? part("oval", ` stroke="${ring}" stroke-width="7" stroke-linejoin="round"`) : "")
    + `${part("oval", ` fill="${esc(oval)}"`)}<g fill="${esc(letters)}">${word}</g></g>`;
  return `<svg class="mark mark--generic" viewBox="-3 -2 206 174" width="${size}" height="${size}" aria-hidden="true">`
    + `<g${left ? ' transform="matrix(-1 0 0 1 200 0)"' : ""}>`
    + `<g stroke="#5C5C5C" stroke-width="2.6" stroke-linejoin="round">${part("shell")}${part("mask")}</g>`
    + `${part("shell", ` fill="${esc(shell)}"`)}${part("mask", ' fill="#8C8C8C"')}</g>${decal}</svg>`;
}

/**
 * The state championship trophy, after the MHSAA's own: a gold football on
 * end (laces at the top, a seam down the middle) on a gold cup, on a wooden
 * base with a black plaque: "STATE CHAMPIONS", or "3A STATE CHAMPIONS" with
 * *clazz*, for the sizes it can be read at. Its colors are the trophy's, the
 * same in both themes. Decorative: the words beside it say what it means.
 * *size* is its height in px. static_pages.py's TROPHY_SHAPES draws the same
 * shapes, and marks.py traces them for the share images.
 */
export function trophyIcon(size = 56, clazz = null) {
  const plaque = `<path d="${PLAQUE_STATE[clazz] ?? PLAQUE_STATE[""]}${PLAQUE_CHAMPIONS}" fill="#C9A33A"/>`;
  return `<svg class="trophy" viewBox="0 0 40 56" width="${Math.round(size * 4000 / 56) / 100}" height="${size}" aria-hidden="true">${TROPHY_SHAPES}${plaque}</svg>`;
}
export const TROPHY_SHAPES = '<rect x="5.5" y="50" width="29" height="4.5" rx="0.1" fill="#6B4426"/>'
  + '<rect x="8" y="40.5" width="24" height="10.5" rx="0.1" fill="#8A5A33"/>'
  + '<rect x="10.5" y="42.6" width="19" height="6.6" rx="0.06" fill="#1F1F1F"/>'
  + '<path d="M12.5 40.5C13.5 37.6 16.6 36.8 18.4 36.6H21.6C23.4 36.8 26.5 37.6 27.5 40.5Z" fill="#C8961C"/>'
  + '<rect x="18.3" y="31" width="3.4" height="6" fill="#C8961C"/>'
  + '<path d="M15 28H25L23 31.8H17Z" fill="#D9A520"/>'
  + '<ellipse cx="20" cy="28" rx="5" ry="1" fill="#A87A12"/>'
  + '<ellipse cx="20" cy="15" rx="11" ry="13.6" fill="#D9A520"/>'
  + '<path d="M12.6 8.8C11.5 11.8 11.3 16 12.3 19.8" stroke="#F3D27A" stroke-width="1" stroke-linecap="round" fill="none"/>'
  + '<path d="M20 1.475V28.53" stroke="#A87A12" stroke-width="0.15"/>'
  + '<path d="M20 3.622V19.229" stroke="#A87A12" stroke-width="0.9" stroke-linecap="square"/>'
  + '<path d="M18.2 3.7H21.8M18 5.9H22M18 8.1H22M18 10.3H22M18 12.51H22M18 14.71H22M18 16.91H22M18.2 19.11H21.8" stroke="#A87A12" stroke-width="1.2" stroke-linecap="round"/>';
// The plaque's lettering, set in Nippo and kept as shapes: the first line for each class ("" for none), then the second.
const PLAQUE_STATE = {
  "": "M17.46 45.43 17.72 45.17V44.66L17.46 44.4H16.89V44.13H17.24V44.29H17.7V44.01L17.44 43.75H16.69L16.43 44.01V44.52L16.69 44.78H17.26V45.05H16.89V44.89H16.42V45.17L16.68 45.43ZM17.89 44.18H18.3V45.43H18.78V44.18H19.19V43.75H17.89ZM19.76 45.43V45.16L19.78 45.1H20.3L20.31 45.16V45.43H20.79V45.1L20.37 43.75H19.7L19.28 45.1V45.43ZM20.04 44.13 20.21 44.71H19.86ZM20.89 44.18H21.3V45.43H21.78V44.18H22.19V43.75H20.89ZM23.6 45.43V45H22.91V44.77H23.41V44.41H22.91V44.18H23.59V43.75H22.43V45.43Z",
  1: "M15.76 45.43V45.02H15.52V43.75H15.18L14.78 44V44.23H15.06V45.02H14.79V45.43ZM16.35 45.43V45.16L16.36 45.1H16.89L16.9 45.16V45.43H17.38V45.1L16.96 43.75H16.29L15.87 45.1V45.43ZM16.63 44.13 16.8 44.71H16.45ZM19.07 45.43 19.33 45.17V44.66L19.07 44.4H18.5V44.13H18.84V44.29H19.31V44.01L19.05 43.75H18.29L18.03 44.01V44.52L18.29 44.78H18.86V45.05H18.5V44.89H18.03V45.17L18.29 45.43ZM19.5 44.18H19.9V45.43H20.38V44.18H20.79V43.75H19.5ZM21.37 45.43V45.16L21.38 45.1H21.91L21.92 45.16V45.43H22.4V45.1L21.98 43.75H21.31L20.89 45.1V45.43ZM21.64 44.13 21.82 44.71H21.47ZM22.5 44.18H22.9V45.43H23.38V44.18H23.79V43.75H22.5ZM25.21 45.43V45H24.51V44.77H25.02V44.41H24.51V44.18H25.19V43.75H24.03V45.43Z",
  2: "M15.89 45.43V45.03H15.09V44.86H15.62L15.88 44.59V44.01L15.62 43.75H14.9L14.63 44.01V44.33H15.1V44.15H15.42V44.47H14.89L14.63 44.73V45.43ZM16.55 45.43V45.16L16.57 45.1H17.09L17.1 45.16V45.43H17.58V45.1L17.16 43.75H16.49L16.07 45.1V45.43ZM16.83 44.13 17.01 44.71H16.65ZM19.27 45.43 19.53 45.17V44.66L19.27 44.4H18.7V44.13H19.05V44.29H19.51V44.01L19.25 43.75H18.5L18.23 44.01V44.52L18.5 44.78H19.07V45.05H18.7V44.89H18.23V45.17L18.49 45.43ZM19.7 44.18H20.11V45.43H20.59V44.18H20.99V43.75H19.7ZM21.57 45.43V45.16L21.59 45.1H22.11L22.12 45.16V45.43H22.6V45.1L22.18 43.75H21.51L21.09 45.1V45.43ZM21.85 44.13 22.02 44.71H21.67ZM22.7 44.18H23.11V45.43H23.59V44.18H23.99V43.75H22.7ZM25.41 45.43V45H24.71V44.77H25.22V44.41H24.71V44.18H25.4V43.75H24.23V45.43Z",
  3: "M15.87 44.01 15.61 43.75H14.86L14.6 44.01V44.27H15.06V44.13H15.41V44.36L15.35 44.41H15.01V44.75H15.37L15.42 44.8V45.05H15.06V44.91H14.6V45.17L14.86 45.43H15.62L15.89 45.17V44.76L15.7 44.58L15.87 44.41ZM16.55 45.43V45.16L16.56 45.1H17.08L17.1 45.16V45.43H17.58V45.1L17.15 43.75H16.49L16.07 45.1V45.43ZM16.82 44.13 17 44.71H16.64ZM19.26 45.43 19.52 45.17V44.66L19.26 44.4H18.69V44.13H19.04V44.29H19.5V44.01L19.24 43.75H18.49L18.23 44.01V44.52L18.49 44.78H19.06V45.05H18.69V44.89H18.23V45.17L18.49 45.43ZM19.69 44.18H20.1V45.43H20.58V44.18H20.99V43.75H19.69ZM21.56 45.43V45.16L21.58 45.1H22.1L22.12 45.16V45.43H22.6V45.1L22.17 43.75H21.51L21.08 45.1V45.43ZM21.84 44.13 22.02 44.71H21.66ZM22.69 44.18H23.1V45.43H23.58V44.18H23.99V43.75H22.69ZM25.4 45.43V45H24.71V44.77H25.21V44.41H24.71V44.18H25.39V43.75H24.23V45.43Z",
  4: "M15.29 45.14V45.43H15.76V45.14H15.98V44.78H15.76V44.46H15.3V44.78H15.04L15.47 44.04V43.75H14.99V43.99L14.54 44.78V45.14ZM16.55 45.43V45.16L16.57 45.1H17.09L17.11 45.16V45.43H17.59V45.1L17.16 43.75H16.5L16.07 45.1V45.43ZM16.83 44.13 17.01 44.71H16.65ZM19.27 45.43 19.53 45.17V44.66L19.27 44.4H18.7V44.13H19.05V44.29H19.51V44.01L19.25 43.75H18.5L18.24 44.01V44.52L18.5 44.78H19.07V45.05H18.7V44.89H18.23V45.17L18.5 45.43ZM19.7 44.18H20.11V45.43H20.59V44.18H21V43.75H19.7ZM21.57 45.43V45.16L21.59 45.1H22.11L22.13 45.16V45.43H22.61V45.1L22.18 43.75H21.52L21.09 45.1V45.43ZM21.85 44.13 22.03 44.71H21.67ZM22.7 44.18H23.11V45.43H23.59V44.18H24V43.75H22.7ZM25.41 45.43V45H24.72V44.77H25.22V44.41H24.72V44.18H25.4V43.75H24.24V45.43Z",
  5: "M14.63 44.45 14.9 44.71H15.42V45.03H15.1V44.85H14.63V45.17L14.9 45.43H15.62L15.88 45.17V44.59L15.62 44.32H15.1V44.15H15.86V43.75H14.63ZM16.54 45.43V45.16L16.56 45.1H17.08L17.09 45.16V45.43H17.57V45.1L17.15 43.75H16.49L16.06 45.1V45.43ZM16.82 44.13 17 44.71H16.64ZM19.26 45.43 19.52 45.17V44.66L19.26 44.4H18.69V44.13H19.04V44.29H19.5V44.01L19.24 43.75H18.49L18.23 44.01V44.52L18.49 44.78H19.06V45.05H18.69V44.89H18.22V45.17L18.48 45.43ZM19.69 44.18H20.1V45.43H20.58V44.18H20.99V43.75H19.69ZM21.56 45.43V45.16L21.58 45.1H22.1L22.11 45.16V45.43H22.59V45.1L22.17 43.75H21.5L21.08 45.1V45.43ZM21.84 44.13 22.01 44.71H21.66ZM22.69 44.18H23.1V45.43H23.58V44.18H23.99V43.75H22.69ZM25.4 45.43V45H24.71V44.77H25.21V44.41H24.71V44.18H25.39V43.75H24.23V45.43Z",
  6: "M15.63 45.43 15.89 45.17V44.66L15.63 44.4H15.09V44.13H15.4V44.26H15.87V44.01L15.61 43.75H14.89L14.63 44.01V45.17L14.89 45.43ZM15.09 44.76H15.43V45.05H15.09ZM16.55 45.43V45.16L16.57 45.1H17.09L17.1 45.16V45.43H17.58V45.1L17.16 43.75H16.49L16.07 45.1V45.43ZM16.83 44.13 17.01 44.71H16.65ZM19.27 45.43 19.53 45.17V44.66L19.27 44.4H18.7V44.13H19.05V44.29H19.51V44.01L19.25 43.75H18.5L18.23 44.01V44.52L18.5 44.78H19.07V45.05H18.7V44.89H18.23V45.17L18.49 45.43ZM19.7 44.18H20.11V45.43H20.59V44.18H20.99V43.75H19.7ZM21.57 45.43V45.16L21.59 45.1H22.11L22.12 45.16V45.43H22.6V45.1L22.18 43.75H21.51L21.09 45.1V45.43ZM21.85 44.13 22.02 44.71H21.67ZM22.7 44.18H23.11V45.43H23.59V44.18H23.99V43.75H22.7ZM25.41 45.43V45H24.71V44.77H25.22V44.41H24.71V44.18H25.4V43.75H24.23V45.43Z",
  7: "M15.46 45.43V45.08L15.9 44.29V43.75H14.88L14.62 44.01V44.34H15.09V44.16H15.43V44.21L14.98 45.02V45.43ZM16.5 45.43V45.16L16.51 45.1H17.03L17.05 45.16V45.43H17.53V45.1L17.11 43.75H16.44L16.02 45.1V45.43ZM16.77 44.13 16.95 44.71H16.59ZM19.21 45.43 19.47 45.17V44.66L19.21 44.4H18.64V44.13H18.99V44.29H19.46V44.01L19.19 43.75H18.44L18.18 44.01V44.52L18.44 44.78H19.01V45.05H18.64V44.89H18.18V45.17L18.44 45.43ZM19.64 44.18H20.05V45.43H20.53V44.18H20.94V43.75H19.64ZM21.51 45.43V45.16L21.53 45.1H22.05L22.07 45.16V45.43H22.55V45.1L22.12 43.75H21.46L21.03 45.1V45.43ZM21.79 44.13 21.97 44.71H21.61ZM22.64 44.18H23.05V45.43H23.53V44.18H23.94V43.75H22.64ZM25.35 45.43V45H24.66V44.77H25.16V44.41H24.66V44.18H25.34V43.75H24.18V45.43Z",
};
const PLAQUE_CHAMPIONS = "M13.72 48.05 13.98 47.79V47.39H13.5V47.62H13.1V46.8H13.5V47.03H13.98V46.63L13.72 46.37H12.88L12.62 46.63V47.79L12.88 48.05ZM14.28 48.05H14.76V47.41H15.26V48.05H15.74V46.37H15.26V47H14.76V46.37H14.28ZM16.46 48.05V47.78L16.48 47.72H17L17.02 47.78V48.05H17.5V47.72L17.07 46.37H16.41L15.98 47.72V48.05ZM16.74 46.75 16.92 47.33H16.56ZM18.21 48.05V47.5C18.21 47.4 18.2 47.25 18.18 47.13L18.5 47.45V47.76H18.95V47.45L19.27 47.13C19.26 47.25 19.25 47.4 19.25 47.5V48.05H19.72V46.37H19.25V46.55L18.73 47.07L18.21 46.55V46.37H17.74V48.05ZM20.58 48.05V47.57H21.13L21.45 47.25V46.63L21.19 46.37H20.1V48.05ZM20.58 47.16V46.8H20.97V47.11L20.92 47.16ZM21.74 48.05H22.22V46.37H21.74ZM23.7 48.05 23.96 47.79V46.63L23.7 46.37H22.8L22.54 46.63V47.79L22.8 48.05ZM23.02 46.8H23.48V47.62H23.02ZM24.75 48.05V47.55C24.75 47.45 24.74 47.29 24.73 47.18L25.31 47.84V48.05H25.78V46.37H25.31V46.87C25.31 46.97 25.32 47.13 25.34 47.24L24.75 46.58V46.37H24.28V48.05ZM27.13 48.05 27.39 47.79V47.28L27.13 47.02H26.56V46.75H26.91V46.91H27.37V46.63L27.11 46.37H26.36L26.09 46.63V47.14L26.36 47.4H26.93V47.67H26.56V47.51H26.09V47.79L26.35 48.05Z";

/**
 * Where a season's championship games are played, from the API's
 * /championships location: "Davis Wade Stadium • Starkville" (every venue is
 * in Mississippi, so the state is left off); in a sentence (*sep* " in "),
 * "Davis Wade Stadium in Starkville". Null when none is on record.
 * static_pages.venue_name() is the same.
 */
export function venueName(venue, sep = " • ") {
  if (!venue?.name) return null;
  const city = String(venue.city ?? "").replace(/,\s*MS$/i, "").trim();
  return city ? `${venue.name}${sep}${city}` : venue.name;
}

/** "Projected champion" with a small trophy, over "Winona · 22%"; *champ* is projectedChampion()'s. */
export function championLine(champ) {
  return `<p class="champ-line"><span class="champ-line__label">${trophyIcon(18)}Projected champion:</span> `
    + `<span class="champ-line__team"><strong>${esc(champ.team)}</strong> · ${esc(formatPct(champ.p))}</span></p>`;
}

/**
 * Under the championship game's card in the bracket: where it's played, when
 * (*venue*.kickoff, in Central time, when known), and while it's still to play
 * in Projected odds, the projected champion (*champ*, or null). "" when there's
 * none of them. static_pages.final_note() is the same.
 */
export function finalNote(venue, champ) {
  const where = venueName(venue);
  const when = kickoffText(venue?.kickoff);
  const parts = `${where ? `<p class="tfinal__venue">${esc(where)}</p>` : ""}${when ? `<p class="tfinal__venue">${esc(when)}</p>` : ""}`
    + `${champ ? championLine(champ) : ""}`;
  return parts ? `<div class="tfinal">${parts}</div>` : "";
}

/**
 * A finished season's champion, over its bracket: the trophy, "2025 Class 3A
 * State Champion", the team, and the championship game's result and venue.
 * *result* is layoutResults()'s for the final ({ winner, loser, winnerScore,
 * loserScore }); *venue* the season's championship venue, or null.
 * static_pages.py's champion_banner() writes the same.
 */
export function championBanner(season, clazz, result, teams, venue = null) {
  const score = result.winnerScore != null && result.loserScore != null ? ` ${result.winnerScore}–${result.loserScore}` : "";
  const where = venueName(venue, " in ");
  const beat = result.loser ? `<p class="champion__game">Beat ${esc(result.loser)}${score} in the Championship Game${where ? ` at ${esc(where)}` : ""}</p>` : "";
  return `<section class="champion" aria-label="State champion">${trophyIcon(56, clazz)}`
    + `<div class="champion__text"><p class="champion__label">${esc(String(season))} Class ${esc(String(clazz))}A State Champion</p>`
    + `<p class="champion__team">${teamLabel(result.winner, teams)}</p>${beat}</div></section>`;
}

/** The sizes made of every R2 image, each its longest side (image_helpers.py's IMAGE_SIZES). */
export const IMAGE_SIZES = [96, 160, 192, 320, 512];

/**
 * An uploaded image at most *width* px across: an R2 image (a URL ending in /original.png) as the smallest
 * copy made that's at least that big, a WebP; the helmet artwork is uploaded at 2000+ px, far more than a
 * mark or a matchup shows. Any other URL as it is. static_pages.py's sized_image() writes the same.
 */
export function sizedImage(url, width) {
  if (!url.endsWith("/original.png")) return url;
  const size = IMAGE_SIZES.find((s) => s >= width);
  return size ? `${url.slice(0, -"original.png".length)}${size}.webp` : url;
}

/**
 * A game with both teams known, as its sheet shows it: the two teams' helmets facing each other, *left*
 * (the visitor, or at a neutral site the team that isn't the designated home team) facing right,
 * *joiner* ("at" or "vs"), then *right* (the home team) facing left, and under each helmet *details*
 * ([left, right], HTML: the team's name, score, seed, record). A helmet is the team's artwork facing that
 * way (its alt text naming the team: helmetAlt), else a helmet in its colors turned that way, else its
 * initials.
 */
export function matchupHelmets(left, leftTeam, right, rightTeam, joiner, details) {
  const helmet = (name, team, facing) => {
    const url = facing === "right" ? team?.helmet_right_url : team?.helmet_left_url;
    if (url) return `<img class="matchup__helmet" src="${esc(sizedImage(url, 320))}" alt="${esc(helmetAlt(name, team))}" width="160" height="136">`;
    const colors = teamRawColors(team);
    if (colors) return `<span class="matchup__helmet matchup__helmet--plain" aria-hidden="true">${genericHelmet(colors, name, 120, facing)}</span>`;
    return `<span class="matchup__helmet matchup__helmet--plain" aria-hidden="true"><span class="mark mark--initials mark--lg">${esc(initials(name))}</span></span>`;
  };
  const side = (name, team, facing, more) => `<div class="matchup__side">${helmet(name, team, facing)}${more}</div>`;
  return `<div class="matchup">${side(left, leftTeam, "right", details[0])}`
    + `<span class="matchup__joiner" aria-hidden="true">${esc(joiner)}</span>${side(right, rightTeam, "left", details[1])}</div>`;
}

/**
 * A helmet image's alt text: "South Panola Tigers helmet" (the mascot when known). It names the team,
 * so image search can tell whose helmet it is. static_pages.py's helmet_alt() writes the same.
 */
export function helmetAlt(name, team) {
  const mascot = String(team?.mascot ?? "").trim();
  return mascot ? `${name} ${mascot} helmet` : `${name} helmet`;
}

/**
 * Helmet image when one exists (alt text naming the team: helmetAlt), else the default helmet in the
 * team's colors, else initials in a neutral squircle (both decorative: the team's name is beside them).
 */
export function teamMark(name, team, { size = 24 } = {}) {
  const lg = size >= 48 ? " mark--lg" : "";
  if (team?.helmet_url) {
    return `<img class="mark mark--helmet${lg}" src="${esc(sizedImage(team.helmet_url, size >= 48 ? 192 : 96))}" alt="${esc(helmetAlt(name, team))}" width="${size}" height="${size}" loading="lazy">`;
  }
  const colors = teamRawColors(team);
  if (colors) return genericHelmet(colors, name, size);
  return `<span class="mark mark--initials${lg}" aria-hidden="true">${esc(initials(name))}</span>`;
}

/** Inline style carrying a team's clamped UI color for both themes. */
export function teamColorStyle(team) {
  const colors = teamUiColors(team);
  // Escaped even though the colors are computed server-side: an attribute is no place to trust data.
  return colors ? ` style="--team-ui-light:${esc(colors.light)};--team-ui-dark:${esc(colors.dark)}"` : "";
}

/**
 * Breadcrumbs: where this page sits (Home › Class 7A › Region 2-7A). *trail*
 * is [[label, href], …]; the last entry is this page, shown but not linked.
 * static_pages.py's breadcrumb_nav() writes the same markup.
 */
export function breadcrumbs(trail) {
  const items = trail.map(([label, href], i) => (i === trail.length - 1
    ? `<li aria-current="page">${esc(label)}</li>`
    : `<li><a href="${esc(href)}">${esc(label)}</a></li>`));
  return `<nav class="crumbs" aria-label="Breadcrumb"><ol>${items.join("")}</ol></nav>`;
}

/** Helmet + name: how a team is usually shown. */
export function teamLabel(name, teams) {
  return `<span class="team">${teamMark(name, teams?.[name])}<span class="team-name">${esc(name)}</span></span>`;
}

// ---------------------------------------------------- condition chips

/** One condition as a chip: helmet, subject team, and what has to happen. */
export function conditionChip(cond, teams) {
  if (cond.type === "game_result") {
    const subject = cond.school;
    const verb = cond.required_result === "loss" ? "loses to" : "beats";
    return `<span class="chip">${teamMark(subject, teams?.[subject])}<span><span class="chip__subject">${esc(subject)}</span> ${verb} ${esc(cond.opponent)}${esc(marginText(cond.min_margin, cond.max_margin))}</span></span>`;
  }
  if (cond.type === "playoff_win") {
    // "wins its First Round game vs the Region 2 #2 Seed", "wins its Quarterfinal game vs Neshoba Central"
    const vs = cond.opponent ? ` vs ${cond.byPosition ? "the " : ""}${cond.opponent}` : "";
    return `<span class="chip">${teamMark(cond.school, teams?.[cond.school])}<span><span class="chip__subject">${esc(cond.school)}</span> wins its ${esc(cond.round.replace(/s$/, ""))} game${esc(vs)}</span></span>`;
  }
  if (cond.type === "coin_flip") {
    return `<span class="chip chip--text">${ICONS.coin}<span>${esc(cond.description)}</span></span>`;
  }
  return `<span class="chip chip--text"><span>${esc(cond.description ?? "")}</span></span>`;
}

/**
 * OR-of-AND condition groups. AND links chips with a short vertical
 * connector; alternatives are split by a full-width rule with an inverted OR
 * pill. The grammar is explicit text, never position alone, so it survives
 * wrapping on narrow screens.
 */
export function conditionGroups(groups, teams) {
  const rendered = groups.filter((g) => g.length).map((group) => {
    const chips = group.map((c) => conditionChip(c, teams));
    return `<div class="cond-group">${chips.join('<div class="and"><span>AND</span></div>')}</div>`;
  });
  return `<div class="conditions">${rendered.join('<div class="or"><span>OR</span></div>')}</div>`;
}

/**
 * Requirements that must all hold (scenarios.js's `allOf`): their shared
 * conditions, then each set of alternatives in a box headed "AND ONE OF"
 * ("ONE OF" when nothing comes before it). A lone set of alternatives needs
 * no box.
 */
export function allOfConditions({ common, alternatives }, teams) {
  if (!common.length && alternatives.length === 1) return conditionGroups(alternatives[0], teams);
  let html = common.length ? conditionGroups([common], teams) : "";
  for (const ways of alternatives) {
    const label = html ? "AND ONE OF" : "ONE OF";
    html += `<div class="oneof${label === "ONE OF" ? " oneof--first" : ""}" role="group" aria-label="${label === "ONE OF" ? "One of" : "And one of"}">`
      + `<span class="oneof__label" aria-hidden="true">${label}</span>${conditionGroups(ways, teams)}</div>`;
  }
  return html;
}

/**
 * Conditions in the order they happen: `regular` (scenarios.js's `allOf` of
 * the regular-season requirements: a seed's results, or two teams'), then
 * `after`, which must all hold too (playoff games, in order). Shared results
 * first, each set of alternatives in its own box ("ONE OF", then "AND ONE
 * OF"), then an AND down to the games. Nothing before the games leaves just
 * the games.
 */
export function conditionsThen(regular, after, teams) {
  const { common, alternatives } = regular;
  if (!alternatives.length) return common.length || after.length ? conditionGroups([[...common, ...after]], teams) : "";
  let html = common.length ? conditionGroups([common], teams) : "";
  for (const ways of alternatives) {
    const first = !html;
    html += `<div class="oneof${first ? " oneof--first" : ""}" role="group" aria-label="${first ? "One of" : "And one of"}">`
      + `<span class="oneof__label" aria-hidden="true">${first ? "ONE OF" : "AND ONE OF"}</span>${conditionGroups(ways, teams)}</div>`;
  }
  return after.length ? `${html}<div class="and"><span>AND</span></div>${conditionGroups([after], teams)}` : html;
}

// -------------------------------------------------------- scenario card

/** An outcome card; `level` is its heading's level, one below the heading it sits under. */
export function scenarioCard({ title, p = null, groups, provenanceHtml = "", team = null, teams, level = 4 }) {
  const odds = p == null ? "" : oddsCell(p);
  return `<article class="scenario"${teamColorStyle(team)}>
    <div class="scenario__head"><h${level} class="scenario__title">${esc(title)}\u00a0<span class="scenario__if">IF</span></h${level}>${odds}</div>
    ${provenanceHtml}
    <div class="scenario__body">${conditionGroups(groups, teams)}</div>
  </article>`;
}

// ------------------------------------------------------------- game card

/** A game as a report names it: "Seminary 21, Raleigh 28" once played, else "Seminary at Raleigh". */
export function gameLabel(game) {
  return game.awayScore != null && game.homeScore != null
    ? `${game.away} ${game.awayScore}, ${game.home} ${game.homeScore}`
    : `${game.away} ${game.joiner} ${game.home}`;
}

/**
 * A game's report buttons, in a game day's report list (app.js openDayReport): "Wrong score" for a finished
 * game, "Report score" for one from `today` (ISO) or earlier with no score yet, "Wrong date", and
 * "Wrong location".
 */
export function reportButtons(game, today) {
  const label = gameLabel(game);
  const played = game.awayScore != null && game.homeScore != null;
  const at = `data-date="${esc(game.date)}" data-away="${esc(game.away)}" data-home="${esc(game.home)}" data-joiner="${esc(game.joiner)}"`;
  const buttons = [];
  if (played) {
    buttons.push(`<button type="button" class="game-card__report" data-score-report ${at} data-away-score="${esc(game.awayScore)}" data-home-score="${esc(game.homeScore)}">Wrong score<span class="visually-hidden"> for ${esc(label)}</span></button>`);
  } else if (today && game.date <= today) {
    buttons.push(`<button type="button" class="game-card__report" data-score-report ${at}>Report score<span class="visually-hidden"> for ${esc(label)}</span></button>`);
  }
  buttons.push(`<button type="button" class="game-card__report" data-date-report ${at}>Wrong date<span class="visually-hidden"> for ${esc(label)}</span></button>`);
  buttons.push(`<button type="button" class="game-card__report" data-location-report ${at}>Wrong location<span class="visually-hidden"> for ${esc(label)}</span></button>`);
  return `<div class="game-card__reports">${buttons.join("")}</div>`;
}

/**
 * One region game: the visitor on top with "at" (or "vs" at a neutral
 * site), the home team below. Finished games add each side's score and
 * bold the winner. `game` is { date?, away, home, joiner, awayScore?,
 * homeScore?, winner? }; `focus` outlines the card when the picked team
 * plays in it. Its reports are offered once per game day (app.js's dayReport).
 */
export function gameCard(game, teams, { focus = null } = {}) {
  const played = game.awayScore != null && game.homeScore != null;
  const side = (name, score) => {
    const won = played && game.winner === name;
    return `<span class="game-card__team${won ? " is-winner" : ""}">${teamLabel(name, teams)}`
      + `${played ? `<span class="game-card__score">${esc(score)}</span>` : ""}</span>`;
  };
  const mine = focus && (game.away === focus || game.home === focus);
  const label = gameLabel(game);
  return `<li class="game-card${mine ? " is-focus" : ""}">
    <span class="visually-hidden">${esc(label)}</span>
    <div class="game-card__row" aria-hidden="true">${side(game.away, game.awayScore)}<span class="game-card__joiner">${esc(game.joiner)}</span></div>
    <div class="game-card__row" aria-hidden="true">${side(game.home, game.homeScore)}</div>
  </li>`;
}

// ---------------------------------------------------- complete scenario

/**
 * One complete scenario: its label (and its chance, when given), the seeds it
 * produces (and who misses out), then the results that produce it. `focus`
 * highlights the picked team's line; `provenanceHtml` goes under the head
 * with the chance, so a cropped card still says what it shows. `level` is
 * its heading's level, one below the heading it sits under.
 */
export function outcomeScenarioCard({ label, seeds, out, groups, common = [], why = [] }, teams, { focus = null, p = null, provenanceHtml = "", explainId = null, level = 4 } = {}) {
  // A tie left to the tiebreaker is one row over its places: its teams, unordered, and what decides it.
  const seedRows = seeds.map(({ seed, team, teams: tied, note }) => (tied
    ? `<li class="outcome__tie${tied.includes(focus) ? " is-focus" : ""}"><span class="outcome__seed">${esc(seed)}</span>`
      + `<span class="outcome__tie-body"><span class="outcome__tie-teams">${tied.map((t) => teamLabel(t, teams)).join("")}</span>`
      + `<span class="outcome__tie-note">${esc(note)}</span></span></li>`
    : `<li${team === focus ? ' class="is-focus"' : ""}><span class="outcome__seed">${seed}</span>${teamLabel(team, teams)}</li>`));
  const outLine = out.length
    ? `<p class="outcome__out"><span class="outcome__out-label">Out</span> ${out.map((t) => (t === focus ? `<strong>${esc(t)}</strong>` : esc(t))).join(", ")}</p>`
    : "";
  // Shared conditions once, then the alternatives in a box headed "AND ONE OF", so it's clear where
  // they end.
  const alternatives = common.length
    ? `${conditionGroups([common], teams)}<div class="oneof" role="group" aria-label="And one of">`
      + `<span class="oneof__label" aria-hidden="true">AND ONE OF</span>${conditionGroups(groups, teams)}</div>`
    : conditionGroups(groups, teams);
  const body = groups.length || common.length
    ? `<p class="outcome__if">IF</p><div class="scenario__body">${alternatives}</div>`
    : "";
  const title = `<h${level} class="scenario__title">${esc(label)}</h${level}>`;
  const head = p == null ? title : `<div class="scenario__head">${title}${oddsCell(p)}</div>${provenanceHtml}`;
  return `<article class="scenario outcome">
    ${head}
    <ol class="outcome__seeds" aria-label="Seeds">${seedRows.join("")}</ol>
    ${outLine}
    ${body}
    ${why.length && explainId != null ? explainButton(explainId, label) : ""}
  </article>`;
}

/** The card's button to its explanation sheet (the app opens it by `data-explain-open`). */
function explainButton(id, label) {
  return `<button type="button" class="outcome__explain" data-explain-open="${esc(id)}" aria-haspopup="dialog">`
    + `${ICONS.bulb}Explanation<span class="visually-hidden"> of ${esc(label)}</span></button>`;
}

/**
 * A scenario's ties, explained: for each tie reaching the playoff places,
 * its teams and places, the results it holds for when it doesn't hold for
 * all of them, and one numbered sentence per tiebreaker step.
 */
export function whyTies(why) {
  return why.map((w) => `<div class="why-tie">
      <h4 class="why-tie__title">${esc(w.title)}</h4>
      ${w.when ? `<p class="why-tie__when">${esc(w.when)}:</p>` : ""}
      <ol class="tiebreak__steps">${w.steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ol>
    </div>`).join("");
}

// -------------------------------------------------------- class scrubber

/**
 * The class row: one link per class (each its own page), styled as a
 * segmented control. The current class is marked aria-current.
 */
export function classScrubber(classes, selected, hrefFor = (c) => `/standings/${c}a`) {
  const items = classes.map((c) => {
    const current = c === selected ? ' aria-current="page"' : "";
    return `<a class="scrubber__item" href="${esc(hrefFor(c))}" data-class="${c}"${current}>${c}A</a>`;
  });
  return `<nav class="scrubber" aria-label="Classification">${items.join("")}</nav>`;
}

export const chevronIcon = ICONS.chevron;

// ------------------------------------------------------------- the page's image to share
// At the foot of a bracket or region page, its image to share (the one its share sheet opens on), with
// what it shows and two buttons: Share (the share sheet) and Download. static_pages.py's share_shot()
// writes the same, so the page reads the same before the app loads.

export const SHARE_ICON = '<svg viewBox="0 0 20 20" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M10 12.5V3"/><path d="M6.5 6.5 10 3l3.5 3.5"/><path d="M5 9.5H4.5A1.5 1.5 0 0 0 3 11v4.5A1.5 1.5 0 0 0 4.5 17h11a1.5 1.5 0 0 0 1.5-1.5V11a1.5 1.5 0 0 0-1.5-1.5H15"/></svg>';
export const DOWNLOAD_ICON = '<svg viewBox="0 0 20 20" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M10 3v9.5"/><path d="M6.5 9 10 12.5 13.5 9"/><path d="M4 16.5h12"/></svg>';

/**
 * The bracket's image, in words: its alt text and the caption beside it. *final* is the championship's
 * result ({ winner, loser, winnerScore, loserScore }, as championBanner takes it) once played; *odds* whether the image shows the
 * Projected odds; *played* whether any game is.
 */
export function bracketShotText(season, clazz, { final = null, odds = false, played = false } = {}) {
  const name = `${season} Class ${clazz}A`;
  if (final?.winner) {
    const scored = final.winnerScore != null && final.loserScore != null;
    const score = scored ? `${final.winnerScore}–${final.loserScore}` : "";
    return {
      alt: `${season} MHSAA Class ${clazz}A football playoff bracket: ${final.winner} beat ${final.loser}${score ? ` ${score}` : ""} in the state championship.`,
      caption: `The ${name} bracket with every round’s results through ${final.winner}’s ${score ? `${score} ` : ""}state title win over ${final.loser}. Share it or save it.`,
    };
  }
  const shows = [played ? "the results so far" : null, odds ? "the Projected odds" : null].filter(Boolean).join(" and ");
  return {
    alt: `${season} MHSAA Class ${clazz}A football playoff bracket${odds ? ", with Projected odds" : ""}.`,
    caption: `The ${name} bracket${shows ? ` with ${shows}` : ""}. Share it or save it.`,
  };
}

/** A region's image, in words: "Region 1-6A’s final standings: <headline> Share it or save it." */
export function regionShotText(season, clazz, region, { headline = null, final = false } = {}) {
  const name = `Region ${region}-${clazz}A`;
  const lead = headline ? `: ${headline}` : ".";
  return {
    alt: `${season} ${name} football standings${headline ? `: ${headline}` : "."}`,
    caption: `${name}’s ${final ? "final " : ""}standings${lead} Share it or save it.`,
  };
}

/**
 * The section: *title* ("Share this bracket"), the image in the light and dark themes (*light*, *dark*:
 * their addresses; the page's theme shows one, as it does the Download link for it), its *alt* text and
 * *caption*, a Share button opening the page's share sheet for *what* ("bracket" or "region"), and
 * Download, saving it as *name*.
 */
export function shareShot({ what, title, light, dark, alt, caption, name }) {
  const img = (theme, src) => `<img class="share-shot__img share-shot__img--${theme}" src="${esc(src)}" alt="${esc(alt)}" loading="lazy">`;
  const save = (theme, src) => `<a class="share-sheet__secondary share-shot__download share-shot__download--${theme}" href="${esc(src)}" download="${esc(name)}">${DOWNLOAD_ICON}Download</a>`;
  return `<section class="share-shot" aria-labelledby="share-shot-title">${img("light", light)}${img("dark", dark)}`
    + `<div class="share-shot__text"><h2 class="section-title share-shot__title" id="share-shot-title">${esc(title)}</h2>`
    + `<p class="share-shot__caption">${esc(caption)}</p><div class="share-shot__actions">`
    + `<button type="button" class="share-sheet__primary" data-share-open="${esc(what)}" aria-haspopup="dialog">${SHARE_ICON}Share image</button>`
    + `${save("light", light)}${save("dark", dark)}</div></div></section>`;
}
