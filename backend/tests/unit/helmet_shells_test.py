"""Unit tests for helmet shells: uploading a shell's drawing, removing a shell, and listing the shells.

Mocks get_conn and the Cloudinary upload, as images_router_test.py and admin_logo_router_test.py do.
"""

import asyncio
from contextlib import asynccontextmanager
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException, UploadFile

from backend.api.routers import admin, images, meta


class FakeConn:
    """Records every `execute(sql, params)` call. `fetchone_results` is a queue; `rows` backs `async for`."""

    def __init__(self, fetchone_results: list[tuple | None] | None = None, rows: list[tuple] | None = None):
        """Start with queued fetchone() results, rows to iterate, and no recorded calls."""
        self.calls: list[tuple[str, tuple]] = []
        self._fetchone_results = list(fetchone_results or [])
        self._rows = list(rows or [])

    async def execute(self, sql, params=()):
        """Record the call and return self, mimicking psycopg3's chained cursor."""
        self.calls.append((sql, params))
        return self

    async def fetchone(self):
        """Pop and return the next queued fetchone result."""
        return self._fetchone_results.pop(0)

    def __aiter__(self):
        """Iterate over the queued rows."""
        self._iter = iter(self._rows)
        return self

    async def __anext__(self):
        """Yield the next queued row."""
        try:
            return next(self._iter)
        except StopIteration:
            raise StopAsyncIteration


def _fake_get_conn(conn: FakeConn):
    """Build a `get_conn`-shaped async context manager that always yields *conn*."""

    @asynccontextmanager
    async def _get_conn():
        """Yield the fixed fake connection."""
        yield conn

    return _get_conn


_FILE = cast(UploadFile, object())


class TestUploadHelmetShellImage:
    """POST /images/helmets/{id}/{shell}/{view}."""

    @patch.object(images, "set_helmet_shell_image", new_callable=AsyncMock, return_value=None)
    @patch.object(images, "save_and_upload", new_callable=AsyncMock, return_value="helmets/left/Raleigh_2017_33_speed")
    def test_uploads_and_stores_the_view_of_the_shell(self, mock_upload, mock_set):
        """The file is uploaded for that shell and view, and stored on the design's shell row."""
        conn = FakeConn(fetchone_results=[("Raleigh", 2017)])
        with patch.object(images, "get_conn", _fake_get_conn(conn)):
            result = asyncio.run(images.upload_helmet_shell_image(33, "speed", "left", _FILE))
        upload = mock_upload.await_args.args[1]
        assert (upload.keywords["shell"], upload.keywords["image_type"], upload.keywords["helmet_id"]) == (
            "speed",
            "left",
            33,
        )
        mock_set.assert_awaited_once_with(conn, 33, "speed", "left", "helmets/left/Raleigh_2017_33_speed")
        assert result.path == "helmets/left/Raleigh_2017_33_speed"

    @patch.object(images, "save_and_upload", new_callable=AsyncMock)
    def test_missing_design_is_404_and_nothing_is_uploaded(self, mock_upload):
        """An unknown design id is a 404 before any upload."""
        conn = FakeConn(fetchone_results=[None])
        with patch.object(images, "get_conn", _fake_get_conn(conn)):
            with pytest.raises(HTTPException) as exc:
                asyncio.run(images.upload_helmet_shell_image(999, "speed", "left", _FILE))
        assert exc.value.status_code == 404
        mock_upload.assert_not_awaited()

    @patch.object(images, "set_helmet_photo", new_callable=AsyncMock, return_value=None)
    @patch.object(images, "save_and_upload", new_callable=AsyncMock, return_value="helmets/photo/Raleigh_2017_33")
    def test_photo_goes_to_the_design(self, mock_upload, mock_photo):
        """POST /images/helmets/{id}/photo still stores the design's photo."""
        conn = FakeConn(fetchone_results=[("Raleigh", 2017)])
        with patch.object(images, "get_conn", _fake_get_conn(conn)):
            asyncio.run(images.upload_helmet_image(33, "photo", _FILE))
        mock_photo.assert_awaited_once_with(conn, 33, "helmets/photo/Raleigh_2017_33")
        assert "shell" not in mock_upload.await_args.args[1].keywords


