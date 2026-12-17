import { test } from "node:test";
import assert from "node:assert/strict";
import {
  shellSource,
  defaultTag, parseSeasons, seasonsBody, seasonsLabel, seasonsWorn,
  HELMET_SHELLS, LOGO_PROGRAMS, LOOK_FIELDS, SCHOOL_FIELDS, effectiveLook, finderMeta, helmetRow, imageUrl, invalid, logoRow, lookRow, newHelmetForm, newLogoForm, overrideChanges,
  programName, schoolHtml, spanLabel, withOverride,
} from "../html/static/js/moderate-schools.js";

const HAWKS = {
  id: 7, school: "Shaw", source: "file", note: null, color_variants: null,
  base: { first_season: null, last_season: 2019, mascot: "Hawks", primary_color: "Green", secondary_color: "Gold",
    primary_color_hex: "#00843D", secondary_color_hex: "#FFC72C", approximate: true },
  overrides: {},
};
const SHAW = {
  school: "Shaw", image_base: "https://images.unisdatabase.com", overrides: { mascot: "Warriors" },
  base: { display_name: "Shaw", city: "Shaw", zip: null, latitude: 33.6, longitude: -90.77, mascot: "Warrior", primary_color: "Maroon",
    secondary_color: "Gold", primary_color_hex: "#800000", secondary_color_hex: "#FFD700", logo_primary: "", logo_secondary: "", logo_tertiary: "" },
};

test("a span of seasons reads as the site says it", () => {
  assert.equal(spanLabel(null, 2019), "Through 2019");
  assert.equal(spanLabel(2020, null), "2020 on");
  assert.equal(spanLabel(2015, 2019), "2015–2019");
  assert.equal(spanLabel(2017, 2017), "2017");
  assert.equal(spanLabel(null, null), "Every season");
});

test("an override wins, and a blank season override means open", () => {
  assert.deepEqual(withOverride(SHAW.base, SHAW.overrides, "mascot"), { value: "Warriors", stored: "Warrior", overridden: true });
  const look = effectiveLook({ ...HAWKS, overrides: { first_season: "2015", last_season: "", approximate: "false" } });
  assert.equal(look.first_season, 2015);
  assert.equal(look.last_season, null);
  assert.equal(look.approximate, false);
});

test("a form's changes become overrides set, or cleared back to the stored value", () => {
  // Mascot typed back to its stored value: the override is cleared. A new primary color: set.
  const changes = overrideChanges(SCHOOL_FIELDS, SHAW.base, SHAW.overrides, { mascot: "Warrior", primary_color: "Crimson", secondary_color: "Gold" });
  assert.deepEqual(changes, [{ field: "mascot", clear: true }, { field: "primary_color", value: "Crimson" }]);
  // A look's season emptied (open) is an override of "" when the file has a year.
  assert.deepEqual(overrideChanges(LOOK_FIELDS, HAWKS.base, {}, { last_season: "" }), [{ field: "last_season", value: "" }]);
});

test("each form value is checked before it's sent", () => {
  assert.equal(invalid("season", ""), "");
  assert.equal(invalid("season", "2019"), "");
  assert.notEqual(invalid("season", "19"), "");
  assert.notEqual(invalid("hex", "green"), "");
  assert.equal(invalid("hexes", "#FFD700, #000000"), "");
  assert.notEqual(invalid("hexes", "#FFD700, black"), "");
  assert.notEqual(invalid("number", "north"), "");
});

test("a past look shows its seasons, mascot, colors and where it's from; its form keeps the file's values", () => {
  const row = lookRow(HAWKS, null);
  assert.match(row, /Through 2019<\/span> · Hawks/);
  assert.match(row, /approximate colors/);
  assert.match(row, /from the file/);
  const form = lookRow({ ...HAWKS, overrides: { primary_color: "Kelly green" } }, "look-7");
  assert.match(form, /name="primary_color" type="text" value="Kelly green"/);
  assert.match(form, /From the file: Green/);
  assert.match(form, /Reset to the file/);
  assert.doesNotMatch(form, /data-delete-look/); // a file look is removed from the file, not here
  assert.match(lookRow({ ...HAWKS, source: "moderator" }, "look-7"), /data-delete-look="7"/);
});

