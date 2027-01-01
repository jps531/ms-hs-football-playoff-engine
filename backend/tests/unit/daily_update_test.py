"""The morning update's order, and the Friday-night AHSFHS score probe's sampling and counts."""

import logging
import re
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

import backend.prefect.ahsfhs_score_probe_pipeline as probe
import backend.prefect.daily_update_pipeline as daily
from backend.helpers.data_classes import Game, School

CENTRAL = ZoneInfo("America/Chicago")
FRIDAY = date(2026, 10, 23)


def _daily(monkeypatch, pull=None, recalc=None, problems=()):
    """Run the daily update with its steps and its transaction recorded in order; return the record."""
    from contextlib import contextmanager

    calls = []

    @contextmanager
    def transaction():
        calls.append("begin")
        try:
            yield
        except BaseException:
            calls.append("rollback")
            raise
        calls.append("commit")

    monkeypatch.setattr(daily, "shared_transaction", transaction)
    monkeypatch.setattr(daily, "ahsfhs_schedule_data_flow", pull or (lambda season: calls.append(("pull", season))))
    monkeypatch.setattr(
        daily,
        "region_scenarios_data_flow",
        recalc or (lambda season, share_assets: calls.append(("recalc", season, share_assets))),
    )
    monkeypatch.setattr(daily, "note_missing_scores", lambda season: calls.append(("missing", season)) or 0)
    monkeypatch.setattr(daily, "note_schedule_conflicts", lambda season: calls.append(("schedules", season)) or 0)
    monkeypatch.setattr(daily, "write_share_assets", lambda season: calls.append(("images", season)))
    monkeypatch.setattr(daily, "check_playoff_games", lambda season: calls.append(("check", season)) or problems)
    monkeypatch.setattr(daily, "send_alert", lambda subject, text: calls.append(("alert", subject, text)))
    monkeypatch.setattr(daily, "get_run_logger", lambda: logging.getLogger("test"))
    return calls


def test_things_to_look_at_are_emailed_once_the_update_is_done(monkeypatch):
    """A step's notes go out in one email after the commit and the images; a clean day sends nothing."""
    from backend.helpers import attention

    def pull(season):
        calls.append(("pull", season))
        attention.note(attention.SKIPPED_SCHOOLS, "Aberdeen")

    calls = _daily(monkeypatch, pull=pull)
    attention.note(attention.SKIPPED_SCHOOLS, "left over from an earlier run")  # cleared at the start
    daily.daily_update_flow.fn(2026)
    assert calls[:-1] == [
        "begin",
        ("pull", 2026),
        ("check", 2026),
        ("recalc", 2026, False),
        "commit",
        ("missing", 2026),
        ("schedules", 2026),
        ("images", 2026),
    ]
    _, subject, text = calls[-1]
    assert subject == "Daily update done, 1 thing to look at"
    assert "- Aberdeen" in text and "left over" not in text
    # It ends with how long each step took.
    steps = text.rsplit("How long each step took: ", 1)[1]
    assert re.fullmatch(
        r"Pulling scores \S+ · Checking the playoff games \S+ · Working out the regions \S+ · "
        r"Listing missing scores \S+ · Checking schedules \S+ · Drawing share images \S+ · total \S+\n",
        steps.replace("under 1s", "0s"),
    )

    calls = _daily(monkeypatch)
    daily.daily_update_flow.fn(2026)
    assert not any(isinstance(c, tuple) and c[0] == "alert" for c in calls)


def test_past_games_without_a_score_are_among_the_things_to_look_at(monkeypatch):
    """Checked after the commit; listed first in the email. A failed check is noted, not fatal."""
    from backend.helpers import attention

    calls = _daily(monkeypatch)

    def missing(season):
        attention.note(attention.MISSING_SCORES, "Fri, Sep 4: Christian Collegiate Academy vs Resurrection")
        return 1

    monkeypatch.setattr(daily, "note_missing_scores", missing)
    daily.daily_update_flow.fn(2026)
    _, subject, text = calls[-1]
    assert subject == "Daily update done, 1 thing to look at"
    assert "Past games without a final score (1)" in text
    assert "- Fri, Sep 4: Christian Collegiate Academy vs Resurrection" in text

    calls = _daily(monkeypatch)

    def broken(season):
        raise ConnectionError("db went away")

    monkeypatch.setattr(daily, "note_missing_scores", broken)
    monkeypatch.setattr(daily, "get_run_logger", lambda: logging.getLogger("test"))
    daily.daily_update_flow.fn(2026)
    assert ("images", 2026) in calls  # the rest of the update carried on
    assert "Checking for them failed: ConnectionError: db went away" in calls[-1][2]