class TestDeleteHelmetDesignShell:
    """DELETE /admin/helmets/{id}/shells/{shell}."""

    @patch.object(admin, "require_helmet_design_exists", new_callable=AsyncMock)
    def test_removes_only_that_shell(self, _exists):
        """Only the (design, shell) row is deleted."""
        conn = FakeConn(fetchone_results=[(None, None)])
        with patch.object(admin, "get_conn", _fake_get_conn(conn)):
            asyncio.run(admin.delete_helmet_design_shell(33, "speed"))
        sql_text, params = conn.calls[0]
        assert "DELETE FROM helmet_design_shells WHERE design_id = %s AND shell = %s" in sql_text
        assert params == (33, "speed")

    @patch.object(admin, "require_helmet_design_exists", new_callable=AsyncMock)
    def test_a_shell_the_design_lacks_is_404(self, _exists):
        """Removing a shell the design doesn't have is a 404."""
        conn = FakeConn(fetchone_results=[None])
        with patch.object(admin, "get_conn", _fake_get_conn(conn)):
            with pytest.raises(HTTPException) as exc:
                asyncio.run(admin.delete_helmet_design_shell(33, "classic"))
        assert exc.value.status_code == 404


class TestImagesFollowTheirRows:
    """An image replaced or removed is deleted from R2 (the engine's only; delete_r2 checks)."""

    @patch.object(images, "delete_replaced", new_callable=MagicMock)
    @patch.object(
        images, "set_helmet_shell_image", new_callable=AsyncMock, return_value="engine/helmets/33/speed/left/aaaa1111/"
    )
    @patch.object(
        images, "save_and_upload", new_callable=AsyncMock, return_value="engine/helmets/33/speed/left/bbbb2222/"
    )
    def test_a_replaced_drawing_is_deleted(self, _upload, _set, mock_delete):
        """Uploading over a drawing deletes the one it replaced."""
        conn = FakeConn(fetchone_results=[(1,)])
        with patch.object(images, "get_conn", _fake_get_conn(conn)):
            asyncio.run(images.upload_helmet_shell_image(33, "speed", "left", _FILE))
        mock_delete.assert_called_once_with(
            "engine/helmets/33/speed/left/aaaa1111/", "engine/helmets/33/speed/left/bbbb2222/"
        )

    @patch.object(images, "delete_replaced", new_callable=MagicMock)
    @patch.object(images, "set_helmet_photo", new_callable=AsyncMock, return_value=None)
    @patch.object(images, "save_and_upload", new_callable=AsyncMock, return_value="engine/helmets/33/photo/bbbb2222/")
    def test_a_first_photo_replaces_nothing(self, _upload, _set, mock_delete):
        """A design's first photo had nothing before it."""
        conn = FakeConn(fetchone_results=[(1,)])
        with patch.object(images, "get_conn", _fake_get_conn(conn)):
            asyncio.run(images.upload_helmet_image(33, "photo", _FILE))
        mock_delete.assert_called_once_with(None, "engine/helmets/33/photo/bbbb2222/")

    @patch.object(admin, "delete_r2", new_callable=MagicMock)
    @patch.object(admin, "require_helmet_design_exists", new_callable=AsyncMock)
    def test_a_removed_shell_deletes_its_drawings(self, _exists, mock_delete):
        """Removing a shell deletes both of its drawings."""
        conn = FakeConn(fetchone_results=[("engine/helmets/33/speed/left/a/", "engine/helmets/33/speed/right/b/")])
        with patch.object(admin, "get_conn", _fake_get_conn(conn)):
            asyncio.run(admin.delete_helmet_design_shell(33, "speed"))
        assert [c.args[0] for c in mock_delete.call_args_list] == [
            "engine/helmets/33/speed/left/a/",
            "engine/helmets/33/speed/right/b/",
        ]

    @patch.object(admin, "delete_r2", new_callable=MagicMock)
    @patch.object(admin, "require_helmet_design_exists", new_callable=AsyncMock)
    def test_a_deleted_design_deletes_every_image(self, _exists, mock_delete):
        """Deleting a design deletes its shells' drawings and its photo, read before the row goes."""
        rows = [
            ("engine/helmets/33/speed/left/a/", "engine/helmets/33/speed/right/b/"),
            ("engine/helmets/33/photo/c/", None),
        ]
        conn = FakeConn(rows=rows)
        with patch.object(admin, "get_conn", _fake_get_conn(conn)):
            asyncio.run(admin.delete_helmet_design(33))
        assert "SELECT image_left, image_right FROM helmet_design_shells" in conn.calls[0][0]
        assert "DELETE FROM helmet_designs WHERE id = %s" in conn.calls[1][0]
        assert sorted(c.args[0] for c in mock_delete.call_args_list) == [
            "engine/helmets/33/photo/c/",
            "engine/helmets/33/speed/left/a/",
            "engine/helmets/33/speed/right/b/",
        ]


