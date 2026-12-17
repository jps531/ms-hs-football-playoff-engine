// The moderation queue's items from the uniform archive: a design it added (added to the site once a moderator
// gives its details) and one it dropped (kept with our own copy, or removed).
import { test } from "node:test";
import assert from "node:assert/strict";
import { decisionLabels, decisionRequest, goneUntil, itemHtml, shellNames, typeLabel } from "../html/static/js/moderation.js";

const BASE = "https://images.unisdatabase.com";
const SHELLS = [{ shell: "speedflex", left: "archive/marks/football/taylorsville/l/855ee855/", right: "archive/marks/football/taylorsville/r/80bc5f38/" }];
const NEW = {
  id: 41, type: "archive_helmet_new", status: "pending", school: "Taylorsville", submitted_at: "2026-12-17T13:00:00Z", reviewed_at: null,
  payload: { archive_key: "Taylorsville/2027 Gold", design: "2027 Gold", year: 2027, color: "Gold", shells: SHELLS }, image_base: BASE,
};
const GONE = {
  id: 42, type: "archive_helmet_gone", status: "pending", school: "Raleigh", submitted_at: "2026-12-17T13:00:00Z", reviewed_at: null,
  payload: { archive_key: "Raleigh/2017 Maroon", helmet_design_id: 33, design: "2017 Maroon", year_first_worn: 2017, year_last_worn: 2019,
    shells: [{ shell: "speed", left: "archive/l/", right: "archive/r/" }, ...SHELLS] },
  image_base: BASE,
};
const text = (html) => html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();

test("a design the archive added shows its drawings and asks for its details", () => {
  assert.equal(typeLabel(NEW), "New helmet from the uniform archive");
  const html = itemHtml(NEW, Date.parse("2026-12-17T15:00:00Z"));
  assert.match(text(html), /Taylorsville · 2027 Gold · Speedflex/);
  assert.match(html, /src="https:\/\/images\.unisdatabase\.com\/archive\/marks\/football\/taylorsville\/r\/80bc5f38\/96\.webp" alt="Facing right"/);
  assert.match(text(html), /It isn’t on the site until you save its details/);
  assert.match(html, /name="year_first_worn"[^>]*value="2027"/);
  assert.match(html, /<option value="">Not known<\/option><option value="Gloss">Gloss/);
  assert.match(html, /name="is_primary">/); // not checked: a moderator says it's the default
  assert.match(text(html), /ends Taylorsville’s previous Gold design the season before/);
  assert.match(html, /value="approve">Add it to the site<\/button>/);
  assert.match(html, /value="reject">Leave it out<\/button>/);
  assert.doesNotMatch(html, /<textarea/);
});

test("a design the archive dropped says until when it loads, and offers keeping or removing it", () => {
  assert.equal(goneUntil("2026-12-17T13:00:00Z"), "Mar 17, 2027");
  assert.equal(goneUntil("nope"), "");
  const html = itemHtml(GONE, Date.parse("2026-12-18T15:00:00Z"));
  assert.match(text(html), /Raleigh · 2017 Maroon · Speed, Speedflex · on the site for 2017 to 2019/);
  assert.match(text(html), /stop loading once the archive deletes them, from about Mar 17, 2027/);
  assert.deepEqual(decisionLabels("archive_helmet_gone"), { approve: "Keep it, with our own copy", reject: "Remove it from the site" });
  assert.match(html, /value="keep">Keep it, with our own copy/);
  assert.match(html, /value="remove">Remove it from the site/);
  const open = itemHtml({ ...GONE, payload: { ...GONE.payload, year_last_worn: null } });
  assert.match(text(open), /on the site for 2017 on/);
  const one = itemHtml({ ...GONE, payload: { ...GONE.payload, year_last_worn: 2017 } });
  assert.match(text(one), /on the site for 2017 The archive/);
  const decided = itemHtml({ ...GONE, status: "approved", reviewed_at: "2026-12-18T15:00:00Z" });
  assert.doesNotMatch(decided, /stop loading/);
  assert.doesNotMatch(decided, /value="keep"/);
});

test("shell names", () => {
  assert.equal(shellNames([{ shell: "double_bar" }, { shell: "classic" }]), "Double Bar, Classic");
  assert.equal(shellNames(undefined), "");
});

test("what each decision sends", () => {
  const form = (archive, values = {}) => ({
    dataset: archive ? { archive } : {},
    elements: Object.fromEntries(Object.entries(values).map(([k, v]) => [k, typeof v === "boolean" ? { checked: v } : { value: v }])),
    querySelector: () => ({ value: " a note " }),
  });
  assert.deepEqual(decisionRequest(form("gone"), "keep"), { decision: "approve", body: { keep: true } });
  assert.deepEqual(decisionRequest(form("gone"), "remove"), { decision: "approve", body: { keep: false } });
  const details = form("new", { year_first_worn: "2027", year_last_worn: " ", finish: "Matte", is_primary: true });
  assert.deepEqual(decisionRequest(details, "approve"), {
    decision: "approve", body: { year_first_worn: 2027, year_last_worn: null, finish: "Matte", is_primary: true },
  });
  assert.deepEqual(decisionRequest(form("new", { finish: "" }), "approve").body.finish, null);
  assert.deepEqual(decisionRequest(details, "reject"), { decision: "reject", body: {} });
  assert.deepEqual(decisionRequest(form(null), "approve"), { decision: "approve", body: { notes: "a note" } });
});
