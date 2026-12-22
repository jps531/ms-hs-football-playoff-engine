"""Each morning: bring the site's helmets, logos and stadium names in line with the uniform archive.

Reads the archive's export and runs ``backend.helpers.uniform_archive.sync``: linked designs and logos get the
archive's current drawings (the archive deletes prefixes nothing references after 90 days), a design the archive
adds waits in the moderation queue for its details, and one it drops waits there too. A dropped design or logo is
also emailed to the owner (``send_alert``) the day it's found, since its drawings stop loading after 90 days; the
daily digest lists the queue's items until they're decided. Then ``backend.helpers.archive_stadiums.sync_stadiums``
updates the stadiums the two sites share.
"""

from __future__ import annotations

from prefect import flow, get_run_logger, task

from backend.helpers.api_helpers import current_season
from backend.helpers.archive_stadiums import fetch_stadiums, sync_stadiums
from backend.helpers.database_helpers import get_database_connection
from backend.helpers.image_helpers import delete_r2
from backend.helpers.uniform_archive import SyncReport, fetch_export, load_reviewed, sync
from backend.prefect.submission_digest_pipeline import SITE_URL, send_alert


@task(task_run_name="Sync with the uniform archive", retries=2, retry_delay_seconds=60)
def sync_with_archive() -> SyncReport:
    """Fetch the exports and sync with them in one transaction; delete the engine's replaced copies once committed."""
    export, stadiums = fetch_export(), fetch_stadiums()
    conn = get_database_connection()
    try:
        report = sync(conn, export, load_reviewed(), current_season())
        sync_stadiums(conn, stadiums, report)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    for path in report.to_delete:
        delete_r2(path)
    return report


def gone_alert(report: SyncReport) -> tuple[str, str] | None:
    """The owner's email about designs and logos the archive dropped today, or None when there are none."""
    if not report.queued_gone and not report.logos_gone:
        return None
    lines = ["The uniform archive no longer lists these. Their drawings stop loading once the archive deletes them,"]
    lines.append("about 90 days from now.")
    if report.queued_gone:
        lines += ["", "Helmet designs (keep each with our own copy, or remove it, in the queue):"]
        lines += [f"  {key}" for key in report.queued_gone]
    if report.logos_gone:
        lines += ["", "Logos (upload our own on the school's page):"]
        lines += [f"  {key}" for key in report.logos_gone]
    lines += ["", f"{SITE_URL.rstrip('/')}/moderate"]
    n = len(report.queued_gone) + len(report.logos_gone)
    return f"MSHSFB: {n} gone from the uniform archive", "\n".join(lines) + "\n"


@flow(name="Uniform archive sync", log_prints=True)
def archive_sync_flow() -> SyncReport:
    """Sync with the uniform archive, and email the owner what it dropped."""
    logger = get_run_logger()
    report = sync_with_archive()
    for line in report.lines():
        logger.info(line)
    alert = gone_alert(report)
    if alert:
        send_alert(*alert)
    return report
