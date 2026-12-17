"""A helmet design is the school's default in some seasons (primary_years) and a secondary in the rest: the admin
API checks a design's seasons, and making it the default for some seasons takes exactly those seasons from the
school's other designs."""

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from backend.api.models.requests import CreateHelmetDesignRequest, PatchHelmetDesignRequest
from backend.api.routers import admin


class Rows:
    """An executed query's result: fetchone, or async iteration over *rows*."""

    def __init__(self, rows):
        self.rows = list(rows)

    async def fetchone(self):
        return self.rows[0] if self.rows else None

    def __aiter__(self):
        async def gen():
            for r in self.rows:
                yield r

        return gen()


class FakeConn:
    """Records each execute(sql, params); answers each with the first of *answers* whose text it contains."""

    def __init__(self, answers):
        self.calls: list[tuple[str, tuple]] = []
        self.answers = answers

    async def execute(self, q, params=()):
        q = " ".join(str(q).split())
        self.calls.append((q, params))
        if q == " ".join(admin._HELMET_SELECT.split()):
            return Rows([("detail",)])  # the design, read back
        for needle, rows in self.answers.items():
            if needle in q:
                return Rows(rows)
        return Rows([])

    def sql(self, needle):
        return [p for q, p in self.calls if needle in q]


def _run(conn, coro_fn):
    """Run an admin handler with *conn* as its database and no real lookups."""

    @asynccontextmanager
    async def get_conn():
        yield conn

    with (
        patch.object(admin, "get_conn", get_conn),
        patch.object(admin, "require_school_exists", AsyncMock()),
        patch.object(admin, "require_helmet_design_exists", AsyncMock()),
        patch.object(admin, "build_helmet_from_row", lambda row: row),
    ):
        return asyncio.run(coro_fn())


def _json(v):
    """A psycopg Json wrapper's value (or the value)."""
    return getattr(v, "obj", v)


# -------------------------------------------------------------------- checked_seasons


def test_one_span_is_stored_as_first_and_last_season():
    first, last, spans, dflt = admin.checked_seasons(
        2000, 2010, [{"start": 2017, "end": None}], [{"start": 2017, "end": 2017}]
    )
    assert (first, last, spans, dflt) == (2017, None, None, [{"start": 2017, "end": 2017}])


def test_several_spans_set_the_first_and_last_season():
    worn = [{"start": 2009, "end": 2013}, {"start": 2022, "end": 2026}]
    first, last, spans, dflt = admin.checked_seasons(
        1, None, worn, [{"start": 2010, "end": 2010}, {"start": 2024, "end": 2024}]
    )
    assert (first, last) == (2009, 2026) and spans == worn
    assert dflt == [{"start": 2010, "end": 2010}, {"start": 2024, "end": 2024}]
    assert admin.checked_seasons(2009, 2013, None, None) == (2009, 2013, None, None)


@pytest.mark.parametrize(
    ("first", "last", "worn", "dflt", "says"),
    [
        (2009, 2013, None, [{"start": 2014, "end": 2014}], "Default in has seasons it isn't worn"),
        (2009, None, [{"start": 2009, "end": 2013}, {"start": 2022, "end": 2026}], [{"start": 2015, "end": 2015}],
         "Default in has seasons it isn't worn"),
        (2009, 2013, None, [{"start": 2010, "end": None}], "Default in has seasons it isn't worn"),
        (2009, 2005, None, None, "The last season worn is before the first"),
        (2009, None, [{"start": 2022, "end": None}, {"start": 2023, "end": 2024}], None, "Seasons worn: Only the last"),
        (2009, None, [{"start": 2009, "end": 2015}, {"start": 2012, "end": 2016}], None, "Seasons worn: Spans must be"),
        (2009, None, None, [{"start": 2015, "end": 2010}], "Default in: 2015–2010 ends before it starts"),
    ],
)  # fmt: skip
def test_seasons_that_dont_make_sense_are_refused(first, last, worn, dflt, says):
    with pytest.raises(HTTPException) as e:
        admin.checked_seasons(first, last, worn, dflt)
    assert e.value.status_code == 422 and e.value.detail.startswith(says)


# -------------------------------------------------------------------- take_default_seasons