test("a logo's image is served from the image base; a full URL passes through; any other path shows nothing", () => {
  const base = "https://images.unisdatabase.com";
  assert.equal(imageUrl(base, "https://other/y.png"), "https://other/y.png");
  assert.equal(imageUrl(base, "engine/logos/3/aaaa1111/"), "https://images.unisdatabase.com/engine/logos/3/aaaa1111/96.webp");
  assert.equal(imageUrl(base, "archive/marks/x/bbbb2222/"), "https://images.unisdatabase.com/archive/marks/x/bbbb2222/96.webp");
  assert.equal(imageUrl(base, "engine/submissions/9/0/original.jpg"), "https://images.unisdatabase.com/engine/submissions/9/0/original.jpg");
  assert.equal(imageUrl(base, "logos/shaw.png"), "");
  assert.equal(imageUrl(base, ""), "");
  const row = logoRow({ id: 3, logo_type: "primary", program: "athletics", treatment: "standard", image_url: "engine/logos/3/aaaa1111/", year_start: 2020, year_end: null, is_primary: true, has_keyline: false, notes: null }, base, null);
  assert.match(row, /Primary<\/span> · 2020 on/);
  assert.match(row, /src="https:\/\/images.unisdatabase.com\/engine\/logos\/3\/aaaa1111\/96.webp"/);
});

test("a logo's row shows its program and treatment; its form lets a moderator change them", () => {
  const logo = { id: 4, logo_type: "secondary", program: "mens_basketball", treatment: "inverse", image_url: null,
    year_start: null, year_end: null, is_primary: false, has_keyline: false, notes: null };
  const row = logoRow(logo, "", null);
  assert.match(row, /<span class="ms-tag">men’s basketball<\/span><span class="ms-tag">inverse<\/span>/);
  const form = logoRow(logo, "", "logo-4");
  assert.match(form, /<select name="program">.*<option value="mens_basketball" selected>Men’s basketball<\/option>/);
  assert.match(form, /<select name="treatment">.*<option value="inverse" selected>Inverse, for dark backgrounds<\/option>/);
});

test("a new logo starts as the school-wide mark for light backgrounds, and every program is offered", () => {
  const form = newLogoForm();
  assert.match(form, /<option value="athletics" selected>Athletics \(the whole school\)<\/option>/);
  assert.match(form, /<option value="standard" selected>Standard, for light backgrounds<\/option>/);
  assert.deepEqual(LOGO_PROGRAMS.map(([c]) => c),
    ["athletics", "football", "baseball", "softball", "mens_basketball", "womens_basketball", "soccer", "volleyball"]);
  for (const [code] of LOGO_PROGRAMS) assert.match(form, new RegExp(`<option value="${code}"`));
  assert.ok(form.indexOf('name="program"') < form.indexOf('name="treatment"') && form.indexOf('name="treatment"') < form.indexOf('name="logo_type"'));
});

test("a program's name comes from its code; an unknown code shows as itself", () => {
  assert.equal(programName("womens_basketball"), "Women’s basketball");
  assert.equal(programName("athletics"), "Athletics");
  assert.equal(programName("lacrosse"), "lacrosse");
});

test("the whole school: its look now (an override marked), past looks, logos, helmets and each season", () => {
  const team = (season, mascot, p, s) => ({ school: "Shaw", season, mascot, city: "Shaw", class_: 1, region: 6, secondary_color_hex: s,
    color_variants: { primary: { raw: p, light: { ui: p, text: p }, dark: { ui: p, text: p } }, secondary: [] } });
  const html = schoolHtml({ school: SHAW, looks: [HAWKS], logos: [], helmets: [],
    seasons: [{ season: 2019, team: team(2019, "Hawks", "#00843D", "#FFC72C") }, { season: 2025, team: team(2025, "Warriors", "#800000", "#FFD700") }] }, null);
  assert.match(html, /Region 6-1A in 2025/);
  assert.match(html, /Warriors <span class="ms-tag ms-tag--override">override<\/span>/);
  assert.match(html, /Logos <button type="button" class="mod-button" data-edit="new-logo">/);
  assert.match(html, /None yet: a plain helmet in its colors/);
  assert.match(html, /2019<\/span>.*2025<\/span>/s);
});

test("each season's place, and its form: an independent's class and region come from the region file", async () => {
  const { seasonPlace, seasonsSection } = await import("../html/static/js/moderate-schools.js");
  assert.equal(seasonPlace({ class: 1, region: 6 }), "Region 6-1A");
  assert.equal(seasonPlace({ class: 1, region: null }), "1A Independent");
  const rows = [{ season: 2025, class: 1, region: 6, is_active: true }, { season: 2017, class: 1, region: null, is_active: false }];
  const html = seasonsSection(rows, null);
  assert.match(html, /2025<\/span><span>Region 6-1A<\/span>/);
  assert.match(html, /1A Independent <span class="ms-tag">not playing<\/span>/);
  assert.match(seasonsSection(rows, "season-2025"), /<select name="class">.*<option value="1" selected>1A/s);
  assert.match(seasonsSection(rows, "season-2017"), /an independent’s class and region come from the region file/);
  assert.doesNotMatch(seasonsSection(rows, "season-2017"), /name="region"/);
});