def test_failed_share_images_are_among_the_things_to_look_at(monkeypatch):
    calls = _daily(monkeypatch)

    def images(season):
        raise OSError("disk full")

    monkeypatch.setattr(daily, "write_share_assets", images)
    monkeypatch.setattr(daily, "get_run_logger", lambda: logging.getLogger("test"))
    daily.daily_update_flow.fn(2026)
    _, subject, text = calls[-1]
    assert "Share images (1)" in text and "Drawing them failed: OSError: disk full" in text


def test_a_committed_update_is_completed_though_its_share_images_failed(monkeypatch):
    """A real run: the images' failed task run doesn't make Prefect fail it, so no failure email.

    Prefect would otherwise take the run's state from its task runs, and the failure email would
    say none of the update was kept.
    """
    from prefect import task
    from prefect.testing.utilities import prefect_test_harness

    calls = _daily(monkeypatch)

    @task
    def images(season):
        """The share images' task, failing."""
        raise OSError("disk full")

    monkeypatch.setattr(daily, "write_share_assets", images)
    hook_calls = []
    monkeypatch.setattr(daily.daily_update_flow, "on_failure", [lambda *a: hook_calls.append(a)])
    with prefect_test_harness():
        state = daily.daily_update_flow(2026, return_state=True)
    assert state.is_completed() and not hook_calls
    assert "commit" in calls and calls[-1][1] == "Daily update done, 1 thing to look at"


def test_a_failed_update_emails_its_failure_but_not_its_notes(monkeypatch):
    """The notes of a run that's rolled back are moot: the failure email (the flow's hook) covers it."""
    from backend.helpers import attention

    def pull(season):
        attention.note(attention.SKIPPED_SCHOOLS, "Aberdeen")
        raise RuntimeError("database went away")

    calls = _daily(monkeypatch, pull=pull)
    with pytest.raises(RuntimeError):
        daily.daily_update_flow.fn(2026)
    assert not any(isinstance(c, tuple) and c[0] == "alert" for c in calls)
    assert len(daily.daily_update_flow.on_failure) == 1


def test_the_scheduled_updates_email_their_failures():
    from backend.prefect.playoff_pipeline import playoff_bracket_update
    from backend.prefect.recompute_pipeline import recompute_after_corrections

    for f in (daily.daily_update_flow, recompute_after_corrections, playoff_bracket_update):
        assert [h.__name__ for h in f.on_failure] == ["hook"], f.name


def test_the_pull_and_the_recalculation_are_one_transaction_and_images_follow_the_commit(monkeypatch):
    """The recalculation starts once the pull is done; the share images are drawn after the commit."""
    calls = _daily(monkeypatch)
    daily.daily_update_flow.fn(2026)
    assert calls == [
        "begin",
        ("pull", 2026),
        ("check", 2026),
        ("recalc", 2026, False),
        "commit",
        ("missing", 2026),
        ("schedules", 2026),
        ("images", 2026),
    ]


@pytest.mark.parametrize("failing", ["pull", "recalc"])
def test_a_failure_anywhere_keeps_none_of_the_update(monkeypatch, failing):
    """A failed pull recalculates nothing; a failed recalculation drops the pulled scores too."""

    def fail(*args, **kwargs):
        """A step that fails partway."""
        raise RuntimeError(f"{failing} failed")

    calls = _daily(monkeypatch, **{failing: fail})
    with pytest.raises(RuntimeError):
        daily.daily_update_flow.fn(2026)
    assert calls[0] == "begin" and calls[-1] == "rollback"
    assert "commit" not in calls and ("images", 2026) not in calls and ("missing", 2026) not in calls


def test_only_the_daily_update_is_scheduled_each_morning():
    """Its two halves keep deployments for manual runs but no schedule of their own."""
    flows = (Path(__file__).resolve().parents[2] / "prefect" / "flows.py").read_text()
    assert flows.count('CronSchedule(cron=f"0 {DAILY_UPDATE_HOUR} * * *"') == 1
    assert "DAILY_UPDATE_HOUR = 9\n" in flows
    assert 'await ahsfhs_schedule_data_flow.to_deployment("ahsfhs-schedule-data-pipeline")' in flows
    assert 'await region_scenarios_data_flow.to_deployment("region-scenarios-data-pipeline")' in flows


def test_the_probe_runs_6_to_10_on_friday_and_saturday_mornings():
    """Every 15 minutes from 6:00 to 10:00 AM Central on Fridays and Saturdays, and no other time."""
    flows = (Path(__file__).resolve().parents[2] / "prefect" / "flows.py").read_text()
    probe_block = flows[flows.index('"ahsfhs-score-probe"') : flows.index("await backfill_historical_snapshots")]
    crons = re.findall(r'CronSchedule\(cron="([^"]+)"', probe_block)
    assert crons == ["*/15 6-9 * * 5,6", "0 10 * * 5,6"]


