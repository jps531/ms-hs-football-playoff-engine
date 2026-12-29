// Pure formatting helpers. No DOM access, so they run under `node --test`.

// The one cutoff for reading a chance as certain (backend/helpers/certainty.py's
// CERTAIN_EPS). The server keeps every chance that isn't certain at least one in
// a million away from 0 and 1, so only a certainty comes this close.
export const EPS = 1e-9;

export function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
}

/**
 * Honest percentage text for a probability in [0, 1].
 * "0%" and "100%" are reserved for mathematical certainty; anything that
 * would round to them without being certain reads "<1%" / ">99%".
 */
export function formatPct(p) {
  if (p == null || Number.isNaN(p)) return "—";
  if (p <= EPS) return "0%";
  if (p >= 1 - EPS) return "100%";
  const rounded = Math.round(p * 100);
  if (rounded < 1) return "<1%";
  if (rounded > 99) return ">99%";
  return `${rounded}%`;
}

/**
 * Odds-ramp slot (1-5) for a probability, bucketed on the *displayed*
 * value so "79%" never lands in the 80s color.
 */
export function oddsBucket(p) {
  const text = formatPct(p);
  let shown;
  if (text === "—" || text === "<1%") shown = 0;
  else if (text === ">99%") shown = 99;
  else shown = Number.parseInt(text, 10);
  if (shown >= 80) return 5;
  return Math.floor(shown / 20) + 1;
}

export function isCertain(p) {
  return p != null && p >= 1 - EPS;
}

export function isImpossible(p) {
  return p != null && p <= EPS;
}

const DROPPED_WORDS = new Set(["county", "high", "school", "academy"]);
/** Schools whose initials aren't the rule's: "SS" has connotations no school wants. */
const INITIALS = new Map([["St. Stanislaus", "S"]]);

/**
 * A team's initials, on its default helmet (and alone, when it has no colors): first letters of significant
 * words, max two; "Greene County", with one left, is "GC". A few are set by hand (INITIALS). marks.py's initials() is the same.
 */
export function initials(name) {
  if (INITIALS.has(name)) return INITIALS.get(name);
  const words = String(name ?? "").split(/[\s\-/]+/).filter(Boolean);
  const significant = words.filter((w) => !DROPPED_WORDS.has(w.toLowerCase()));
  const pool = significant.length ? significant : words;
  const letters = pool.slice(0, 2).map((w) => w[0].toUpperCase()).join("");
  return letters.length === 1 && significant.length && words.some((w) => w.toLowerCase() === "county") ? `${letters}C` : letters;
}

