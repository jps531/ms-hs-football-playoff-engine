"""Stadium names from the uniform archive (jps531/uniform-database).

The archive publishes the stadiums the two sites share at ``archive/export/v1/venues.json``, beside its helmets
(``uniform_archive``): each one's permanent ``key``, name, city, state, coordinates, and the names it had before,
with their dates. ``sync_stadiums`` brings ``locations`` in line with it, in the same transaction as the helmets:

* **A venue here** (matched by name, present or former, and city) is linked: ``locations.archive_key`` is set.
  From then on it's found by its key, so a rename in the archive renames it here.
* **A linked venue's** name, city and coordinates follow the archive, except one changed here since: a value
  that isn't the last one taken from the archive (``archive_values``) is left alone, and listed. Overrides
  aren't touched, and win on read as before.
* **Its former names** (``location_names``) become the archive's; ``location_name_on()`` gives a game the name its
  stadium had that day.
* **A stadium we don't have** is listed, not added: a moderator adds it on /moderate (Venues), and the next sync
  links it. A linked one the archive no longer lists keeps what it has, and is listed.

What stays ours: the home team, which stadium hosts which game, and the high schools' own fields.
"""

from __future__ import annotations

import json
from typing import Any

import requests

from backend.helpers.image_helpers import ENGINE_USER_AGENT, image_base_url
from backend.helpers.uniform_archive import EXPORT_VERSION, SyncReport

STADIUMS_PATH = "archive/export/v1/venues.json"
FIELDS = ("name", "city", "latitude", "longitude")
# Coordinates are stored as REAL, about six figures: closer than this (a meter or so) is the same value.
SAME_SPOT = 0.00001


def fetch_stadiums(url: str | None = None) -> dict[str, Any] | None:
    """Download the archive's stadiums and check their version; None when the archive hasn't published any."""
    res = requests.get(
        url or f"{image_base_url()}/{STADIUMS_PATH}", headers={"User-Agent": ENGINE_USER_AGENT}, timeout=30
    )
    if res.status_code == 404:
        return None
    res.raise_for_status()
    data = res.json()
    if data.get("version") != EXPORT_VERSION:
        raise ValueError(f"The archive's stadiums are version {data.get('version')!r}; this reads {EXPORT_VERSION}")
    return data


def _values(stadium: dict[str, Any]) -> dict[str, Any]:
    """A stadium's values as ``locations`` stores them: its city with the state ("Hattiesburg, MS")."""
    return {
        "name": stadium["name"],
        "city": f"{stadium['city']}, {stadium['state']}",
        "latitude": stadium["latitude"],
        "longitude": stadium["longitude"],
    }


def _same(a: Any, b: Any) -> bool:
    """Whether two stored values are the same one, a coordinate within ``SAME_SPOT``."""
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) < SAME_SPOT
    return a == b


def sync_stadiums(conn, export: dict[str, Any] | None, report: SyncReport) -> None:
    """Bring ``locations`` in line with the archive's stadium *export* on DB-API connection *conn* (in its current
    transaction; the caller commits or rolls back), adding what changed to *report*. Without an export, nothing."""
    if export is None:
        return
    cur = conn.cursor()
    cur.execute(
        "SELECT id, archive_key, archive_values, home_team, name, city, latitude, longitude FROM locations ORDER BY id"
    )
    venues = [
        {"id": r[0], "key": r[1], "last": r[2], "home_team": r[3], **dict(zip(FIELDS, r[4:], strict=True))}
        for r in cur.fetchall()
    ]
    stadiums = {s["key"]: s for s in export.get("venues") or []}
    for key, stadium in sorted(stadiums.items()):
        new = _values(stadium)
        names = {stadium["name"], *(f["name"] for f in stadium["former_names"])}
        # A venue can have more than one row, one for each home team.
        rows = [
            v
            for v in venues
            if v["key"] == key or (v["key"] is None and v["name"] in names and v["city"] == new["city"])
        ]
        if not rows:
            report.stadiums_missing.append(f"{stadium['name']} ({new['city']})")
        for venue in rows:
            _update(cur, venue, key, new, venues, report)
            _former_names(cur, venue["id"], stadium, report)
    report.stadiums_gone += [v["name"] for v in venues if v["key"] and v["key"] not in stadiums]


def _update(cur, venue: dict, key: str, new: dict, venues: list[dict], report: SyncReport) -> None:
    """Link *venue* to *key* if it isn't, and give it the archive's *new* values except where ours was changed here."""
    linking = venue["key"] is None
    last = venue["last"] or {}
    kept = {} if linking else {f for f in FIELDS if not _same(venue[f], last.get(f)) and not _same(venue[f], new[f])}
    shown = {f: venue[f] if f in kept else new[f] for f in FIELDS}
    identity = (shown["name"], shown["city"], venue["home_team"])
    if any(v is not venue and (v["name"], v["city"], v["home_team"]) == identity for v in venues):
        # Two rows for one stadium, under its old name and its new one: a moderator merges them.
        report.stadiums_kept.append(f"{venue['name']} (venue {venue['id']}: another has the name {shown['name']})")
        return
    changed = [f for f in FIELDS if not _same(venue[f], shown[f])]
    if linking or changed or any(not _same(last.get(f), new[f]) for f in FIELDS):
        cur.execute(
            "UPDATE locations SET name = %s, city = %s, latitude = %s, longitude = %s, archive_key = %s,"
            " archive_values = %s WHERE id = %s",
            (*(shown[f] for f in FIELDS), key, json.dumps(new), venue["id"]),
        )
        report.stadiums_kept += [f"{venue['name']} {f}" for f in sorted(kept)]
    if linking:
        report.stadiums_linked.append(shown["name"])
    elif changed:
        old = f"{venue['name']} (now {shown['name']})" if "name" in changed else venue["name"]
        report.stadiums_updated.append(f"{old}: {', '.join(changed)}")
    venue.update(shown, key=key)


def _former_names(cur, location_id: int, stadium: dict, report: SyncReport) -> None:
    """Make venue *location_id*'s former names the archive's, if they aren't."""
    # A name with no last day would still be its name.
    new = sorted((f["name"], f["first"] or "", f["last"]) for f in stadium["former_names"] if f["last"])
    cur.execute("SELECT name, first_date, last_date FROM location_names WHERE location_id = %s", (location_id,))
    have = sorted((n, a.isoformat() if a else "", b.isoformat()) for n, a, b in cur.fetchall())
    if new == have:
        return
    cur.execute("DELETE FROM location_names WHERE location_id = %s", (location_id,))
    for name, first, last in new:
        cur.execute(
            "INSERT INTO location_names (location_id, name, first_date, last_date) VALUES (%s, %s, %s, %s)",
            (location_id, name, first or None, last),
        )
    report.stadium_names.append(f"{stadium['name']}: {', '.join(n for n, _, _ in new) or 'none'}")