@pytest.mark.parametrize(
    ("local", "night"),
    [
        (datetime(2026, 10, 23, 21, 0), FRIDAY),  # Friday 9 PM: tonight
        (datetime(2026, 10, 23, 23, 45), FRIDAY),
        (datetime(2026, 10, 24, 0, 15), FRIDAY),  # after midnight: still Friday's games
        (datetime(2026, 10, 24, 12, 0), FRIDAY),  # Saturday noon
        (datetime(2026, 10, 24, 6, 0), FRIDAY),  # Saturday 6 AM, the first morning probe
        (datetime(2026, 10, 24, 10, 0), FRIDAY),  # Saturday 10 AM, the last
        (datetime(2026, 10, 30, 6, 0), date(2026, 10, 29)),  # Friday morning: Thursday's games
    ],
)
def test_probe_looks_for_the_night_just_played(local, night):
    """Runs after midnight look for the previous night's scores."""
    assert probe.probe_game_date(local.replace(tzinfo=CENTRAL)) == night


def test_probe_date_is_central_whatever_the_server_zone():
    """5 AM UTC Saturday is midnight Friday night in Mississippi."""
    assert probe.probe_game_date(datetime(2026, 10, 24, 5, 0, tzinfo=ZoneInfo("UTC"))) == FRIDAY


def _school(name, clazz, region):
    """A school in a class and region."""
    return School(school=name, season=2026, class_=clazz, region=region)


def test_probe_samples_one_school_per_region_that_plays():
    """The first school alphabetically among each region's teams playing tonight; idle regions are skipped."""
    schools = [
        _school("Raleigh", 3, 7),
        _school("Magee", 3, 7),
        _school("Seminary", 3, 7),
        _school("Tupelo", 6, 1),
        _school("Idle", 2, 4),
    ]
    picked = probe.pick_probe_schools(schools, playing={"Raleigh", "Seminary", "Tupelo"})
    assert [s.school for s in picked] == ["Raleigh", "Tupelo"]


def _game(school, day, final):
    """A game on *day*, final or not yet."""
    return Game(
        school=school,
        date=day,
        season=2026,
        location_id=None,
        points_for=21 if final else None,
        points_against=14 if final else None,
        round=None,
        kickoff_time=None,
        opponent="Other",
        result="W" if final else None,
        game_status=None,
        source=None,
        final=final,
    )


def test_probe_counts_tonight_final_scores_by_class():
    """Only games on the night count; an unreadable page is counted apart from the games."""
    checked = [
        (_school("Raleigh", 3, 7), [_game("Raleigh", date(2026, 10, 16), True), _game("Raleigh", FRIDAY, True)]),
        (_school("Kosciusko", 3, 4), [_game("Kosciusko", FRIDAY, False)]),
        (_school("Tupelo", 6, 1), None),
    ]
    assert probe.summarize_probe(checked, FRIDAY) == [
        {"class": "3A", "teams_checked": 2, "games": 2, "final": 1, "unreadable": 0},
        {"class": "6A", "teams_checked": 1, "games": 0, "final": 0, "unreadable": 1},
    ]


def test_probe_records_its_counts(monkeypatch):
    """The flow saves one table row per class under a fixed artifact key."""
    monkeypatch.setattr(probe, "get_run_logger", lambda: logging.getLogger("test"))
    monkeypatch.setattr(probe, "get_existing_schools", lambda season: [_school("Raleigh", 3, 7)])
    monkeypatch.setattr(probe, "schools_playing_on", lambda season, day: {"Raleigh"})
    monkeypatch.setattr(
        probe, "check_pages", lambda schools, season, day: [(schools[0], [_game("Raleigh", day, True)])]
    )
    saved = {}
    monkeypatch.setattr(probe, "create_table_artifact", lambda **kw: saved.update(kw))
    rows = probe.ahsfhs_score_probe_flow.fn(FRIDAY)
    assert rows == [{"class": "3A", "teams_checked": 1, "games": 1, "final": 1, "unreadable": 0}]
    assert saved["key"] == "ahsfhs-score-probe"
    assert saved["table"][0]["game_date"] == "2026-10-23" and saved["table"][0]["final"] == 1
    assert "1 of 1 sampled games on 2026-10-23 final" in saved["description"]


