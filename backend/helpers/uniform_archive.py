"""Helmets and logos from the uniform archive (jps531/uniform-database).

The archive publishes its football designs and logos at ``archive/export/v1/football.json`` in the R2 bucket
the engine shares with it (``IMAGE_BASE_URL``). ``sync`` brings the engine's rows in line with it, in one
transaction on a DB-API connection (``backend.tools.archive_sync`` and the ``archive-sync`` Prefect deployment
run it):

* **Designs the site already has** (matched by school, first season and color, and a drawing with the same
  hash) are linked: ``helmet_designs.archive_key`` is set and their drawings become the archive's. The
  engine's own copies are returned for deletion.
* **Linked designs and logos** keep the archive's current drawings: a new hash means a new prefix, and the
  archive deletes prefixes nothing references after 90 days. A drawing a moderator replaced with our own (the
  path shown isn't the archive's) is left alone; only its ``archive_*`` path is updated.
* **A design the archive adds** waits in the moderation queue (an ``archive_helmet_new`` submission) until a
  moderator gives it its seasons, finish and default, unless the reviewed answers (``REVIEWED``, the owner's
  answers from December 2026) already give them: then it's added, with an approved queue item recording it.
  A design with any queue item is never queued again, so one a moderator left out, or deleted, stays out.
* **A linked design the archive drops** waits in the queue as ``archive_helmet_gone``.
* **Logos** are added as they come (they aren't shown on the site's pages); a dropped one is reported once and
  unlinked.
* Teams the engine doesn't have, and those in ``SKIPPED_TEAMS``, are skipped and listed.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import requests

from backend.helpers.helmet_defaults import checked_seasons
from backend.helpers.image_helpers import ENGINE_USER_AGENT, SITE_LOGO_PROGRAM, SITE_LOGO_TREATMENT, image_base_url

EXPORT_PATH = "archive/export/v1/football.json"
EXPORT_VERSION = 1
REVIEWED = Path(__file__).resolve().parents[1] / "data" / "uniform_archive_reviewed.json"
NEW, GONE = "archive_helmet_new", "archive_helmet_gone"
REVIEWED_NOTE = "Added from the owner's review of the archive's designs (December 2026)."
LEFT_OUT_NOTE = "Left out in the owner's review of the archive's designs (December 2026)."
DROPPED_NOTE = "Closed: the uniform archive no longer lists this design."
# The archive's teams the owner asked to leave out for now (December 2026): not among the seasons checked, and
# mostly private schools. Skipped even if a school here has the same name.
SKIPPED_TEAMS = frozenset(
    {"Bailey Magnet", "Heritage", "Jackson Prep", "MRA", "Simpson Academy", "Tri County", "West Union"}
)
_HASH = re.compile(r"/([0-9a-f]{8})[0-9a-f]*/$")


@dataclass(frozen=True)
class ArchiveShell:
    """One shell's drawings in the archive: their prefixes (``archive/...``, ending in ``/``)."""

    shell: str
    left: str
    right: str


@dataclass(frozen=True)
class ArchiveDesign:
    """A helmet design in the archive's export."""

    key: str
    team: str
    design: str
    year: int
    color: str
    shells: tuple[ArchiveShell, ...]

    def payload(self) -> dict[str, Any]:
        """The queue item's payload for this design (submissions.payload's archive_helmet_new shape)."""
        return {
            "archive_key": self.key,
            "design": self.design,
            "year": self.year,
            "color": self.color,
            "shells": [{"shell": s.shell, "left": s.left, "right": s.right} for s in self.shells],
        }


@dataclass(frozen=True)
class ArchiveLogo:
    """A logo in the archive's export."""

    key: str
    team: str
    logo_type: str
    program: str
    treatment: str
    prefix: str


