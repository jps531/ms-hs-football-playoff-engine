"""Unit tests for backend.tools.move_images_to_r2: what it finds, where each image goes, and how it updates."""

import json

from backend.tools import move_images_to_r2 as m


class FakeCursor:
    """Answers each SELECT from the rows given for its table; records every UPDATE."""

    def __init__(self, conn):
        """Share the connection's rows and write log."""
        self.conn = conn
        self._result: list[tuple] = []

    def __enter__(self):
        """Use as a context manager, as psycopg2's cursors are."""
        return self

    def __exit__(self, *exc):
        """Nothing to close."""
        return False

    def execute(self, sql, params=()):
        """Serve a SELECT's rows by the table it reads; record an UPDATE (failing it when asked)."""
        if sql.startswith("SELECT"):
            table = next(t for t in self.conn.rows if f"FROM {t} " in sql + " ")
            self._result = self.conn.rows[table]
        else:
            if self.conn.fail_update and self.conn.fail_update in sql:
                raise RuntimeError("update refused")
            self.conn.pending.append((sql, params))

    def fetchall(self):
        """The current SELECT's rows."""
        return self._result


class FakeConn:
    """A psycopg2-like connection over fixed rows: writes become visible on commit and vanish on rollback."""

    def __init__(self, rows, fail_update=None):
        """*rows* maps a table to its SELECT's rows."""
        self.rows = {
            "helmet_design_shells": [],
            "helmet_designs": [],
            "team_logos": [],
            "schools": [],
            "submissions": [],
            **rows,
        }
        self.fail_update = fail_update
        self.pending: list = []
        self.committed: list = []

    def cursor(self):
        """A fake cursor."""
        return FakeCursor(self)

    def commit(self):
        """Keep the pending writes."""
        self.committed += self.pending
        self.pending = []

    def rollback(self):
        """Drop the pending writes."""
        self.pending = []


ROWS = {
    "helmet_design_shells": [
        (33, "speedflex", "helmets/left/Raleigh_2017_33", "helmets/right/Raleigh_2017_33"),
        (36, "speed", "engine/helmets/36/speed/left/aaaa1111/", "helmets/right/Raleigh_2004_36"),
        (40, "classic", "engine/a/", "archive/b/"),
    ],
    "helmet_designs": [(33, "helmets/photo/Raleigh_2017_33"), (40, "https://example.com/p.jpg")],
    "team_logos": [(5, "logos/primary/Raleigh_5"), (6, "engine/logos/6/bbbb2222/")],
    "schools": [
        ("Raleigh", "logos/primary/Raleigh_5", "", "", {"logo_secondary": "logos/x/Raleigh_o", "mascot": "Lions"}),
        ("St. Andrew's", "logos/primary/StA_9", None, "", {}),
    ],
    "submissions": [
        (11, "logo", {"logo_type": "primary", "cloudinary_path": "logos/submissions/primary/Raleigh_11"}),
        (
            12,
            "helmet",
            {"image_paths": ["h/s/R_12_0", "engine/submissions/12/1/original.png"], "logo_image_path": "h/s/R_12_2"},
        ),
    ],
}


def _plan(rows=ROWS):
    """The plan for *rows*, as {(table, label): [(where, old, key_base, as_uploaded)]}."""
    conn = FakeConn(rows)
    with conn.cursor() as cur:
        return {
            (r.table, r.label): [(i.where, i.old, i.key_base, i.as_uploaded) for i in r.images] for r in m.plan(cur)
        }


def test_only_cloudinary_paths_need_moving():
    """Empty values, R2 paths and full URLs stay; a bare path moves."""
    assert m.needs_moving("helmets/left/Raleigh_2017_33")
    for value in ("", None, "engine/logos/1/a/", "archive/x/", "https://example.com/a.png", 5):
        assert not m.needs_moving(value)


def test_slug_follows_the_archives_rule():
    """Lowercase, apostrophes and periods dropped, spaces to underscores, anything else dropped."""
    assert m.slug("St. Andrew's") == "st_andrews"
    assert m.slug("Texas A&M") == "texas_am"
    assert m.slug("Co-Lin") == "colin"