def test_a_playoff_game_that_disagrees_with_the_bracket_stops_the_update_and_emails(monkeypatch):
    """Nothing is recalculated or kept, and the owner gets every disagreement."""
    problem = "3A: AHSFHS has Raleigh playing Seminary in the Quarterfinals, but the bracket has Raleigh playing Union"
    calls = _daily(monkeypatch, problems=[problem])
    with pytest.raises(daily.PlayoffBracketMismatch, match="Raleigh playing Seminary"):
        daily.daily_update_flow.fn(2026)
    alert = next(c for c in calls if c[0] == "alert")
    assert alert[1] == "Daily update stopped: 1 AHSFHS playoff game(s) disagree with the bracket"
    assert f"- {problem}" in alert[2] and "still shows" in alert[2]
    assert calls[-1] == "rollback"
    assert not any(c[0] in ("recalc", "images") for c in calls if isinstance(c, tuple))


def test_a_past_game_without_a_score_is_listed_once_with_whether_it_counts():
    """Both schools' rows are one game; a region game says so (it's still unplayed in the standings)."""
    from backend.helpers.missing_scores import missing_score_lines

    rows = [
        (date(2026, 9, 4), "Resurrection", "Christian Collegiate Academy", False, 1, 8),
        (date(2026, 10, 23), "Stone", "Vancleave", True, 5, 4),
        (date(2026, 10, 23), "Vancleave", "Stone", True, 5, 4),
    ]
    assert missing_score_lines(rows) == [
        "Fri, Sep 4: Christian Collegiate Academy vs Resurrection",
        "Fri, Oct 23: Stone vs Vancleave (Region 4-5A game)",
    ]


def test_missing_scores_are_the_seasons_games_before_today_in_mississippi(monkeypatch):
    """The query asks for the season's games dated before today, Central time; each line is noted."""
    from contextlib import contextmanager

    import backend.helpers.missing_scores as ms
    from backend.helpers import attention

    asked = []

    class Cursor:
        def execute(self, sql, params):
            asked.append(params)
            self.disagree = "raw.points_for" in sql

        def fetchall(self):
            if self.disagree:
                return [
                    (date(2026, 10, 2), "Brandon", "Pearl", 17, 21, True, 7, 3),
                    (date(2026, 10, 2), "Pearl", "Brandon", 21, 14, True, 7, 3),
                ]
            return [(date(2026, 10, 30), "Purvis", "Wayne County", True, 5, 4)]

    class Conn:
        @contextmanager
        def cursor(self):
            yield Cursor()

    @contextmanager
    def connection():
        yield Conn()

    monkeypatch.setattr(ms, "get_database_connection", connection)
    attention.clear()
    assert ms.note_missing_scores(2026, today=date(2026, 11, 1)) == 2
    assert asked == [(2026, date(2026, 11, 1)), (2026,)]
    assert attention.take() == {
        attention.MISSING_SCORES: ["Fri, Oct 30: Purvis vs Wayne County (Region 4-5A game)"],
        attention.SCORES_DISAGREE: [
            "Fri, Oct 2: Brandon 17, Pearl 21 on Brandon's page; Pearl 21, Brandon 14 on Pearl's page "
            "(Region 3-7A game)"
        ],
    }


def test_a_game_whose_pages_disagree_is_listed_on_its_own_with_both_scores():
    """Kept out of the missing scores (the view flags it); listed once, each page's score with its school."""
    from backend.helpers import missing_scores as ms

    assert "AND NOT g.scores_disagree" in ms._SQL
    rows = [(date(2026, 9, 4), "Resurrection", "Christian Collegiate Academy", 35, 7, False, 1, 8)]
    rows.append((date(2026, 9, 4), "Christian Collegiate Academy", "Resurrection", 6, 35, False, 1, 8))
    assert ms.disagreeing_score_lines(rows) == [
        "Fri, Sep 4: Christian Collegiate Academy 6, Resurrection 35 on Christian Collegiate Academy's page; "
        "Resurrection 35, Christian Collegiate Academy 7 on Resurrection's page"
    ]


def test_without_a_season_every_step_works_on_the_sites_current_one(monkeypatch):
    """Not on the calendar year: on January 1 the season just played is still the one to update."""
    monkeypatch.setattr(daily, "CURRENT_SEASON", 1999)
    calls = _daily(monkeypatch)
    daily.daily_update_flow.fn()
    assert calls == [
        "begin",
        ("pull", 1999),
        ("check", 1999),
        ("recalc", 1999, False),
        "commit",
        ("missing", 1999),
        ("schedules", 1999),
        ("images", None),  # the newest season the site shows
    ]


def test_no_pipeline_takes_the_calendar_year_for_the_season():
    """A season runs on past New Year, so a pipeline's default season is CURRENT_SEASON."""
    pipelines = sorted(Path(daily.__file__).parent.glob("*.py"))
    assert len(pipelines) > 5
    assert [p.name for p in pipelines if "today().year" in p.read_text(encoding="utf-8")] == []