def test_making_a_design_the_default_takes_only_those_seasons_from_the_others():
    """Raleigh 2026 White is the default in 2026: 2025 Maroon keeps 2025; a design whose default seasons don't
    meet it is left alone; one wholly covered has none left."""
    conn = FakeConn({
        "SELECT school, primary_years": [("Raleigh", [{"start": 2026, "end": None}])],
        "SELECT id, primary_years": [(28, [{"start": 2025, "end": None}]), (31, [{"start": 2022, "end": 2024}]),
                                     (40, [{"start": 2027, "end": 2027}])],
    })  # fmt: skip
    asyncio.run(admin.take_default_seasons(conn, 27))
    updates = {p[1]: _json(p[0]) for p in conn.sql("UPDATE helmet_designs SET primary_years")}
    assert updates == {28: [{"start": 2025, "end": 2025}], 40: None}
    assert conn.sql("WHERE school = %s AND id != %s")[0] == ("Raleigh", 27)


def test_a_design_thats_never_the_default_takes_nothing():
    conn = FakeConn({"SELECT school, primary_years": [("Raleigh", None)]})
    asyncio.run(admin.take_default_seasons(conn, 27))
    assert not conn.sql("SELECT id, primary_years")


# -------------------------------------------------------------------- create and patch


def test_a_new_design_is_stored_with_its_seasons_then_takes_its_default_seasons():
    conn = FakeConn(
        {"RETURNING id": [(7,)], "SELECT school, primary_years": [("Raleigh", [{"start": 2025, "end": 2025}])]}
    )
    body = CreateHelmetDesignRequest(
        school="Raleigh",
        year_first_worn=2025,
        years_worn=[{"start": 2025, "end": None}],
        primary_years=[{"start": 2025, "end": 2025}],
    )
    _run(conn, lambda: admin.create_helmet_design(body))
    insert = conn.sql("INSERT INTO helmet_designs")[0]
    assert insert[1:4] == (2025, None, None)  # one span: first and last season only
    assert _json(insert[-1]) == [{"start": 2025, "end": 2025}]
    assert conn.sql("SELECT school, primary_years")[0] == (7,)


def test_a_new_design_with_impossible_seasons_isnt_stored():
    conn = FakeConn({})
    body = CreateHelmetDesignRequest(
        school="Raleigh", year_first_worn=2025, primary_years=[{"start": 2020, "end": 2020}]
    )
    with pytest.raises(HTTPException):
        _run(conn, lambda: admin.create_helmet_design(body))
    assert not conn.sql("INSERT INTO helmet_designs")


def test_a_patch_checks_the_seasons_over_whats_stored():
    """Only the default seasons sent: checked against the stored seasons worn, then taken from the others."""
    stored = [(2009, 2026, [{"start": 2009, "end": 2013}, {"start": 2022, "end": 2026}], None)]
    conn = FakeConn(
        {"SELECT year_first_worn, year_last_worn": stored, "SELECT school, primary_years": [("Raleigh", None)]}
    )
    _run(
        conn,
        lambda: admin.patch_helmet_design(3, PatchHelmetDesignRequest(primary_years=[{"start": 2024, "end": 2024}])),
    )
    update = next(q for q, _ in conn.calls if "SQL('UPDATE helmet_designs SET ')" in q)
    assert "Identifier('primary_years')" in update and "Identifier('years_worn')" in update
    assert conn.sql("SELECT school, primary_years")
    conn = FakeConn({"SELECT year_first_worn, year_last_worn": stored})
    with pytest.raises(HTTPException) as e:
        _run(
            conn,
            lambda: admin.patch_helmet_design(
                3, PatchHelmetDesignRequest(primary_years=[{"start": 2016, "end": 2016}])
            ),
        )
    assert e.value.detail == "Default in has seasons it isn't worn"


def test_a_first_or_last_season_alone_replaces_the_spans_and_other_fields_skip_the_check():
    stored = [(2009, 2026, [{"start": 2009, "end": 2013}, {"start": 2022, "end": 2026}], None)]
    conn = FakeConn(
        {"SELECT year_first_worn, year_last_worn": stored, "SELECT school, primary_years": [("Raleigh", None)]}
    )
    _run(conn, lambda: admin.patch_helmet_design(3, PatchHelmetDesignRequest(year_last_worn=2027)))
    update = next(p for q, p in conn.calls if "SQL('UPDATE helmet_designs SET ')" in q)
    assert 2009 in update and 2027 in update and None in update  # first, last, no spans
    conn = FakeConn({})
    _run(conn, lambda: admin.patch_helmet_design(3, PatchHelmetDesignRequest(notes="white shell")))
    assert not conn.sql("SELECT year_first_worn") and not conn.sql("SELECT school, primary_years")
