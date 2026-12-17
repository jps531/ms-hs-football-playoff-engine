"""Unit tests for the moderator's side of the uniform archive: backend.helpers.archive_moderation, the moderation
queue's archive items (backend.api.routers.moderation) and "Use the archive's again" (backend.api.routers.admin)."""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from backend.api.models.requests import ModerationDecisionRequest
from backend.api.routers import admin, moderation
from backend.helpers import archive_moderation as am


class Rows:
    """An executed query's result: fetchone, fetchall, or async iteration over *rows*."""

    def __init__(self, rows):
        self.rows = list(rows)

    async def fetchone(self):
        return self.rows[0] if self.rows else None

    async def fetchall(self):
        return self.rows

    def __aiter__(self):
        async def gen():
            for r in self.rows:
                yield r

        return gen()


class FakeConn:
    """Records every query; answers each with the first of *answers* whose text it contains (else no rows)."""

    def __init__(self, answers=None):
        self.calls: list[tuple[str, tuple]] = []
        self.answers = answers or {}

    async def execute(self, sql, params=()):
        self.calls.append((" ".join(sql.split()), params))
        for needle, rows in self.answers.items():
            if needle in sql:
                return Rows(rows.pop(0) if rows and isinstance(rows[0], list) else rows)
        return Rows([])

    def sql(self, needle):
        """The calls whose SQL contains *needle*."""
        return [c for c in self.calls if needle in c[0]]


def run(coro):
    return asyncio.run(coro)


PAYLOAD = {
    "archive_key": "Taylorsville/2027 Gold",
    "design": "2027 Gold",
    "year": 2027,
    "color": "Gold",
    "shells": [{"shell": "speedflex", "left": "archive/l/aaaa1111/", "right": "archive/r/bbbb2222/"}],
}


# ------------------------------------------------------------------- helpers


def test_a_new_design_needs_its_seasons_worn():
    am.check_new_seasons([{"start": 2027, "end": None}])
    for missing in (None, []):
        with pytest.raises(HTTPException) as e:
            am.check_new_seasons(missing)
        assert e.value.status_code == 422 and e.value.detail == "Give the seasons it was worn"


def _j(v):
    """A psycopg Json wrapper's value (or the value)."""
    return getattr(v, "obj", v)


WORN = [{"start": 2027, "end": None}]


def test_a_new_design_is_added_with_its_seasons_and_shells_ends_the_last_in_its_color_and_takes_its_defaults():
    """The previous Gold design, still worn, ends in 2026 (its default seasons with it); an earlier one already
    ended, and a later one, are left alone; the new design's default seasons are taken from the others."""
    conn = FakeConn({
        "RETURNING id": [(91,)],
        "lower(color) = lower(%s)": [(80, 2024, None, None, [{"start": 2024, "end": None}]), (70, 2020, 2023, None, None),
                                     (95, 2028, None, None, None)],
        "SELECT school, primary_years": [("Taylorsville", [{"start": 2027, "end": None}])],
    })  # fmt: skip
    assert run(am.add_new_design(conn, "Taylorsville", PAYLOAD, WORN, WORN, "Gloss")) == 91
    insert = conn.sql("INSERT INTO helmet_designs")[0][1]
    assert insert[:3] == ("Taylorsville", 2027, None) and insert[3] is None  # one span: first and last only
    assert insert[4:6] == ("Gold", "Gloss") and _j(insert[6]) == WORN and insert[7] == "Taylorsville/2027 Gold"
    shell = conn.sql("INSERT INTO helmet_design_shells")[0][1]
    assert shell == (
        91,
        "speedflex",
        "archive/l/aaaa1111/",
        "archive/r/bbbb2222/",
        "archive/l/aaaa1111/",
        "archive/r/bbbb2222/",
    )
    ended = conn.sql("SET year_last_worn = %s, years_worn = %s, primary_years = %s")
    assert len(ended) == 1 and ended[0][1][0] == 2026 and ended[0][1][1] is None and ended[0][1][3] == 80
    assert _j(ended[0][1][2]) == [{"start": 2024, "end": 2026}]
    assert conn.sql("SELECT id, primary_years")  # its default seasons taken from the others