test("finderMeta: the region in the newest season, else the last season played", () => {
  assert.equal(finderMeta({ school: "Tupelo", season: 2026, class_: 7, region: 1 }, 2026), "Region 1-7A");
  assert.equal(finderMeta({ school: "Murrah", season: 2026, class_: 7, region: null }, 2026), "7A Independent");
  assert.equal(finderMeta({ school: "Bassfield", season: 2016, class_: 2, region: 7 }, 2026), "Last played 2016");
  assert.equal(finderMeta({ school: "New School" }, 2026), "");
});

const RALEIGH_2017 = {
  id: 33, year_first_worn: 2017, year_last_worn: null, primary_years: [{ start: 2017, end: null }], color: "Maroon", finish: "Gloss", photo: null,
  shells: [{ shell: "speed", image_left: "engine/helmets/33/speed/left/aaaa0001/", image_right: "engine/helmets/33/speed/right/aaaa0002/" },
    { shell: "speedflex", image_left: "engine/helmets/33/speedflex/left/aaaa0003/", image_right: "engine/helmets/33/speedflex/right/aaaa0004/" }],
};

test("a helmet design's row tags each shell it has; its thumbnail is the newest shell's drawing", () => {
  const row = helmetRow(RALEIGH_2017, "https://images.unisdatabase.com", null);
  assert.match(row, /<span class="ms-tag">speed<\/span><span class="ms-tag">speedflex<\/span>/);
  assert.match(row, /src="https:\/\/images.unisdatabase.com\/engine\/helmets\/33\/speedflex\/right\/aaaa0004\/96.webp"/);
});

test("a helmet's form lists its shells with their uploads and offers only the shells it doesn't have", () => {
  const form = helmetRow(RALEIGH_2017, "", "helmet-33");
  assert.match(form, /Classic through 2008, Speed from 2009 to 2018 and Speedflex from 2019/);
  for (const shell of ["speed", "speedflex"]) {
    assert.match(form, new RegExp(`name="shell_${shell}_right"`));
    assert.match(form, new RegExp(`name="shell_${shell}_left"`));
    assert.match(form, new RegExp(`data-delete-shell="33/${shell}"`));
  }
  const offered = [...form.matchAll(/<select name="new_shell">(.*?)<\/select>/g)][0][1];
  assert.deepEqual([...offered.matchAll(/value="([a-z_]+)"/g)].map((m) => m[1]), ["leather", "plastic", "double_bar", "classic"]);
  assert.match(form, /name="image_photo"/);
});

test("a new helmet starts on Speedflex; a design with every shell offers none to add", () => {
  assert.match(newHelmetForm(), /<option value="speedflex" selected>Speedflex<\/option>/);
  const all = { ...RALEIGH_2017, shells: HELMET_SHELLS.map(([shell]) => ({ shell, image_left: null, image_right: "r" })) };
  assert.doesNotMatch(helmetRow(all, "", "helmet-33"), /name="new_shell"/);
  assert.deepEqual(HELMET_SHELLS.map(([c]) => c), ["leather", "plastic", "double_bar", "classic", "speed", "speedflex"]);
});