class TestListHelmetShells:
    """GET /helmet-shells."""

    def test_shells_oldest_first_with_their_high_school_seasons(self):
        """Each shell comes with the seasons the high-school rule shows it; shells the rule never picks have none."""
        rows = [
            ("leather", "Leather", None, None),
            ("classic", "Classic", None, 2008),
            ("speed", "Speed", 2009, 2018),
            ("speedflex", "Speedflex", 2019, None),
        ]
        conn = FakeConn(rows=rows)
        with patch.object(meta, "get_conn", _fake_get_conn(conn)):
            result = asyncio.run(meta.list_helmet_shells())
        assert [(s.shell, s.first_season, s.last_season) for s in result] == [
            ("leather", None, None),
            ("classic", None, 2008),
            ("speed", 2009, 2018),
            ("speedflex", 2019, None),
        ]
        sql_text = conn.calls[0][0]
        assert "r.level = 'high_school'" in sql_text
        assert "ORDER BY hs.sort_order" in sql_text


def test_shell_lists_agree_everywhere():
    """The shells, oldest first, match across the API's type, init.sql, the migration and /moderate's form."""
    import re
    import typing
    from pathlib import Path

    from backend.helpers.image_helpers import HelmetShell

    root = Path(__file__).resolve().parents[3]
    shells = list(typing.get_args(HelmetShell))
    for path in ("sql/init.sql", "sql/migrations/0012_helmet_shells.sql"):
        sql_text = (root / path).read_text(encoding="utf-8")
        seed = re.search(
            r"INSERT INTO helmet_shells \(shell, name, sort_order\) VALUES(.*?)ON CONFLICT", sql_text, re.S
        )
        assert seed is not None, path
        rows = re.findall(r"\('(\w+)', '[^']+', (\d+)\)", seed.group(1))
        assert [s for s, _ in sorted(rows, key=lambda r: int(r[1]))] == shells, path
    js = (root / "nginx/html/static/js/moderate-schools.js").read_text(encoding="utf-8")
    listed = re.search(r"HELMET_SHELLS = \[(.*?)\];", js, re.S)
    assert listed is not None
    assert re.findall(r'\["(\w+)",', listed.group(1)) == shells


def test_the_high_school_rule_matches_uniform_database():
    """Classic through 2008, Speed 2009-2018, Speedflex from 2019, in init.sql and the migration alike."""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    for path in ("sql/init.sql", "sql/migrations/0012_helmet_shells.sql"):
        sql_text = (root / path).read_text(encoding="utf-8")
        rules = re.search(r"INSERT INTO helmet_shell_rules .*? VALUES(.*?)ON CONFLICT", sql_text, re.S)
        assert rules is not None, path
        assert re.findall(r"\('high_school', '(\w+)', (\w+), (\w+)\)", rules.group(1)) == [
            ("classic", "NULL", "2008"),
            ("speed", "2009", "2018"),
            ("speedflex", "2019", "NULL"),
        ], path