def test_a_new_design_never_the_default_takes_nothing_and_isnt_added_twice():
    conn = FakeConn({"RETURNING id": [(92,)], "SELECT school, primary_years": [("Taylorsville", None)]})
    run(
        am.add_new_design(
            conn, "Taylorsville", PAYLOAD, [{"start": 2009, "end": 2013}, {"start": 2027, "end": None}], None, ""
        )
    )
    insert = conn.sql("INSERT INTO helmet_designs")[0][1]
    assert insert[1:3] == (2009, None) and _j(insert[3]) == [{"start": 2009, "end": 2013}, {"start": 2027, "end": None}]
    assert insert[5] is None and insert[6] is None  # no finish, never the default
    assert not conn.sql("SELECT id, primary_years")
    with pytest.raises(HTTPException) as e:
        run(am.add_new_design(conn, "Taylorsville", PAYLOAD, WORN, [{"start": 2020, "end": 2020}], None))
    assert e.value.status_code == 422  # a default season it isn't worn
    taken = FakeConn({"WHERE archive_key = %s": [(7,)]})
    with pytest.raises(HTTPException) as e:
        run(am.add_new_design(taken, "Taylorsville", PAYLOAD, WORN, None, None))
    assert e.value.status_code == 409 and "helmet design 7" in e.value.detail


def test_keeping_a_dropped_design_copies_only_the_archives_drawings_and_unlinks_it():
    shells = [("speed", "archive/l1/", "engine/ours/r1/", "archive/l1/", "archive/r1/"),
              ("speedflex", "archive/l2/", "archive/r2/", "archive/l2/", "archive/r2/")]  # fmt: skip
    conn = FakeConn({"FROM helmet_design_shells WHERE design_id": shells})
    copied = []

    def copy(prefix, key_base):
        copied.append((prefix, key_base))
        return f"{key_base}/copy/"

    with patch.object(am, "copy_r2", copy):
        run(am.keep_with_own_copy(conn, 5))
    assert copied == [("archive/l1/", "engine/helmets/5/speed/left"), ("archive/l2/", "engine/helmets/5/speedflex/left"),
                      ("archive/r2/", "engine/helmets/5/speedflex/right")]  # fmt: skip
    updates = [c[1] for c in conn.sql("UPDATE helmet_design_shells")]
    assert updates[0] == ("engine/helmets/5/speed/left/copy/", "engine/ours/r1/", 5, "speed")
    assert conn.sql("SET archive_key = NULL")[0][1] == (5,)


def test_removing_a_dropped_design_returns_its_images():
    conn = FakeConn({"UNION ALL": [("archive/l/", "engine/r/"), ("engine/photo/", None)]})
    assert run(am.remove_design(conn, 5)) == ["archive/l/", "engine/r/", "engine/photo/"]
    assert conn.sql("DELETE FROM helmet_designs")[0][1] == (5,)


def test_using_the_archives_drawing_again_returns_ours_to_delete():
    conn = FakeConn({"SELECT image_left": [("archive/l/", "engine/ours/", "archive/l/", "archive/r/")]})
    assert run(am.use_archive_again(conn, 5, "speedflex")) == ["engine/ours/"]
    assert conn.sql("UPDATE helmet_design_shells")[0][1] == ("archive/l/", "archive/r/", 5, "speedflex")
    for row in ([], [("engine/a/", "engine/b/", None, None)]):
        with pytest.raises(HTTPException) as e:
            run(am.use_archive_again(FakeConn({"SELECT image_left": row}), 5, "speedflex"))
        assert e.value.status_code == 404


def test_engine_images_are_deleted_and_payloads_read():
    deleted = []
    with patch.object(am, "delete_r2", deleted.append):
        run(am.delete_engine_images(["engine/a/", "archive/b/"]))
    assert deleted == ["engine/a/", "archive/b/"]  # delete_r2 itself leaves the archive's alone
    assert (
        am.payload_json('{"a": 1}') == {"a": 1}
        and am.payload_json(None) == {}
        and am.payload_json({"b": 2}) == {"b": 2}
    )


# ------------------------------------------------------------------- the moderation queue


def _row(stype, payload, design_id=None, status="pending"):
    return (1, stype, status, "Taylorsville", datetime(2026, 12, 17), None, payload, None, design_id)


def _get_conn(conn):
    @asynccontextmanager
    async def get():
        yield conn

    return get


