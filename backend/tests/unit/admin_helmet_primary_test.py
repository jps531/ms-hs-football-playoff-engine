"""A helmet design is primary for the seasons it covers: making one primary (or moving a primary
design's seasons) clears only the school's other primaries for those seasons."""

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import pytest

from backend.api.models.requests import CreateHelmetDesignRequest, PatchHelmetDesignRequest
from backend.api.routers import admin


class FakeConn:
    """Records each execute(sql, params); fetchone() answers with the queued rows in turn."""

    def __init__(self, rows):
        """Queue *rows* for fetchone()."""
        self.calls: list[tuple[str, tuple]] = []
        self._rows = list(rows)

    async def execute(self, sql, params=()):
        """Record the statement; return self, as psycopg's cursor chain does."""
        self.calls.append((str(sql), params))
        return self

    async def fetchone(self):
        """The next queued row."""
        return self._rows.pop(0)

    def ran_clear(self):
        """The params of each run of the overlapping-primary clear."""
        return [p for s, p in self.calls if s == admin.CLEAR_OVERLAPPING_PRIMARY_HELMETS]


def _run(conn, coro_fn):
    """Run an admin handler with *conn* as its database and no real lookups."""

    @asynccontextmanager
    async def get_conn():
        """Yield the fake connection."""
        yield conn

    with (
        patch.object(admin, "get_conn", get_conn),
        patch.object(admin, "require_school_exists", AsyncMock()),
        patch.object(admin, "require_helmet_design_exists", AsyncMock()),
        patch.object(admin, "build_helmet_from_row", lambda row: row),
    ):
        return asyncio.run(coro_fn())


@pytest.mark.parametrize("primary", [True, False])
def test_a_new_primary_clears_only_overlapping_primaries_after_its_insert(primary):
    """The clear runs after the insert (so it can read the new design's seasons), only for a primary."""
    conn = FakeConn([(7,), ("detail",)])
    body = CreateHelmetDesignRequest(school="Raleigh", year_first_worn=2025, is_primary=primary)
    _run(conn, lambda: admin.create_helmet_design(body))
    assert conn.ran_clear() == ([(7,)] if primary else [])
    assert "INSERT INTO helmet_designs" in conn.calls[0][0]
    assert not any("WHERE school = %s AND is_primary" in s for s, _ in conn.calls)  # no school-wide clear


@pytest.mark.parametrize(
    ("change", "clears"),
    [
        ({"is_primary": True}, True),
        ({"year_last_worn": 2026}, True),
        ({"year_first_worn": 2020}, True),
        ({"years_worn": [{"start": 2020, "end": 2021}]}, True),
        ({"notes": "white shell"}, False),
    ],
)
def test_a_patch_clears_overlaps_when_primary_or_seasons_change(change, clears):
    """The clear runs after the update when the primary flag or the seasons change (it does nothing
    unless the design is then primary), and not for other fields."""
    conn = FakeConn([("detail",)])
    _run(conn, lambda: admin.patch_helmet_design(3, PatchHelmetDesignRequest(**change)))
    assert conn.ran_clear() == ([(3,)] if clears else [])
    assert "UPDATE helmet_designs SET" in conn.calls[0][0]


def test_the_clear_keeps_other_seasons_and_schools():
    """The statement is scoped to the design's school, primaries other than it, and shared seasons."""
    q = admin.CLEAR_OVERLAPPING_PRIMARY_HELMETS
    assert "d.is_primary" in q and "o.school = d.school" in q and "o.id != d.id" in q
    assert q.count("helmet_covers_season") == 2