/** Newspaper-style list: "A", "A and B", "A, B and C". */
export function joinNames(names) {
  if (names.length <= 1) return names.join("");
  return `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

/** Region record as W–L, adding –T only when there's a tie. */
export function recordText(w, l, t) {
  return t ? `${w}–${l}–${t}` : `${w}–${l}`;
}

/**
 * Winning-margin suffix for a chip. max is exclusive, null = unbounded.
 * Threshold form "by 11+", bounded range "by 8–10".
 */
export function marginText(min, max) {
  const lo = min ?? 1;
  if (lo <= 1 && max == null) return "";
  if (max == null) return ` by ${lo}+`;
  if (max === lo + 1) return ` by exactly ${lo}`;
  return ` by ${lo}–${max - 1}`;
}

/** "Oct 24" from an ISO date string, without timezone drift. */
export function shortDate(iso) {
  if (!iso) return "";
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

/** "Fri, Oct 24" for a game date. */
export function gameDate(iso) {
  if (!iso) return "";
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" });
}

// The pieces of a timestamp in Mississippi's time zone, whatever the reader's
// (the update schedule is Central): day ("Sat, Oct 24"), clock ("9:47"),
// period ("AM") and zone ("CDT"); null for a missing or unreadable time.
function centralParts(iso) {
  if (!iso) return null;
  const t = new Date(iso);
  if (Number.isNaN(t.getTime())) return null;
  const zone = { timeZone: "America/Chicago" };
  const day = t.toLocaleDateString("en-US", { ...zone, weekday: "short", month: "short", day: "numeric" });
  const parts = new Intl.DateTimeFormat("en-US", { ...zone, hour: "numeric", minute: "2-digit", timeZoneName: "short" })
    .formatToParts(t);
  const part = (type) => parts.find((p) => p.type === type)?.value ?? "";
  return { day, clock: `${part("hour")}:${part("minute")}`, period: part("dayPeriod"), zone: part("timeZoneName") };
}

/** The day (YYYY-MM-DD) a moment falls on in Central time, or null for a missing or unreadable one. */
export function centralDay(iso) {
  if (!iso) return null;
  const t = new Date(iso);
  if (Number.isNaN(t.getTime())) return null;
  return new Intl.DateTimeFormat("en-CA", { timeZone: "America/Chicago", year: "numeric", month: "2-digit", day: "2-digit" }).format(t);
}

/** When a game starts, in Central time: "Sat, Dec 5 · 12:00 PM CT"; "" for a missing or unreadable time. */
export function kickoffText(iso) {
  const p = centralParts(iso);
  return p ? `${p.day} · ${p.clock} ${p.period} CT` : "";
}

/**
 * When a set of numbers was calculated, given the earliest and latest times
 * behind them: "Sat, Oct 24 at 9:10 AM CDT" when they share a minute,
 * "Sat, Oct 24, between 9:05 and 9:20 AM CDT" within a day, and
 * "between Fri, Oct 23 at 9:12 AM and Sat, Oct 24 at 9:20 AM CDT" across days.
 * Either time alone stands for both.
 */
export function calculatedSpan(fromIso, toIso) {
  const a = centralParts(fromIso) ?? centralParts(toIso);
  const b = centralParts(toIso) ?? a;
  if (!a) return "";
  const full = (p) => `${p.day} at ${p.clock} ${p.period} ${p.zone}`;
  if (full(a) === full(b)) return full(a);
  if (a.zone !== b.zone) return `between ${full(a)} and ${full(b)}`;
  if (a.day !== b.day) return `between ${a.day} at ${a.clock} ${a.period} and ${full(b)}`;
  const start = a.period === b.period ? a.clock : `${a.clock} ${a.period}`;
  return `${a.day}, between ${start} and ${b.clock} ${b.period} ${b.zone}`;
}

// ------------------------------------------------------------ color contrast

function hexToRgb(hex) {
  const m = /^#?([0-9a-f]{6})$/i.exec(String(hex ?? "").trim());
  if (!m) return null;
  const n = Number.parseInt(m[1], 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

function luminance([r, g, b]) {
  const lin = (c) => {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
}

export function contrastRatio(hexA, hexB) {
  const a = hexToRgb(hexA);
  const b = hexToRgb(hexB);
  if (!a || !b) return 1;
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

/** Text color (white or neutral-900) that reads best on a filled swatch. */
export function inkFor(bgHex) {
  return contrastRatio(bgHex, "#FFFFFF") >= contrastRatio(bgHex, "#272727") ? "#FFFFFF" : "#272727";
}

function rgbToHsl([r, g, b]) {
  const [rn, gn, bn] = [r / 255, g / 255, b / 255];
  const max = Math.max(rn, gn, bn);
  const min = Math.min(rn, gn, bn);
  const l = (max + min) / 2;
  if (max === min) return [0, 0, l];
  const d = max - min;
  const s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
  let h;
  if (max === rn) h = (gn - bn) / d + (gn < bn ? 6 : 0);
  else if (max === gn) h = (bn - rn) / d + 2;
  else h = (rn - gn) / d + 4;
  return [h / 6, s, l];
}

function hslToHex([h, s, l]) {
  const hue = (p, q, t) => {
    let u = t;
    if (u < 0) u += 1;
    if (u > 1) u -= 1;
    if (u < 1 / 6) return p + (q - p) * 6 * u;
    if (u < 1 / 2) return q;
    if (u < 2 / 3) return p + (q - p) * (2 / 3 - u) * 6;
    return p;
  };
  let rgb;
  if (s === 0) rgb = [l, l, l];
  else {
    const q = l < 0.5 ? l * (1 + s) : l + s - l * s;
    const p = 2 * l - q;
    rgb = [hue(p, q, h + 1 / 3), hue(p, q, h), hue(p, q, h - 1 / 3)];
  }
  return `#${rgb.map((c) => Math.round(c * 255).toString(16).padStart(2, "0")).join("").toUpperCase()}`;
}