@dataclass
class SyncReport:
    """What a sync did (or, in a dry run, would do)."""

    linked: list[str] = field(default_factory=list)
    added: list[str] = field(default_factory=list)
    left_out: list[str] = field(default_factory=list)
    queued_new: list[str] = field(default_factory=list)
    queued_gone: list[str] = field(default_factory=list)
    closed_new: list[str] = field(default_factory=list)
    refreshed: list[str] = field(default_factory=list)
    kept_ours: list[str] = field(default_factory=list)
    logos_linked: list[str] = field(default_factory=list)
    logos_added: list[str] = field(default_factory=list)
    logos_refreshed: list[str] = field(default_factory=list)
    logos_gone: list[str] = field(default_factory=list)
    skipped_teams: list[str] = field(default_factory=list)
    stadiums_linked: list[str] = field(default_factory=list)
    stadiums_updated: list[str] = field(default_factory=list)
    stadiums_kept: list[str] = field(default_factory=list)
    stadium_names: list[str] = field(default_factory=list)
    stadiums_missing: list[str] = field(default_factory=list)
    stadiums_gone: list[str] = field(default_factory=list)
    to_delete: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        """The report as text, one line per kind of change that happened."""
        parts = [
            ("Designs linked to the archive", self.linked),
            ("Designs added from the review", self.added),
            ("Designs left out in the review", self.left_out),
            ("New designs waiting in the queue", self.queued_new),
            ("Designs gone from the archive, waiting in the queue", self.queued_gone),
            ("Queue items closed (no longer in the archive)", self.closed_new),
            ("Drawings updated to the archive's current ones", self.refreshed),
            ("Drawings kept as our own (the archive's changed)", self.kept_ours),
            ("Logos linked to the archive", self.logos_linked),
            ("Logos added", self.logos_added),
            ("Logos updated to the archive's current ones", self.logos_refreshed),
            ("Logos gone from the archive", self.logos_gone),
            ("Stadiums linked to the archive", self.stadiums_linked),
            ("Stadiums updated from the archive", self.stadiums_updated),
            ("Stadiums' former names updated", self.stadium_names),
            ("Stadium details kept as our own", self.stadiums_kept),
            ("Stadiums only the archive has (add one on /moderate to use it)", self.stadiums_missing),
            ("Stadiums the archive no longer lists (kept as they are)", self.stadiums_gone),
            ("Teams skipped (not schools here, or left out for now)", self.skipped_teams),
        ]
        out = [f"{label} ({len(items)}): {', '.join(items)}" for label, items in parts if items]
        return out or ["Nothing to change."]


def export_url() -> str:
    """Where the archive's export is published."""
    return f"{image_base_url()}/{EXPORT_PATH}"


def fetch_export(url: str | None = None) -> dict[str, Any]:
    """Download the archive's export (with the engine's User-Agent: Cloudflare refuses Python's own) and check
    its version."""
    res = requests.get(url or export_url(), headers={"User-Agent": ENGINE_USER_AGENT}, timeout=30)
    res.raise_for_status()
    data = res.json()
    if data.get("version") != EXPORT_VERSION:
        raise ValueError(f"The archive's export is version {data.get('version')!r}; this reads {EXPORT_VERSION}")
    return data


def parse_designs(export: dict[str, Any]) -> list[ArchiveDesign]:
    """The export's helmet designs, each with its shells' prefixes."""
    return [
        ArchiveDesign(
            key=d["key"],
            team=d["team"],
            design=d["design"],
            year=int(d["year"]),
            color=d.get("colorway") or "",
            shells=tuple(
                ArchiveShell(s["shell"], s["left"]["prefix"], s["right"]["prefix"])
                for s in d.get("shells") or []
                if s.get("left") and s.get("right")
            ),
        )
        for d in export.get("helmet_designs") or []
    ]


def parse_logos(export: dict[str, Any]) -> list[ArchiveLogo]:
    """The export's logos."""
    return [
        ArchiveLogo(lg["key"], lg["team"], lg["role"], lg["program"], lg["treatment"], lg["prefix"])
        for lg in export.get("logos") or []
    ]


def load_reviewed(path: Path = REVIEWED) -> dict[str, dict[str, Any]]:
    """The owner's reviewed answers, by archive key: ``{years_worn, primary_years, finish, omit}``, the seasons as
    spans (``[{start, end}]``, an end of None: still worn)."""
    return json.loads(path.read_text()) if path.exists() else {}


def answer_seasons(answer: dict) -> tuple[int, int | None, str | None, str | None]:
    """A reviewed answer's seasons as stored: ``(year_first_worn, year_last_worn, years_worn, primary_years)``,
    the spans as JSON (None when one span says it, or there are none). Checked as the admin API checks them."""
    first, last, spans, dflt = checked_seasons(0, None, answer["years_worn"], answer.get("primary_years"))
    return first, last, json.dumps(spans) if spans else None, json.dumps(dflt) if dflt else None


def path_hash(path: str | None) -> str | None:
    """The 8-hex hash in a stored prefix (``engine/.../{hash}/`` or the archive's longer one), else None."""
    m = _HASH.search(path or "")
    return m.group(1) if m else None


