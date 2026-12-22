"""Unit tests for the uniform archive sync's command-line tool (backend.tools.archive_sync) and its Prefect flow's
alert (backend.prefect.archive_sync_pipeline)."""

import json

from backend.helpers.uniform_archive import SyncReport
from backend.prefect import archive_sync_pipeline as pipeline
from backend.tools import archive_sync


class FakeConn:
    """Counts commits, rollbacks and closes."""

    def __init__(self):
        self.done = []

    def commit(self):
        self.done.append("commit")

    def rollback(self):
        self.done.append("rollback")

    def close(self):
        self.done.append("close")


def _setup(monkeypatch, report):
    conn, deleted = FakeConn(), []
    monkeypatch.setattr(archive_sync, "get_database_connection", lambda: conn)
    monkeypatch.setattr(archive_sync, "sync", lambda c, export, reviewed, season: report)
    monkeypatch.setattr(archive_sync, "sync_stadiums", lambda c, export, r: r.stadiums_linked.append(export))
    monkeypatch.setattr(archive_sync, "delete_r2", deleted.append)
    return conn, deleted


def test_a_dry_run_rolls_back_and_deletes_nothing(monkeypatch, tmp_path, capsys):
    export = tmp_path / "export.json"
    export.write_text(json.dumps({"version": 1}))
    stadiums = tmp_path / "stadiums.json"
    stadiums.write_text(json.dumps("Renasant"))
    conn, deleted = _setup(monkeypatch, SyncReport(linked=["A/1"], to_delete=["engine/x/"]))
    assert archive_sync.main(["--dry-run", "--export", str(export), "--stadiums", str(stadiums)]) == 0
    assert conn.done == ["rollback", "close"] and deleted == []
    out = capsys.readouterr().out
    assert "Dry run: nothing changed" in out and "Designs linked to the archive (1): A/1" in out
    assert "Stadiums linked to the archive (1): Renasant" in out
    assert "Would delete 1 of the engine's own copies" in out


def test_a_run_commits_then_deletes_the_replaced_copies(monkeypatch, capsys):
    conn, deleted = _setup(monkeypatch, SyncReport(to_delete=["engine/x/"]))
    monkeypatch.setattr(archive_sync, "fetch_export", lambda: {"version": 1})
    monkeypatch.setattr(archive_sync, "fetch_stadiums", lambda: None)
    monkeypatch.setattr(archive_sync, "sync_stadiums", lambda c, export, r: None)
    assert archive_sync.main([]) == 0
    assert conn.done == ["commit", "close"] and deleted == ["engine/x/"]
    out = capsys.readouterr().out
    assert "Asked R2 to delete 1" in out and "hasn't published its stadiums yet" in out


def test_a_saved_helmet_export_alone_leaves_the_stadiums_out(monkeypatch, tmp_path):
    """With --export and no --stadiums, nothing is downloaded and the stadiums are left alone."""
    export, seen = tmp_path / "export.json", []
    export.write_text(json.dumps({"version": 1}))
    _setup(monkeypatch, SyncReport())
    monkeypatch.setattr(archive_sync, "sync_stadiums", lambda c, e, r: seen.append(e))
    assert archive_sync.main(["--dry-run", "--export", str(export)]) == 0
    assert seen == [None]


def test_a_failed_sync_rolls_back(monkeypatch):
    conn = FakeConn()
    monkeypatch.setattr(archive_sync, "get_database_connection", lambda: conn)

    def boom(*args):
        raise RuntimeError("no")

    monkeypatch.setattr(archive_sync, "sync", boom)
    try:
        archive_sync.run({}, None, dry_run=False)
    except RuntimeError:
        pass
    assert conn.done == ["rollback", "close"]


def test_the_owner_hears_the_day_something_is_dropped():
    assert pipeline.gone_alert(SyncReport(linked=["A/1"])) is None
    subject, text = pipeline.gone_alert(
        SyncReport(queued_gone=["Raleigh/2017 Maroon"], logos_gone=["Bay/Athletics Primary/standard"])
    )
    assert subject == "MSHSFB: 2 gone from the uniform archive"
    assert "  Raleigh/2017 Maroon" in text and "  Bay/Athletics Primary/standard" in text
    assert text.rstrip().endswith("/moderate")