def test_the_plan_finds_every_cloudinary_image_and_where_it_goes():
    """Each table's Cloudinary images, with their keys; R2 paths and URLs are left out."""
    plan = _plan()
    assert plan[("helmet_design_shells", "design 33 speedflex")] == [
        ("left drawing", "helmets/left/Raleigh_2017_33", "engine/helmets/33/speedflex/left", False),
        ("right drawing", "helmets/right/Raleigh_2017_33", "engine/helmets/33/speedflex/right", False),
    ]
    assert plan[("helmet_design_shells", "design 36 speed")] == [
        ("right drawing", "helmets/right/Raleigh_2004_36", "engine/helmets/36/speed/right", False)
    ]
    assert ("helmet_design_shells", "design 40 classic") not in plan
    assert plan[("helmet_designs", "design 33")] == [
        ("photo", "helmets/photo/Raleigh_2017_33", "engine/helmets/33/photo", False)
    ]
    assert ("helmet_designs", "design 40") not in plan
    assert plan[("team_logos", "logo 5")] == [("image", "logos/primary/Raleigh_5", "engine/logos/5", False)]
    assert ("team_logos", "logo 6") not in plan
    assert plan[("schools", "Raleigh")] == [
        ("logo_primary", "logos/primary/Raleigh_5", "engine/schools/raleigh/logo_primary", False),
        ("override logo_secondary", "logos/x/Raleigh_o", "engine/schools/raleigh/override_logo_secondary", False),
    ]
    assert plan[("schools", "St. Andrew's")] == [
        ("logo_primary", "logos/primary/StA_9", "engine/schools/st_andrews/logo_primary", False)
    ]
    assert plan[("submissions", "submission 11")] == [
        ("cloudinary_path", "logos/submissions/primary/Raleigh_11", "engine/submissions/11/0", True)
    ]
    assert plan[("submissions", "submission 12")] == [
        ("image_paths[0]", "h/s/R_12_0", "engine/submissions/12/0", True),
        ("logo_image_path", "h/s/R_12_2", "engine/submissions/12/2", True),
    ]


def test_a_dry_run_changes_and_downloads_nothing():
    """--dry-run lists the images by table and never fetches, stores or writes."""
    conn, lines = FakeConn(ROWS), []

    def boom(*_):
        """No download or store in a dry run."""
        raise AssertionError("touched")

    assert m.run(conn, dry_run=True, fetch=boom, put=boom, out=lines.append) == 0
    assert conn.committed == []
    assert lines[0] == "11 images to move (10 different), in 8 rows:"
    assert "  submissions: 3" in lines and "  schools: 3" in lines
    assert lines[-1] == "Dry run: nothing changed."


def _run(rows=ROWS, fail_fetch=(), fail_update=None):
    """Run for real over *rows* with stand-ins for the download and the store; return (failed, conn, fetched)."""
    conn, fetched = FakeConn(rows, fail_update=fail_update), []

    def fetch(path):
        """A pretend download, failing for *fail_fetch*."""
        fetched.append(path)
        if path in fail_fetch:
            raise OSError("404")
        return b"image"

    def put(image, contents):
        """A pretend store: the new path names the key base."""
        return f"{image.key_base}/original.jpg" if image.as_uploaded else f"{image.key_base}/hash0000/"

    failed = m.run(conn, dry_run=False, fetch=fetch, put=put, out=lambda _: None)
    return failed, conn, fetched


def test_each_row_gets_its_new_paths_and_a_shared_path_moves_once():
    """Every row is updated with its new paths; the school's cached logo reuses its logo row's, downloaded once."""
    failed, conn, fetched = _run()
    assert failed == 0
    assert fetched.count("logos/primary/Raleigh_5") == 1
    writes = {sql.split()[1]: [] for sql, _ in conn.committed}
    for sql, params in conn.committed:
        writes[sql.split()[1]].append(params)
    assert writes["helmet_design_shells"] == [
        ("engine/helmets/33/speedflex/left/hash0000/", "engine/helmets/33/speedflex/right/hash0000/", 33, "speedflex"),
        ("engine/helmets/36/speed/left/aaaa1111/", "engine/helmets/36/speed/right/hash0000/", 36, "speed"),
    ]
    assert writes["helmet_designs"] == [("engine/helmets/33/photo/hash0000/", 33)]
    assert writes["team_logos"] == [("engine/logos/5/hash0000/", 5)]
    raleigh, st_andrews = writes["schools"]
    assert raleigh[:3] == ("engine/logos/5/hash0000/", "", "")  # the logo row's path, not a second copy
    assert json.loads(raleigh[3]) == {
        "logo_secondary": "engine/schools/raleigh/override_logo_secondary/hash0000/",
        "mascot": "Lions",
    }
    assert st_andrews[0] == "engine/schools/st_andrews/logo_primary/hash0000/"
    sub11, sub12 = writes["submissions"]
    assert json.loads(sub11[0])["cloudinary_path"] == "engine/submissions/11/0/original.jpg"
    assert json.loads(sub12[0]) == {
        "image_paths": ["engine/submissions/12/0/original.jpg", "engine/submissions/12/1/original.png"],
        "logo_image_path": "engine/submissions/12/2/original.jpg",
    }