def _fetch(cur, query: str, params: tuple = ()) -> list[tuple]:
    """Run *query* and return its rows."""
    cur.execute(query, params)
    return cur.fetchall()


def sync(
    conn, export: dict[str, Any], reviewed: dict[str, dict[str, Any]] | None = None, season: int = 0
) -> SyncReport:
    """Bring the engine's designs and logos in line with the archive's *export* on DB-API connection *conn*
    (in its current transaction; the caller commits, or rolls back for a dry run). *season* is the season the
    schools' cached logos are worked out for. Returns what changed; its ``to_delete`` are the engine's own
    copies replaced by the archive's, to delete once committed."""
    reviewed = reviewed or {}
    report = SyncReport()
    cur = conn.cursor()
    schools = {r[0] for r in _fetch(cur, "SELECT school FROM schools")} - SKIPPED_TEAMS
    designs = parse_designs(export)
    skipped = sorted({d.team for d in designs if d.team not in schools})
    report.skipped_teams = skipped
    in_export = {d.key for d in designs}

    queued: dict[tuple[str, str], list[tuple[int, str]]] = {}
    for sid, stype, status, key in _fetch(
        cur,
        "SELECT id, type::text, status::text, payload->>'archive_key' FROM submissions WHERE type::text IN (%s, %s)",
        (NEW, GONE),
    ):
        queued.setdefault((stype, key), []).append((sid, status))

    linked = {
        r[1]: r[0] for r in _fetch(cur, "SELECT id, archive_key FROM helmet_designs WHERE archive_key IS NOT NULL")
    }
    for d in designs:
        if d.team not in schools:
            continue
        design_id = linked.get(d.key) or _link_design(cur, d, reviewed.get(d.key), report)
        if design_id is not None:
            _refresh_shells(cur, design_id, d, report)
            continue
        if (NEW, d.key) in queued:
            for sid, status in queued[(NEW, d.key)]:
                if status == "pending":
                    cur.execute(
                        "UPDATE submissions SET payload = %s, school = %s WHERE id = %s",
                        (json.dumps(d.payload()), d.team, sid),
                    )
            continue
        answer = reviewed.get(d.key)
        if answer is None:
            _queue(cur, NEW, d.team, d.payload(), "pending", None)
            report.queued_new.append(d.key)
        elif answer.get("omit"):
            _queue(cur, NEW, d.team, d.payload(), "rejected", LEFT_OUT_NOTE)
            report.left_out.append(d.key)
        else:
            new_id = add_design(cur, d.team, d.key, d.color, d.shells, answer)
            _queue(cur, NEW, d.team, d.payload(), "approved", REVIEWED_NOTE, new_id)
            report.added.append(d.key)

    # A queued design the archive no longer lists can't be added: close it.
    for (stype, key), items in queued.items():
        if stype == NEW and key not in in_export:
            for sid, status in items:
                if status == "pending":
                    cur.execute(
                        "UPDATE submissions SET status = 'rejected', reviewed_at = NOW(), moderator_notes = %s,"
                        " updated_at = NOW() WHERE id = %s",
                        (DROPPED_NOTE, sid),
                    )
                    report.closed_new.append(key)

    # A linked design the archive dropped waits for a moderator: kept with our own copy, or removed.
    for key, design_id in sorted(linked.items()):
        if key in in_export or any(s == "pending" for _, s in queued.get((GONE, key), [])):
            continue
        row = _fetch(
            cur, "SELECT school, year_first_worn, year_last_worn FROM helmet_designs WHERE id = %s", (design_id,)
        )
        if not row:
            continue
        shells = _fetch(
            cur,
            "SELECT s.shell, s.image_left, s.image_right FROM helmet_design_shells s"
            " JOIN helmet_shells h ON h.shell = s.shell WHERE s.design_id = %s ORDER BY h.sort_order",
            (design_id,),
        )
        payload = {
            "archive_key": key,
            "helmet_design_id": design_id,
            "design": key.split("/", 1)[-1],
            "year_first_worn": row[0][1],
            "year_last_worn": row[0][2],
            "shells": [{"shell": s, "left": left, "right": right} for s, left, right in shells],
        }
        _queue(cur, GONE, row[0][0], payload, "pending", None)
        report.queued_gone.append(key)

    _sync_logos(cur, parse_logos(export), schools, report, season)
    return report


