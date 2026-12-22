"""Unit tests for the uniform archive's stadiums (backend.helpers.archive_stadiums) against an in-memory stand-in
for the two tables they're kept in, and for the SQL that gives a game its stadium's name that day."""

import copy
import datetime as dt
import json
import re
from pathlib import Path

import pytest

from backend.helpers import archive_stadiums as st
from backend.helpers.uniform_archive import SyncReport

ROOT = Path(__file__).resolve().parents[3]
RENASANT = {
    "key": "renasant_stadium",
    "name": "Renasant Stadium",
    "city": "Hattiesburg",
    "state": "MS",
    "latitude": 31.328889,
    "longitude": -89.331389,
    "former_names": [{"name": "M. M. Roberts Stadium", "first": None, "last": "2025-12-31"}],
}
COLUMNS = ("archive_key", "archive_values", "home_team", "name", "city", "latitude", "longitude")


class FakeDB:
    """``locations`` and ``location_names``, as a connection and cursor that answer the sync's own queries."""

    def __init__(self, *venues):
        """Venues as ``(name, city, home_team)``, at Renasant's spot as REAL stores it."""
        self.venues = {
            i: dict(archive_key=None, archive_values=None, home_team=home, name=name, city=city,
                    latitude=31.32889, longitude=-89.33139)
            for i, (name, city, home) in enumerate(venues, 1)
        }  # fmt: skip
        self.names: dict[int, list] = {}
        self.rows: list = []
        self.writes = 0

    def cursor(self):
        """The connection is its own cursor."""
        return self

    def fetchall(self):
        """The last SELECT's rows."""
        return self.rows

    def execute(self, query, params=()):
        """Answer one of the sync's queries."""
        if query.startswith("SELECT id, archive_key"):
            self.rows = [(i, *(v[c] for c in COLUMNS)) for i, v in self.venues.items()]
        elif query.startswith("SELECT name, first_date"):
            self.rows = [
                (n, a and dt.date.fromisoformat(a), dt.date.fromisoformat(b))
                for n, a, b in self.names.get(params[0], [])
            ]
        else:
            self.writes += 1
            if query.startswith("UPDATE locations"):
                *values, key, last, location_id = params
                self.venues[location_id].update(
                    zip(st.FIELDS, values, strict=True), archive_key=key, archive_values=json.loads(last)
                )
            elif query.startswith("DELETE FROM location_names"):
                self.names[params[0]] = []
            elif query.startswith("INSERT INTO location_names"):
                self.names[params[0]].append(params[1:])
            else:
                raise AssertionError(query)


def _sync(db, *stadiums):
    """Sync *db* with an export of *stadiums*; returns the report."""
    report = SyncReport()
    st.sync_stadiums(db, {"version": 1, "venues": list(stadiums)}, report)
    return report


def _changed(**fields):
    """Renasant Stadium with *fields* changed."""
    return {**copy.deepcopy(RENASANT), **fields}


def test_a_venue_here_is_linked_once():
    """A venue with the archive's name and city is linked; a second sync writes nothing."""
    db = FakeDB(("Renasant Stadium", "Hattiesburg, MS", "Southern Miss"), ("Smith Field", "Raleigh, MS", "Raleigh"))
    report = _sync(db, RENASANT)
    assert report.stadiums_linked == ["Renasant Stadium"] and report.stadiums_kept == []
    assert db.venues[1]["archive_key"] == "renasant_stadium" and db.venues[2]["archive_key"] is None
    assert db.names == {1: [("M. M. Roberts Stadium", None, "2025-12-31")]}
    writes = db.writes
    db.venues[1].update(latitude=31.32889, longitude=-89.33139)  # as REAL gives them back
    assert _sync(db, RENASANT).lines() == ["Nothing to change."] and db.writes == writes


def test_a_venue_under_its_old_name_is_linked_and_renamed():
    """A venue still under a former name is found by it, and gets today's."""
    db = FakeDB(("M. M. Roberts Stadium", "Hattiesburg, MS", "Southern Miss"))
    assert _sync(db, RENASANT).stadiums_linked == ["Renasant Stadium"]
    assert db.venues[1]["name"] == "Renasant Stadium"


def test_the_same_name_in_another_city_is_another_stadium():
    """The city must match too; a stadium with no venue here is listed, not added."""
    db = FakeDB(("Renasant Stadium", "Tupelo, MS", None))
    assert _sync(db, RENASANT).stadiums_missing == ["Renasant Stadium (Hattiesburg, MS)"]
    assert db.writes == 0


