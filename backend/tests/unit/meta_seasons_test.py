"""GET /seasons stops at the season the site treats as current (backend/season.py) unless asked for all."""

import asyncio
from unittest.mock import patch

from backend.api.routers import meta
from backend.season import CURRENT_SEASON
from backend.tests.unit.meta_logo_router_test import FakeConn, _fake_get_conn


def _seasons(every: bool) -> tuple[list[int], tuple]:
    """The seasons listed, and the query's parameters."""
    conn = FakeConn()
    conn.fetchall_rows = [(CURRENT_SEASON,), (CURRENT_SEASON - 1,)]
    with patch.object(meta, "get_conn", _fake_get_conn(conn)):
        rows = asyncio.run(meta.list_seasons(every=every))
    return [r.season for r in rows], conn.calls[0][1]


def test_readers_list_stops_at_the_current_season():
    """By default a later season's schedule doesn't change the first season listed."""
    seasons, params = _seasons(False)
    assert params == (False, CURRENT_SEASON)
    assert seasons == [CURRENT_SEASON, CURRENT_SEASON - 1]


def test_all_lists_later_seasons_too():
    """?all=true (the moderation page) turns the cap off."""
    _, params = _seasons(True)
    assert params[0] is True