def _queue(cur, stype: str, school: str, payload: dict, status: str, notes: str | None, design_id=None) -> None:
    """Add a queue item (a submission with no user) of type *stype*."""
    reviewed = status != "pending"
    cur.execute(
        "INSERT INTO submissions (type, status, school, payload, moderator_notes, reviewed_at, helmet_design_id)"
        f" VALUES (%s, %s, %s, %s, %s, {'NOW()' if reviewed else 'NULL'}, %s)",
        (stype, status, school, json.dumps(payload), notes, design_id),
    )


def _link_design(cur, d: ArchiveDesign, answer: dict | None, report: SyncReport) -> int | None:
    """Link the engine's own design matching *d* (school, first season and color, and a drawing with one of the
    archive's hashes), applying the reviewed *answer* if there is one. Returns its id, or None."""
    rows = _fetch(
        cur,
        "SELECT d.id, array_remove(array_agg(s.image_left) || array_agg(s.image_right), NULL)"
        " FROM helmet_designs d LEFT JOIN helmet_design_shells s ON s.design_id = d.id"
        " WHERE d.archive_key IS NULL AND d.school = %s AND d.year_first_worn = %s AND lower(d.color) = lower(%s)"
        " GROUP BY d.id ORDER BY d.id",
        (d.team, d.year, d.color),
    )
    hashes = {path_hash(p) for s in d.shells for p in (s.left, s.right)}
    for design_id, paths in rows:
        if hashes & {path_hash(p) for p in paths or []}:
            cur.execute("UPDATE helmet_designs SET archive_key = %s WHERE id = %s", (d.key, design_id))
            if answer and not answer.get("omit"):
                cur.execute(
                    "UPDATE helmet_designs SET year_first_worn = %s, year_last_worn = %s, years_worn = %s,"
                    " primary_years = %s, finish = %s WHERE id = %s",
                    (*answer_seasons(answer), answer.get("finish") or None, design_id),
                )
            report.linked.append(d.key)
            return design_id
    return None


def add_design(cur, school: str, key: str, color: str, shells, answer: dict) -> int:
    """Add the archive's design *key* for *school* with the seasons worn, default seasons and finish in *answer*
    (a reviewed answer), and its *shells* (ArchiveShell, or the queue payload's ``{shell, left, right}`` dicts).
    Returns its id."""
    first, last, spans, dflt = answer_seasons(answer)
    cur.execute(
        "INSERT INTO helmet_designs (school, year_first_worn, year_last_worn, years_worn, primary_years, color, finish,"
        " archive_key) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
        (school, first, last, spans, dflt, color, answer.get("finish") or None, key),
    )
    design_id = cur.fetchone()[0]
    for s in shells:
        shell, left, right = (
            (s.shell, s.left, s.right) if isinstance(s, ArchiveShell) else (s["shell"], s["left"], s["right"])
        )
        cur.execute(
            "INSERT INTO helmet_design_shells (design_id, shell, image_left, image_right, archive_left, archive_right)"
            " VALUES (%s, %s, %s, %s, %s, %s)",
            (design_id, shell, left, right, left, right),
        )
    return design_id


def _shown(current: str | None, old_archive: str | None, new_archive: str) -> tuple[str, bool]:
    """The path a shell shows once the archive's drawing is *new_archive*, and whether it's still the archive's.
    It follows the archive unless a moderator replaced it with our own: a path that is neither the archive's old
    one nor (when first linked) an engine copy of the same drawing."""
    if current is None or current == old_archive or current == new_archive:
        return new_archive, True
    if old_archive is None and path_hash(current) == path_hash(new_archive):
        return new_archive, True  # the engine's copy of this very drawing, being linked
    return current, False


def _refresh_shells(cur, design_id: int, d: ArchiveDesign, report: SyncReport) -> None:
    """Point *design_id*'s shells at the archive's current drawings, keeping our own where a moderator put them."""
    have = {
        r[0]: r[1:]
        for r in _fetch(
            cur,
            "SELECT shell, image_left, image_right, archive_left, archive_right FROM helmet_design_shells"
            " WHERE design_id = %s",
            (design_id,),
        )
    }
    for s in d.shells:
        if s.shell not in have:
            cur.execute(
                "INSERT INTO helmet_design_shells (design_id, shell, image_left, image_right, archive_left,"
                " archive_right) VALUES (%s, %s, %s, %s, %s, %s)",
                (design_id, s.shell, s.left, s.right, s.left, s.right),
            )
            report.refreshed.append(f"{d.key} {s.shell}")
            continue
        image_left, image_right, archive_left, archive_right = have[s.shell]
        left, left_ours = _shown(image_left, archive_left, s.left)
        right, right_ours = _shown(image_right, archive_right, s.right)
        if (left, right, s.left, s.right) == (image_left, image_right, archive_left, archive_right):
            continue
        cur.execute(
            "UPDATE helmet_design_shells SET image_left = %s, image_right = %s, archive_left = %s, archive_right = %s"
            " WHERE design_id = %s AND shell = %s",
            (left, right, s.left, s.right, design_id, s.shell),
        )
        report.to_delete += [
            p for p, new in ((image_left, left), (image_right, right)) if p and p != new and p.startswith("engine/")
        ]
        if (left, right) != (image_left, image_right):
            report.refreshed.append(f"{d.key} {s.shell}")
        if not (left_ours and right_ours) and (archive_left, archive_right) != (s.left, s.right):
            report.kept_ours.append(f"{d.key} {s.shell}")