def _approve(stype, payload, body, exists=True):
    """Approve a pending *stype* item with *body*; returns (response, conn)."""
    answers = {"FROM submissions WHERE id": [_row(stype, payload)], "SELECT 1 FROM helmet_designs": [(1,)] if exists else [],
               "UPDATE submissions": [_row(stype, payload, 91, "approved")]}  # fmt: skip
    conn = FakeConn(answers)
    with patch.object(moderation, "get_conn", _get_conn(conn)):
        return run(moderation.approve_submission({"db_id": 1}, 1, body)), conn


def test_approving_a_new_archive_design_adds_it_with_the_moderators_details():
    with patch.object(moderation, "add_new_design", AsyncMock(return_value=91)) as add:
        out, conn = _approve("archive_helmet_new", PAYLOAD, ModerationDecisionRequest(years_worn=WORN, finish="Matte"))
    add.assert_awaited_once()
    assert add.await_args.args[1:] == ("Taylorsville", PAYLOAD, WORN, None, "Matte")
    assert conn.sql("UPDATE submissions")[0][1] == ("approved", None, 91, 1)
    assert out.status == "approved"


def test_a_new_archive_design_needs_its_seasons_worn():
    with pytest.raises(HTTPException) as e:
        _approve("archive_helmet_new", PAYLOAD, ModerationDecisionRequest())
    assert e.value.status_code == 422


def test_a_dropped_design_is_kept_or_removed_as_the_moderator_says():
    gone = {"archive_key": "Raleigh/2017 Maroon", "helmet_design_id": 33}
    with pytest.raises(HTTPException) as e:
        _approve("archive_helmet_gone", gone, ModerationDecisionRequest())
    assert e.value.status_code == 422
    with patch.object(moderation, "keep_with_own_copy", AsyncMock()) as keep:
        _approve("archive_helmet_gone", gone, ModerationDecisionRequest(keep=True))
    keep.assert_awaited_once()
    assert keep.await_args.args[1] == 33
    with (
        patch.object(moderation, "remove_design", AsyncMock(return_value=["engine/x/"])) as remove,
        patch.object(moderation, "delete_engine_images", AsyncMock()) as delete,
    ):
        _, conn = _approve("archive_helmet_gone", gone, ModerationDecisionRequest(keep=False))
    remove.assert_awaited_once()
    delete.assert_awaited_once_with(["engine/x/"])
    assert conn.sql("UPDATE submissions")[0][1][2] is None  # its design is gone
    with patch.object(moderation, "remove_design", AsyncMock()) as remove:
        _approve("archive_helmet_gone", gone, ModerationDecisionRequest(keep=False), exists=False)
    remove.assert_not_awaited()  # already deleted: nothing to do


def test_archive_queue_items_say_where_their_drawings_are(monkeypatch):
    monkeypatch.setenv("IMAGE_BASE_URL", "https://images.unisdatabase.com")
    row = (*_row("archive_helmet_new", PAYLOAD), False, None, None, None, None, None, None)
    assert moderation._row_to_queue_item(row).image_base == "https://images.unisdatabase.com"
    other = (*_row("feedback", {}), False, None, None, None, None, None, None)
    assert moderation._row_to_queue_item(other).image_base is None


# ------------------------------------------------------------------- the admin API


def test_use_the_archives_drawing_again_endpoint():
    conn = FakeConn()
    detail = tuple([33, "Raleigh", 2017, 2019, None, [], None, "Maroon", "Gloss", None, None, None, [], None, None,
                    datetime(2026, 1, 1), "Raleigh/2017 Maroon"])  # fmt: skip
    conn.answers = {"FROM helmet_designs WHERE id": [detail]}
    with (
        patch.object(admin, "get_conn", _get_conn(conn)),
        patch.object(admin, "require_helmet_design_exists", AsyncMock()),
        patch.object(admin, "use_archive_again", AsyncMock(return_value=["engine/ours/"])) as back,
        patch.object(admin, "delete_r2") as delete,
    ):
        out = run(admin.use_archive_shell(33, "speedflex"))
    back.assert_awaited_once()
    delete.assert_called_once_with("engine/ours/")
    assert out.archive_key == "Raleigh/2017 Maroon"
