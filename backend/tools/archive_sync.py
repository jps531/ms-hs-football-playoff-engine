"""Bring the site's helmets, logos and stadium names in line with the uniform archive
(backend.helpers.uniform_archive and archive_stadiums), by hand.
The ``archive-sync`` Prefect deployment runs the same each morning. From the repository's root on the server:

    docker compose --env-file .env.local exec -T api python -m backend.tools.archive_sync --dry-run

``--dry-run`` lists what would change and changes nothing; without it the changes are committed and the
engine's own copies of drawings now taken from the archive are deleted. ``--export FILE`` reads a saved
helmet export instead of downloading it, and ``--stadiums FILE`` a saved stadium export; with ``--export`` alone,
the stadiums are left out. Exit status 0 when it worked.
"""

from __future__ import annotations

import argparse
import json
import sys

from backend.helpers.api_helpers import current_season
from backend.helpers.archive_stadiums import fetch_stadiums, sync_stadiums
from backend.helpers.database_helpers import get_database_connection
from backend.helpers.image_helpers import delete_r2
from backend.helpers.uniform_archive import SyncReport, export_url, fetch_export, load_reviewed, sync


def run(export: dict, stadiums: dict | None, dry_run: bool) -> SyncReport:
    """Sync with *export* and *stadiums* (None: leave them out): committed, and the replaced copies deleted, unless *dry_run* (rolled back)."""
    conn = get_database_connection()
    try:
        report = sync(conn, export, load_reviewed(), current_season())
        sync_stadiums(conn, stadiums, report)
        if dry_run:
            conn.rollback()
        else:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    if not dry_run:
        for path in report.to_delete:
            delete_r2(path)
    return report


def main(argv: list[str] | None = None) -> int:
    """Run the sync (or a dry run), printing what changed."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="list what would change; change nothing")
    parser.add_argument("--export", help="a saved export (JSON) to read instead of downloading it")
    parser.add_argument("--stadiums", help="a saved stadium export (JSON) to read instead of downloading it")
    args = parser.parse_args(argv)
    if args.export:
        with open(args.export) as f:
            export = json.load(f)
    else:
        print(f"Reading {export_url()}")
        export = fetch_export()
    stadiums = None
    if args.stadiums:
        with open(args.stadiums) as f:
            stadiums = json.load(f)
    elif not args.export:
        stadiums = fetch_stadiums()
        if stadiums is None:
            print("The archive hasn't published its stadiums yet: left out.")
    report = run(export, stadiums, args.dry_run)
    print("Dry run: nothing changed. It would make these changes:" if args.dry_run else "Done.")
    for line in report.lines():
        print(f"  {line}")
    if report.to_delete:
        if args.dry_run:
            print(f"  Would delete {len(report.to_delete)} of the engine's own copies, now the archive's.")
        else:
            print(
                f"  Asked R2 to delete {len(report.to_delete)} of the engine's own copies (any it refused are above)."
            )
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