def _sync_logos(cur, logos: list[ArchiveLogo], schools: set[str], report: SyncReport, season: int) -> None:
    """Link, add and refresh the archive's logos, then refresh the schools' cached logos it touched."""
    rows = _fetch(
        cur,
        "SELECT id, school, logo_type, program, treatment, image_url, archive_key, archive_image FROM team_logos",
    )
    by_key = {r[6]: r for r in rows if r[6]}
    touched: set[tuple[str, str]] = set()
    in_export = {lg.key for lg in logos}
    for lg in logos:
        if lg.team not in schools or lg.logo_type not in ("primary", "secondary", "tertiary"):
            continue
        row = by_key.get(lg.key)
        if row is None:
            row = next(
                (
                    r
                    for r in rows
                    if not r[6]
                    and (r[1], r[2], r[3], r[4]) == (lg.team, lg.logo_type, lg.program, lg.treatment)
                    and path_hash(r[5]) == path_hash(lg.prefix)
                ),
                None,
            )
            if row is not None:
                cur.execute(
                    "UPDATE team_logos SET archive_key = %s, archive_image = %s, image_url = %s, updated_at = NOW()"
                    " WHERE id = %s",
                    (lg.key, lg.prefix, lg.prefix, row[0]),
                )
                if row[5] and row[5] != lg.prefix and row[5].startswith("engine/"):
                    report.to_delete.append(row[5])
                report.logos_linked.append(lg.key)
            else:
                cur.execute(
                    "INSERT INTO team_logos (school, logo_type, program, treatment, image_url, archive_key, archive_image)"
                    " VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    (lg.team, lg.logo_type, lg.program, lg.treatment, lg.prefix, lg.key, lg.prefix),
                )
                report.logos_added.append(lg.key)
            touched.add((lg.team, lg.logo_type))
            continue
        if row[7] == lg.prefix:
            continue
        image = lg.prefix if row[5] in (None, row[7]) else row[5]
        cur.execute(
            "UPDATE team_logos SET archive_image = %s, image_url = %s, updated_at = NOW() WHERE id = %s",
            (lg.prefix, image, row[0]),
        )
        report.logos_refreshed.append(lg.key)
        touched.add((lg.team, lg.logo_type))
    # A logo the archive dropped is reported once and unlinked: its image stops loading once the archive deletes
    # it (after 90 days), so a moderator uploads our own on /moderate.
    for key, row in sorted(by_key.items()):
        if key not in in_export:
            cur.execute("UPDATE team_logos SET archive_key = NULL, updated_at = NOW() WHERE id = %s", (row[0],))
            report.logos_gone.append(key)
    for school, logo_type in sorted(touched):
        refresh_logo_cache(cur, school, logo_type, season)


def refresh_logo_cache(cur, school: str, logo_type: str, season: int) -> None:
    """Write *school*'s site logo of *logo_type* for *season* into ``schools.logo_{type}``, as
    ``logo_helpers.sync_logo_cache`` does (athletics, standard; the primary row, then the newest)."""
    if logo_type not in ("primary", "secondary", "tertiary"):
        raise ValueError(logo_type)
    cur.execute(
        f"UPDATE schools SET logo_{logo_type} = COALESCE(("
        " SELECT image_url FROM team_logos WHERE school = %s AND logo_type = %s AND program = %s"
        " AND treatment = %s AND logo_covers_season(year_start, year_end, %s)"
        " ORDER BY is_primary DESC, year_start DESC NULLS LAST LIMIT 1), '') WHERE school = %s",
        (school, logo_type, SITE_LOGO_PROGRAM, SITE_LOGO_TREATMENT, season, school),
    )