/**
 * Client-side fallback for a team color the backend hasn't clamped yet:
 * step lightness only (hue and saturation kept) toward whichever direction
 * gains contrast against the surface, until it reaches `target`.
 */
export function clampToSurface(hex, surfaceHex, target) {
  const rgb = hexToRgb(hex);
  if (!rgb) return null;
  if (contrastRatio(hex, surfaceHex) >= target) return hex.toUpperCase();
  const [h, s, l0] = rgbToHsl(rgb);
  const darken = luminance(hexToRgb(surfaceHex)) > 0.5;
  for (let i = 1; i <= 100; i += 1) {
    const l = darken ? l0 * (1 - i / 100) : l0 + (1 - l0) * (i / 100);
    const candidate = hslToHex([h, s, l]);
    if (contrastRatio(candidate, surfaceHex) >= target) return candidate;
  }
  return darken ? "#000000" : "#FFFFFF";
}

const LIGHT_SURFACE = "#FFFFFF";
const DARK_SURFACE = "#272727";

/**
 * UI-element team color for each theme (3:1 against the card surface).
 * Uses the backend's precomputed `color_variants` when present, else clamps
 * the raw primary hex once here.
 */
export function teamUiColors(team) {
  const primary = team?.color_variants?.primary;
  if (primary?.light?.ui && primary?.dark?.ui) {
    return { light: primary.light.ui, dark: primary.dark.ui };
  }
  const raw = primary?.raw ?? team?.primary_color_hex ?? null;
  if (!hexToRgb(raw)) return null;
  return {
    light: clampToSurface(raw, LIGHT_SURFACE, 3),
    dark: clampToSurface(raw, DARK_SURFACE, 3),
  };
}

/**
 * Raw team colors for the default helmet: shell = primary, second = first
 * secondary. Artwork, so never clamped (brief §5.5).
 */
export function teamRawColors(team) {
  const variants = team?.color_variants;
  const shell = variants?.primary?.raw ?? null;
  if (!hexToRgb(shell)) return null;
  const secondary = variants?.secondary?.[0]?.raw
    ?? String(team?.secondary_color_hex ?? "").split(",")[0].trim();
  const hex = (c) => `#${c.replace("#", "").toUpperCase()}`;
  return { shell: hex(shell), second: hexToRgb(secondary) ? hex(secondary) : "#FFFFFF" };
}

/**
 * The default helmet's decal: { oval, letters, ring } for a *shell* and *second* color, ring null for none.
 * The oval is the second color, with white or black letters (white where it reads, at 3:1) and a ring
 * around it, the letters' color where that shows on the shell. A white oval (or one the shell's own color,
 * which becomes white) has no ring, and letters in the shell's color, or near-black when that's too pale.
 * marks.py's helmet_decal() is the same.
 */
export function helmetDecal(shell, second) {
  const [white, black] = ["#FFFFFF", "#000000"];
  const onShell = (hex) => contrastRatio(hex, shell) >= 2.4;
  if (contrastRatio(second, white) < 1.15 || contrastRatio(second, shell) < 1.15) {
    if (onShell(white)) return { oval: white, letters: shell, ring: null };
    return { oval: white, letters: "#272727", ring: contrastRatio(shell, white) < 1.15 ? "#5C5C5C" : null };
  }
  const letters = contrastRatio(second, white) >= 3 ? white : black;
  const other = onShell(white) ? white : black;
  return { oval: second, letters, ring: onShell(letters) ? letters : other };
}

