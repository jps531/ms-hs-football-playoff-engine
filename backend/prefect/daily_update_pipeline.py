"""The morning update: pull the scores, then recalculate everything from them, all or nothing.

Pulling every school's AHSFHS page takes anywhere from a few minutes to about
an hour, so the recalculation starts when the pull finishes rather than at a
fixed time. Both run in one database transaction
(``database_helpers.shared_transaction``): the site keeps serving the last
numbers until the whole update is done, then switches to the new ones at
once. If any part fails, none of it is kept, so the site never shows new
scores with old odds, or half the regions updated. The share images are
drawn after the commit, from what the site then serves.

After the pull, AHSFHS's playoff games are checked against the bracket's
settled games (``playoff_check``). Any disagreement stops the update (none
of it is kept) and emails the owner.

Once committed, every game whose date has passed without a final score is
listed in the email of things to look at (``missing_scores``), and so is every
past game only one school's page lists (``schedule_conflicts``).

How long each step took is logged at the end, and is at the bottom of that email when there is one.
"""

from prefect import flow, get_run_logger
from prefect.states import Completed, State

from backend.helpers import attention
from backend.helpers.database_helpers import shared_transaction
from backend.helpers.missing_scores import note_missing_scores
from backend.helpers.run_lock import holds_update_lock
from backend.helpers.schedule_conflicts import note_schedule_conflicts
from backend.helpers.step_times import StepTimes
from backend.prefect.ahsfhs_schedule_pipeline import ahsfhs_schedule_data_flow
from backend.prefect.failure_alerts import alert_on_failure
from backend.prefect.playoff_pipeline import PlayoffBracketMismatch, check_playoff_games
from backend.prefect.region_scenarios_pipeline import region_scenarios_data_flow
from backend.prefect.share_assets_pipeline import write_share_assets
from backend.prefect.submission_digest_pipeline import send_alert
from backend.season import CURRENT_SEASON

PLAYOFF_ALERT = """The daily update didn't change anything: AHSFHS's playoff games disagree with the bracket's
settled games, so none of today's pull or recalculation was kept, and the site still shows
yesterday's numbers.

{problems}

Check the bracket and AHSFHS's pages. Correct whichever is wrong (a score or date override, or the
seeds), then run the daily-update deployment again.
"""


@flow(
    name="Daily Update Flow",
    on_failure=[
        alert_on_failure(
            "daily update",
            "None of it was kept (the update is all or nothing), so the site still shows the previous numbers.",
            already_emailed=(PlayoffBracketMismatch,),
        )
    ],
)
@holds_update_lock
def daily_update_flow(season: int | None = None) -> State:
    """Run the AHSFHS schedule pull, then the region scenarios update, as one transaction.

    A failure emails the owner (``failure_alerts``). A run that succeeds but noted things to look at
    (``attention``) emails those, once it's done.

    Once the transaction commits, the run is Completed, even if the share images then fail. Prefect
    would otherwise mark it Failed for their failed task run, and the failure email would say none
    of the update was kept.
    """
    attention.clear()
    working_season = season or CURRENT_SEASON  # not the calendar year: a season's updates run on past New Year
    times = StepTimes()
    with shared_transaction():
        with times.step("Pulling scores"):
            ahsfhs_schedule_data_flow(working_season)
        with times.step("Checking the playoff games"):
            problems = check_playoff_games(working_season)
        if problems:
            send_alert(
                f"Daily update stopped: {len(problems)} AHSFHS playoff game(s) disagree with the bracket",
                PLAYOFF_ALERT.format(problems="\n".join(f"- {p}" for p in problems)),
            )
            raise PlayoffBracketMismatch("; ".join(problems))
        with times.step("Working out the regions"):
            region_scenarios_data_flow(working_season, share_assets=False)
    # Past games still without a score, from what was committed. A failure here shouldn't fail the update.
    try:
        with times.step("Listing missing scores"):
            note_missing_scores(working_season)
    except Exception as e:
        get_run_logger().exception("Checking for missing scores failed; the daily update itself completed")
        attention.note(attention.MISSING_SCORES, f"Checking for them failed: {type(e).__name__}: {e}")
    # Past games only one school's page lists (a wrong opponent, or a game not played). Not fatal either.
    try:
        with times.step("Checking schedules"):
            note_schedule_conflicts(working_season)
    except Exception as e:
        get_run_logger().exception("Checking the schedules failed; the daily update itself completed")
        attention.note(attention.SCHEDULES_DISAGREE, f"Checking them failed: {type(e).__name__}: {e}")
    # Link previews, from the committed numbers. A failure here shouldn't fail the update.
    try:
        with times.step("Drawing share images"):
            write_share_assets(season)
    except Exception as e:
        get_run_logger().exception("Share assets failed; the daily update itself completed")
        attention.note(attention.SHARE_IMAGES, f"Drawing them failed: {type(e).__name__}: {e}")
    get_run_logger().info("Daily update steps: %s", times.line())
    if notes := attention.take():
        send_alert(*attention.render(notes, working_season, times.line()))
    return Completed(message="Committed")