def test_a_rename_in_the_archive_renames_it_here():
    """A linked venue is found by its key, so its new name and former names arrive."""
    db = FakeDB(("Renasant Stadium", "Hattiesburg, MS", "Southern Miss"))
    _sync(db, RENASANT)
    names = [*RENASANT["former_names"], {"name": "Renasant Stadium", "first": "2026-01-01", "last": "2030-06-30"}]
    report = _sync(db, _changed(name="Newer Stadium", former_names=names))
    assert report.stadiums_updated == ["Renasant Stadium (now Newer Stadium): name"]
    assert report.stadium_names == ["Newer Stadium: M. M. Roberts Stadium, Renasant Stadium"]
    assert db.venues[1]["name"] == "Newer Stadium" and len(db.names[1]) == 2


def test_a_value_changed_here_is_kept():
    """A moderator's name stays while the archive's other values still arrive."""
    db = FakeDB(("Renasant Stadium", "Hattiesburg, MS", "Southern Miss"))
    _sync(db, RENASANT)
    db.venues[1]["name"] = "The Rock"
    assert _sync(db, RENASANT).lines() == ["Nothing to change."]
    report = _sync(db, _changed(name="Newer Stadium", latitude=31.5))
    assert (db.venues[1]["name"], db.venues[1]["latitude"]) == ("The Rock", 31.5)
    assert report.stadiums_kept == ["The Rock name"] and report.stadiums_updated == ["The Rock: latitude"]


def test_every_row_of_a_stadium_is_linked():
    """A stadium two teams share has a row for each, and both are linked."""
    db = FakeDB(
        ("Renasant Stadium", "Hattiesburg, MS", "Southern Miss"), ("Renasant Stadium", "Hattiesburg, MS", "Oak Grove")
    )
    assert _sync(db, RENASANT).stadiums_linked == ["Renasant Stadium"] * 2


def test_a_rename_onto_another_row_is_left_for_a_moderator():
    """Two rows for one stadium, under its old and new names, are listed rather than made the same."""
    db = FakeDB(("M. M. Roberts Stadium", "Hattiesburg, MS", None), ("Renasant Stadium", "Hattiesburg, MS", None))
    report = _sync(db, RENASANT)
    assert db.venues[1]["name"] == "M. M. Roberts Stadium" and db.venues[1]["archive_key"] is None
    assert report.stadiums_kept == ["M. M. Roberts Stadium (venue 1: another has the name Renasant Stadium)"]


def test_a_stadium_the_archive_drops_is_listed_and_kept():
    """A linked stadium missing from the export keeps what it has."""
    db = FakeDB(("Renasant Stadium", "Hattiesburg, MS", "Southern Miss"))
    _sync(db, RENASANT)
    writes = db.writes
    assert _sync(db).stadiums_gone == ["Renasant Stadium"] and db.writes == writes


def test_no_export_changes_nothing():
    """Before the archive publishes its stadiums, the sync leaves them alone."""
    db = FakeDB(("Renasant Stadium", "Hattiesburg, MS", "Southern Miss"))
    st.sync_stadiums(db, None, SyncReport())
    assert db.writes == 0


class Response:
    """What requests.get returns, as far as fetch_stadiums reads it."""

    def __init__(self, status, data=None):
        self.status_code, self.data = status, data

    def raise_for_status(self):
        """Only a 404 is expected to fail here."""

    def json(self):
        """The body."""
        return self.data


def test_fetching(monkeypatch):
    """A missing export is None; another version is refused; the address and User-Agent are ours."""
    seen = {}
    answers = iter([Response(404), Response(200, {"version": 1}), Response(200, {"version": 2})])

    def get(url, headers, timeout):
        """Record the request and give the next answer."""
        seen.update(url=url, agent=headers["User-Agent"])
        return next(answers)

    monkeypatch.setattr(st.requests, "get", get)
    monkeypatch.setattr(st, "image_base_url", lambda: "https://images.example.com")
    assert st.fetch_stadiums() is None  # not published yet
    assert st.fetch_stadiums() == {"version": 1}
    assert seen == {"url": "https://images.example.com/archive/export/v1/venues.json", "agent": st.ENGINE_USER_AGENT}
    with pytest.raises(ValueError, match="version 2"):
        st.fetch_stadiums()


def test_init_sql_and_the_migration_agree():
    """A new database (init.sql) and an existing one (the migration) get the same table and functions."""
    block = re.compile(r"CREATE TABLE IF NOT EXISTS location_names.*?make_date\(p_season, 12, 1\)\);\n\$\$[^\n]*", re.S)
    init = block.search((ROOT / "sql/init.sql").read_text())
    migration = block.search((ROOT / "sql/migrations/0019_archive_stadiums.sql").read_text())
    assert init and migration and init.group() == migration.group()


def test_public_queries_give_the_name_on_the_day():
    """No public query of a game's venue reads the stadium's name now: each asks for the name on its day."""
    for path in ("backend/api/routers/games.py", "backend/api/routers/users.py", "backend/api/routers/meta.py"):
        text = (ROOT / path).read_text()
        assert "location_name_on(" in text and not re.search(r"\b(l|cvl)\.name\b", text), path