test("a design from the uniform archive is tagged; its shells say where their drawings come from", () => {
  const archive = { shell: "speed", image_left: "archive/l/", image_right: "archive/r/", archive_left: "archive/l/", archive_right: "archive/r/" };
  const ours = { shell: "speedflex", image_left: "archive/l2/", image_right: "engine/helmets/33/speedflex/right/aaaa0004/", archive_left: "archive/l2/", archive_right: "archive/r2/" };
  const own = { shell: "classic", image_left: "engine/l/", image_right: "engine/r/" };
  assert.equal(shellSource(archive), "archive");
  assert.equal(shellSource(ours), "ours");
  assert.equal(shellSource(own), "engine");
  assert.equal(shellSource({ shell: "speed", image_left: null, image_right: "archive/r/", archive_left: null, archive_right: "archive/r/" }), "archive");
  const design = { ...RALEIGH_2017, archive_key: "Raleigh/2017 Maroon", shells: [archive, ours] };
  assert.match(helmetRow(design, "https://images.unisdatabase.com", null), /<span class="ms-tag">uniform archive<\/span>/);
  assert.doesNotMatch(helmetRow(RALEIGH_2017, "https://images.unisdatabase.com", null), /uniform archive/);
  const form = helmetRow(design, "https://images.unisdatabase.com", "helmet-33");
  assert.match(form, /Speed<\/span><br><span class="ms-src">From the uniform archive<\/span>/);
  assert.match(form, /Uploading our own drawing replaces the archive’s for this shell/);
  assert.doesNotMatch(form, /data-delete-shell="33\/speed"/); // the archive's next update would bring it back
  assert.match(form, /Speedflex<\/span> <span class="ms-tag ms-tag--override">override<\/span>/);
  assert.match(form, /data-archive-shell="33\/speedflex">Use the archive’s again<\/button>/);
  assert.match(form, /name="shell_speed_right"/);
  assert.match(form, /name="shell_speedflex_left"/);
  assert.match(helmetRow({ ...RALEIGH_2017, shells: [own] }, "", "helmet-33"), /data-delete-shell="33\/classic"/);
});

test("seasons are read and written as spans", () => {
  assert.deepEqual(parseSeasons("2009–2013, 2022–"), [{ start: 2009, end: 2013 }, { start: 2022, end: null }]);
  assert.deepEqual(parseSeasons("2010, 2024"), [{ start: 2010, end: 2010 }, { start: 2024, end: 2024 }]);
  assert.deepEqual(parseSeasons("2009-2013,2022 - 2026"), [{ start: 2009, end: 2013 }, { start: 2022, end: 2026 }]);
  assert.deepEqual(parseSeasons(" "), []);
  for (const bad of ["2013–2009", "2022–, 2024", "2010–2015, 2012", "2024, 2010", "twenty"]) assert.equal(parseSeasons(bad), null, bad);
  assert.equal(seasonsLabel([{ start: 2009, end: 2013 }, { start: 2022, end: null }, ]), "2009–2013, 2022–");
  assert.equal(seasonsLabel([{ start: 2010, end: 2010 }]), "2010");
  assert.equal(invalid("seasons", ""), "Seasons like 2009–2013, 2022–");
  assert.equal(invalid("seasons", "2009–2013"), "");
  assert.equal(invalid("seasons-or-none", ""), "");
  assert.equal(invalid("seasons-or-none", "2013–2009"), "Seasons like 2010, 2024, or empty");
});

test("a helmet design shows the seasons it's worn and the ones it's the default", () => {
  const twice = { ...RALEIGH_2017, year_first_worn: 2009, year_last_worn: 2026,
    years_worn: [{ start: 2009, end: 2013 }, { start: 2022, end: 2026 }], primary_years: [{ start: 2010, end: 2010 }, { start: 2024, end: 2024 }] };
  assert.deepEqual(seasonsWorn(RALEIGH_2017), [{ start: 2017, end: null }]);
  const row = helmetRow(twice, "", null);
  assert.match(row, /<span class="ms-when">2009–2013, 2022–2026<\/span><span class="ms-tag">default 2010, 2024<\/span>/);
  assert.match(defaultTag(RALEIGH_2017), />default</);
  assert.equal(defaultTag({ ...RALEIGH_2017, primary_years: null }), "");
  assert.doesNotMatch(row, /primary/);
  const form = helmetRow(twice, "", "helmet-33");
  assert.match(form, /<span>Seasons worn<\/span><input name="seasons_worn" type="text" value="2009–2013, 2022–2026" data-kind="seasons"/);
  assert.match(form, /<span>Default in<\/span><input name="default_in" type="text" value="2010, 2024" data-kind="seasons-or-none" placeholder="Never"/);
  assert.match(form, /a secondary in the rest/);
  assert.doesNotMatch(form, /name="is_primary"|First season worn/);
  assert.match(newHelmetForm(), /name="seasons_worn" type="text" value=""/);
});

test("what a helmet form sends for its seasons", () => {
  const form = (worn, dflt) => ({ elements: { seasons_worn: { value: worn }, default_in: { value: dflt } } });
  assert.deepEqual(seasonsBody(form("2009–2013, 2022–", "2010")), {
    year_first_worn: 2009, year_last_worn: null, years_worn: [{ start: 2009, end: 2013 }, { start: 2022, end: null }],
    primary_years: [{ start: 2010, end: 2010 }],
  });
  assert.equal(seasonsBody(form("2017–2019", "")).primary_years, null);
  assert.equal(seasonsBody(form("2017–2019", "")).year_last_worn, 2019);
});