def test_a_row_that_fails_is_left_as_it_was_and_the_rest_go_on():
    """A failed download or update rolls back only that row and counts it; the others are still moved."""
    failed, conn, _ = _run(fail_fetch={"h/s/R_12_2"}, fail_update="UPDATE helmet_designs")
    assert failed == 2
    tables = [sql.split()[1] for sql, _ in conn.committed]
    assert "helmet_designs" not in tables
    assert [p for sql, p in conn.committed if sql.startswith("UPDATE submissions")] == [
        (json.dumps({"logo_type": "primary", "cloudinary_path": "engine/submissions/11/0/original.jpg"}), 11)
    ]
    assert tables.count("helmet_design_shells") == 2


def test_main_runs_and_reports_failure_in_its_exit_status(monkeypatch):
    """main opens a connection, runs, closes it, and exits 1 when a row couldn't be moved."""
    closed = []

    class Conn(FakeConn):
        """A FakeConn that notes being closed."""

        def close(self):
            """Note the close."""
            closed.append(True)

    monkeypatch.setattr(m, "get_database_connection", lambda: Conn({}))
    assert m.main(["--dry-run"]) == 0
    monkeypatch.setattr(m, "run", lambda conn, dry_run: 1)
    assert m.main([]) == 1
    assert closed == [True, True]


def test_download_asks_cloudinary_as_the_engine(monkeypatch):
    """download fetches the path's Cloudinary URL with the engine's User-Agent and fails on an HTTP error."""
    monkeypatch.setenv("CLOUDINARY_BASE_URL", "https://res.cloudinary.com/demo/image/upload")
    seen = {}

    class Res:
        """A 200 response."""

        content = b"bytes"

        def raise_for_status(self):
            """Fine."""

    def get(url, timeout, headers):
        """Record the request."""
        seen.update(url=url, ua=headers["User-Agent"])
        return Res()

    monkeypatch.setattr(m.requests, "get", get)
    assert m.download("helmets/left/Raleigh_2017_33") == b"bytes"
    assert seen == {
        "url": "https://res.cloudinary.com/demo/image/upload/helmets/left/Raleigh_2017_33",
        "ua": "mshsfootball-engine (+https://mshsfootball.com)",
    }


def test_store_makes_sizes_or_keeps_a_submission_as_uploaded(monkeypatch, tmp_path):
    """A drawing goes through store_image; a submission's image through store_original, with its real
    extension; anything that isn't an image is refused (422) before anything is stored."""
    import io

    import pytest
    from fastapi import HTTPException
    from PIL import Image as PILImage

    calls = []
    monkeypatch.setattr(m, "store_image", lambda path, base: calls.append(("sizes", path[-4:], base)) or f"{base}/h/")
    monkeypatch.setattr(
        m, "store_original", lambda path, base: calls.append(("as is", path[-4:], base)) or f"{base}/original.jpg"
    )
    buf = io.BytesIO()
    PILImage.new("RGB", (8, 8)).save(buf, format="JPEG")
    assert m.store(m.Image("photo", "old", "engine/helmets/1/photo"), buf.getvalue()) == "engine/helmets/1/photo/h/"
    assert m.store(m.Image("x", "old", "engine/submissions/2/0", as_uploaded=True), buf.getvalue()) == (
        "engine/submissions/2/0/original.jpg"
    )
    assert calls == [("sizes", ".jpg", "engine/helmets/1/photo"), ("as is", ".jpg", "engine/submissions/2/0")]
    with pytest.raises(HTTPException) as exc:
        m.store(m.Image("x", "old", "engine/logos/3"), b"<html>")
    assert exc.value.status_code == 422
    assert len(calls) == 2
