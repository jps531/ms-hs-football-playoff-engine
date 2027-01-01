"""Prefect tasks and flow for computing region standings scenarios.

Reads completed and remaining games from the DB, computes Elo ratings and RPI,
each region's seeding odds (Toss-up and Projected), playoff advancement and
home-game odds, scenarios and key insights, and writes them for the run date to
``team_ratings``, ``region_standings``, ``region_seed_pairs``,
``region_scenarios`` and ``region_computation_state``, plus each final game's
pregame win probability to ``games.pregame_prob``.
"""

import bisect
import json
import os
import pickle
import tempfile
import zlib
from dataclasses import dataclass as _dataclass
from datetime import date, datetime
from pathlib import Path
from typing import TypeVar

from prefect import flow, get_run_logger, task
from prefect.utilities.annotations import quote as _prefect_quote
from psycopg2.extras import Json, execute_values

from backend.helpers.bracket_home_odds import (
    compute_bracket_advancement_odds,
    compute_quarterfinal_home_odds,
    compute_second_round_home_odds,
    compute_semifinal_home_odds,
)
from backend.helpers.bracket_matchups import TeamPlayoffOdds, team_playoff_odds
from backend.helpers.certainty import settle_pair
from backend.helpers.data_classes import (
    BracketOdds,
    CompletedGame,
    FormatSlot,
    Game,
    MatchupProbFn,
    RawCompletedGame,
    RemainingGame,
    School,
    Standings,
    StandingsOdds,
    WinProbFn,
    equal_matchup_prob,
)
from backend.helpers.data_helpers import get_completed_games, with_predecessor_ratings
from backend.helpers.database_helpers import get_database_connection
from backend.helpers.engine_settings import CLASSES, ENUMERATE_MAX_LEFT, FULL_MARGINS_MAX_LEFT, MONTE_CARLO_SAMPLES
from backend.helpers.insights import extract_insights, serialize_insights
from backend.helpers.run_lock import holds_update_lock
from backend.helpers.scenario_serializers import (
    deserialize_remaining_games,
    serialize_complete_scenarios,
    serialize_remaining_games,
    serialize_scenario_atoms,
)
from backend.helpers.scenario_viewer import (
    enumerate_division_scenarios,
    enumerate_outcomes,
    team_atoms_from_scenarios,
)
from backend.helpers.scenarios import (
    ResolvedOutcomes,
    compute_bracket_odds,
    compute_first_round_home_odds,
    determine_scenarios,
    odds_from_results,
)
from backend.helpers.step_times import StepTimes
from backend.helpers.win_probability import (
    EloConfig,
    compute_elo_ratings,
    compute_pregame_win_prob,
    compute_rpi,
    initial_elo_ratings,
    make_matchup_prob_fn,
    make_win_prob_fn_from_ratings,
)
from backend.prefect.share_assets_pipeline import write_share_assets
from backend.season import CURRENT_SEASON

_T = TypeVar("_T")

# Stamped on every region_standings row (and so on its archive copy), so a
# calibration report can tell which model produced a published number. Bump
# it whenever a change alters the odds themselves: Elo parameters, home-field
# advantage, tiebreaker handling, simulation counts, bracket or hosting rules.
MODEL_VERSION = "2026.10"  # 2026.10: a game counts once, at one date, however the two schools' rows are dated (games_effective.game_date: Elo, RPI and the tiebreakers had counted a game whose rows were a day apart twice); 2026.9: steps 2 and 4 stop at the first outside team that separates the tied teams, the rest restart at step 1; 2026.8: 0% and 100% only for certainties (backend.helpers.certainty), odds stored at full precision (2026.7: Elo carryover reads the final prior rating)


def quote(value: _T) -> _T:
    """Wrap value with Prefect's quote to skip task-parameter introspection."""
    return _prefect_quote(value)  # type: ignore[return-value]


# -------------------------
# Local helpers
# -------------------------


@_dataclass
class HomeOdds:
    """Home-game hosting odds (given reach) for all applicable playoff rounds.

    Each field holds a dict mapping school name to p_host_given_reach:
    P(hosts round | reaches round).  ``second_round`` is empty for 5A–7A
    classes (which have no second round).
    """

    first_round: dict[str, float]
    second_round: dict[str, float]
    quarterfinals: dict[str, float]
    semifinals: dict[str, float]


@_dataclass
class RegionSeedingData:
    """Intermediate result from Phase 1 of the pipeline.

    Produced by ``get_region_seeding_odds`` and consumed by
    ``get_region_finish_scenarios``.  Carries everything computed from
    ``determine_scenarios`` so the expensive enumeration is not repeated.
    """

    odds: dict[str, StandingsOdds]
    odds_weighted: dict[str, StandingsOdds]
    coinflip_teams: set[str]
    teams: list[str]
    completed: list[CompletedGame]
    remaining: list[RemainingGame]
    # Odds to store in region_standings when they differ from the odds the
    # bracket math runs on. During the playoffs ``odds`` marks who is still
    # alive (eliminated teams at 0), while the stored seeding odds must keep
    # each team's final regular-season seeding. None means store ``odds``.
    standings_odds: dict[str, StandingsOdds] | None = None
    standings_odds_weighted: dict[str, StandingsOdds] | None = None
    # Same-region seed-pair probabilities (team_a, seed_a, team_b, seed_b) -> p,
    # Toss-up and Projected; stored in region_seed_pairs for bracket matchups.
    # None when not computed (the playoff update, whose seeds are all locked).
    seed_pairs: dict[tuple[str, int, str, int], float] | None = None
    seed_pairs_weighted: dict[tuple[str, int, str, int], float] | None = None
    # Each remaining game's P(team a wins), in ``remaining`` order, for the complete scenarios'
    # Projected odds. None without ratings (Projected then reads as Toss-up, as the odds do).
    remaining_win_probs: list[float] | None = None


# -------------------------
# Prefect Tasks
# -------------------------


@task(retries=2, retry_delay_seconds=10, task_run_name="Fetch {season} Region Teams for {region}-{clazz}A")
def fetch_region_teams(clazz: int, region: int, season: int) -> list[str]:
    """Fetch alphabetically sorted school names for a given class/region/season."""
    with get_database_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT school FROM school_seasons WHERE class=%s AND region=%s AND season=%s AND is_active=TRUE ORDER BY school",
                (clazz, region, season),
            )
            return [r[0] for r in cur.fetchall()]


@task(retries=2, retry_delay_seconds=10, task_run_name="Fetch {season} Regions by Class")
def fetch_class_regions(season: int) -> dict[int, list[int]]:
    """Each class's region numbers for the season, from its active schools' assignments (``school_seasons``,
    which the regions pipeline loads before anything else runs). Classes without schools are left out."""
    with get_database_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT DISTINCT class, region FROM school_seasons WHERE season = %s AND is_active "
                "AND class = ANY(%s) AND region IS NOT NULL ORDER BY class, region",
                (season, list(CLASSES)),
            )
            regions: dict[int, list[int]] = {}
            for clazz, region in cur.fetchall():
                regions.setdefault(clazz, []).append(region)
            return regions


@task(retries=2, retry_delay_seconds=10, task_run_name="Fetch {season} All Season Games for Win Probability")
def fetch_all_season_games(season: int, cutoff_date: date | None = None) -> list[Game]:
    """Fetch all final, scored games for the season (used to build Elo/RPI ratings).

    Each game's ``date`` is its ``game_date``, the same in both schools' rows, so
    the two rows dedupe to one game even when the source dated them differently.

    Args:
        cutoff_date: When provided, only games on or before this date are returned.
                     Used by the historical backfill flow to reconstruct past state.
    """
    base_query = (
        "SELECT school, game_date, season, location_id, points_for, points_against, "
        "       round, kickoff_time, opponent, result, game_status, source, "
        "       location, region_game, final, overtime "
        "FROM games_effective "
        "WHERE season=%s AND final=TRUE AND points_for IS NOT NULL AND points_against IS NOT NULL"
    )
    if cutoff_date is not None:
        base_query += " AND game_date <= %s"
        params: tuple = (season, cutoff_date)
    else:
        params = (season,)
    with get_database_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(base_query, params)
            return [
                Game(
                    school=row[0],
                    date=row[1],
                    season=row[2],
                    location_id=row[3],
                    points_for=row[4],
                    points_against=row[5],
                    round=row[6],
                    kickoff_time=row[7],
                    opponent=row[8],
                    result=row[9],
                    game_status=row[10],
                    source=row[11],
                    location=row[12],
                    region_game=row[13],
                    final=row[14],
                    overtime=row[15],
                )
                for row in cur.fetchall()
            ]


@task(retries=2, retry_delay_seconds=10, task_run_name="Fetch {season} All Season Schools for Win Probability")
def fetch_all_season_schools(season: int) -> list[School]:
    """Fetch all schools for the season (used for Elo classification priors)."""
    with get_database_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT ss.school, ss.season, ss.class, ss.region, "
                "       s.city, s.zip, s.latitude, s.longitude, "
                "       s.mascot, s.primary_color, s.secondary_color "
                "FROM school_seasons ss "
                "JOIN schools_effective s USING (school) "
                "WHERE ss.season=%s",
                (season,),
            )
            return [
                School(
                    school=row[0],
                    season=row[1],
                    class_=row[2],
                    region=row[3],
                    city=row[4],
                    zip=row[5],
                    latitude=row[6],
                    longitude=row[7],
                    mascot=row[8],
                    primary_color=row[9],
                    secondary_color=row[10],
                )
                for row in cur.fetchall()
            ]


@task(retries=2, retry_delay_seconds=10, task_run_name="Fetch {prior_season} Prior Season Elo Ratings")
def fetch_prior_season_elo(prior_season: int) -> dict[str, float]:
    """Fetch final Elo ratings from the prior season for cross-season carryover.

    ``team_ratings`` holds a row per school per snapshot date, so each school's
    most recent row is its final rating; earlier rows are mid-season snapshots.

    Returns an empty dict when no ratings exist for ``prior_season`` (e.g. the
    first season in the database), in which case ``compute_elo_ratings`` falls
    back to class priors for all teams.
    """
    with get_database_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT DISTINCT ON (school) school, elo
                FROM team_ratings
                WHERE season = %s
                ORDER BY school, as_of_date DESC
                """,
                (prior_season,),
            )
            return {row[0]: row[1] for row in cur.fetchall()}


@task(retries=2, retry_delay_seconds=10, task_run_name="Fetch {season} Playoff Start Dates")
def fetch_playoff_start_dates(season: int) -> dict[int, date]:
    """Return ``{class: date of its first completed playoff game}`` for *season*.

    Playoff games are final games with a ``round`` set, the same rule
    ``playoff_pipeline.fetch_completed_playoff_games`` uses. Classes with no
    completed playoff game are absent.
    """
    with get_database_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT ss.class, MIN(g.game_date)
                FROM games_effective g
                JOIN school_seasons ss ON ss.school = g.school AND ss.season = g.season
                WHERE g.season = %s AND g.final = TRUE AND g.round IS NOT NULL
                GROUP BY ss.class
                """,
                (season,),
            )
            return {row[0]: row[1] for row in cur.fetchall()}


def classes_in_playoffs(playoff_starts: dict[int, date], as_of: date) -> set[int]:
    """Return the classes whose playoffs have begun on or before *as_of*.

    From a class's first completed playoff game on, its ``region_standings``
    rows belong to ``playoff_bracket_update``, which knows how many rounds
    each team has survived. The regular-season computations here would write
    rows as if no playoff game had been played, and the snapshot tables
    overwrite on (school, season, as_of_date), so they must leave those
    classes alone.
    """
    return {c for c, start in playoff_starts.items() if start <= as_of}


# Every per-class snapshot table, with how each stores ``class``.
SNAPSHOT_TABLES = (
    ("region_standings", int),
    ("region_computation_state", int),
    ("region_scenarios", str),
    ("region_seed_pairs", int),
)


@task(retries=2, retry_delay_seconds=10, task_run_name="Clear {season} regular-season snapshots off its game dates")
def clear_off_date_snapshots(
    season: int, game_dates: list[date], playoff_starts: dict[int, date], today: date
) -> dict[str, int]:
    """Delete a season's regular-season snapshots dated on a day with no games.

    The daily update dates its rows with the day it runs, so most of the season's
    rows sit on days without games, while the backfill writes only game dates.
    Readers take the newest snapshot on or before a date, and a past week is read
    as of its Sunday, so a daily row left from older code would keep hiding the
    backfilled game-date row before it. Such a row had the same inputs as that
    game date (no game was played in between), so nothing is lost.

    A class's dates from its first playoff game on belong to the playoff bracket
    update, which clears its own (``clear_stale_playoff_snapshots``). Ratings keep
    their game dates and *today*, the backfill's current-ratings row.

    Args:
        season:         Football season year.
        game_dates:     Every date the backfill writes (the season's game dates).
        playoff_starts: Each class's first playoff game date, for classes that have one.
        today:          The date of the backfill's current team_ratings row.

    Returns:
        Rows deleted per table.
    """
    keep = list(game_dates)
    deleted: dict[str, int] = {}
    with get_database_connection() as conn:
        with conn.cursor() as cur:
            for table, class_type in SNAPSHOT_TABLES:
                deleted[table] = 0
                for clazz in CLASSES:
                    start = playoff_starts.get(clazz)
                    cur.execute(
                        f"DELETE FROM {table} WHERE season = %s AND class = %s "  # noqa: S608 -- fixed table names
                        "AND NOT (as_of_date = ANY(%s)) AND (%s::date IS NULL OR as_of_date < %s::date)",
                        (season, class_type(clazz), keep, start, start),
                    )
                    deleted[table] += cur.rowcount
            cur.execute(
                "DELETE FROM team_ratings WHERE season = %s AND NOT (as_of_date = ANY(%s))",
                (season, [*keep, today]),
            )
            deleted["team_ratings"] = cur.rowcount
        conn.commit()
    return deleted


def run_playoff_bracket_update(season: int) -> None:
    """Run the playoff bracket update as a subflow (rewrites every playoff-date row).

    Imported here rather than at module level because ``playoff_pipeline``
    imports this module.
    """
    from backend.prefect.playoff_pipeline import playoff_bracket_update

    playoff_bracket_update(season=season)


@task(retries=2, retry_delay_seconds=10, task_run_name="Write {season} Team Ratings")
def write_team_ratings(
    elo_ratings: dict[str, float],
    rpi: dict[str, float | None],
    games_count: dict[str, int],
    season: int,
    as_of_date: date,
) -> int:
    """Append Elo and RPI ratings to the ``team_ratings`` table for *as_of_date*.

    One row per school per pipeline-run date is retained so the trend API can
    query historical snapshots.  Same-day reruns overwrite via ON CONFLICT.

    Returns:
        Number of rows written.
    """
    data = [
        (school, season, as_of_date, elo, rpi.get(school), games_count.get(school, 0))
        for school, elo in elo_ratings.items()
    ]
    if not data:
        return 0

    sql = """
        INSERT INTO team_ratings (school, season, as_of_date, elo, rpi, games_played, computed_at)
        VALUES %s
        ON CONFLICT (school, season, as_of_date) DO UPDATE SET
            elo          = EXCLUDED.elo,
            rpi          = EXCLUDED.rpi,
            games_played = EXCLUDED.games_played,
            computed_at  = EXCLUDED.computed_at
    """
    template = "(%s, %s, %s, %s, %s, %s, NOW())"
    with get_database_connection() as conn:
        with conn.cursor() as cur:
            execute_values(cur, sql, data, template=template, page_size=500)
        conn.commit()

    return len(data)


@task(retries=2, retry_delay_seconds=10, task_run_name="Write {season} Elo Game-Date Snapshots")
def write_elo_game_date_snapshots(
    elo_snapshots: list[tuple[date, dict[str, float], dict[str, int]]],
    season: int,
    skip_date: date,
    known_schools: set[str] | None = None,
) -> int:
    """Persist per-game-date Elo snapshots to team_ratings for timeline queries.

    Each entry in elo_snapshots corresponds to one unique game-date in the season.
    rpi is NULL for historical snapshots — RPI is only meaningful when all games
    are known, so the full-season value is written separately by write_team_ratings.

    Args:
        elo_snapshots:  Per-game-date snapshots from compute_elo_ratings().
        season:         Football season year.
        skip_date:      A date to skip (typically today's pipeline run date, which
                        is already written with full RPI by write_team_ratings).
        known_schools:  When provided, only schools in this set are written.
                        Use to exclude out-of-state opponents that lack a row in
                        the schools table.
    """
    data = [
        (school, season, snap_date, elo, None, snap_games.get(school, 0))
        for snap_date, snap_ratings, snap_games in elo_snapshots
        if snap_date != skip_date
        for school, elo in snap_ratings.items()
        if known_schools is None or school in known_schools
    ]
    if not data:
        return 0

    sql = """
        INSERT INTO team_ratings (school, season, as_of_date, elo, rpi, games_played, computed_at)
        VALUES %s
        ON CONFLICT (school, season, as_of_date) DO UPDATE SET
            elo          = EXCLUDED.elo,
            games_played = EXCLUDED.games_played,
            computed_at  = EXCLUDED.computed_at
    """
    with get_database_connection() as conn:
        with conn.cursor() as cur:
            execute_values(cur, sql, data, template="(%s,%s,%s,%s,%s,%s,NOW())", page_size=500)
        conn.commit()

    return len(data)


def compute_pregame_prob_rows(
    games: list[Game],
    elo_snapshots: list[tuple[date, dict[str, float], dict[str, int]]],
    initial_ratings: dict[str, float],
    elo_cfg: EloConfig,
) -> list[tuple[str, date, float]]:
    """Return ``(school, date, pregame_prob)`` rows to persist for every final game.

    Pure Python — no DB access — so it's directly unit-testable. Uses the Elo
    rating from the snapshot *strictly before* the game's own date (never the
    game's own date's snapshot, which already reflects that game's result —
    the same leakage ``compute_embedded_game_probs`` avoids on the read
    path). A team's first game of the season falls back to
    ``initial_ratings`` (the season-opening class-prior/carryover rating),
    since no in-season snapshot exists yet.

    Deduplicates contests the same way ``compute_elo_ratings`` does, so each
    final game produces exactly one row per mirror side (school and opponent).
    """
    snapshot_dates = [snap[0] for snap in elo_snapshots]

    def _ratings_before(target: date) -> dict[str, float]:
        """Return the latest ratings snapshot strictly before ``target``, or ``initial_ratings`` if none exists."""
        idx = bisect.bisect_left(snapshot_dates, target) - 1
        if idx < 0:
            return initial_ratings
        return elo_snapshots[idx][1]

    valid = [
        g
        for g in games
        if g.final
        and g.result in ("W", "L", "T")
        and g.points_for is not None
        and g.points_against is not None
        and g.opponent is not None
    ]

    processed: set[tuple[str, str, str]] = set()
    rows: list[tuple[str, date, float]] = []
    for g in valid:
        opponent: str = g.opponent  # type: ignore[assignment]  # filtered above
        pair_key = (min(g.school, opponent), max(g.school, opponent), str(g.date))
        if pair_key in processed:
            continue
        processed.add(pair_key)

        ratings = _ratings_before(g.date)
        elo_school = ratings.get(g.school)
        elo_opponent = ratings.get(opponent)
        if elo_school is None or elo_opponent is None:
            continue  # unrated team — leave pregame_prob null, same as /games/probability's 404 contract

        p_school = compute_pregame_win_prob(elo_school, elo_opponent, g.location, elo_cfg)
        rows.append((g.school, g.date, p_school))
        rows.append((opponent, g.date, 1.0 - p_school))

    return rows


@task(retries=2, retry_delay_seconds=10, task_run_name="Write {season} Pregame Win Probabilities")
def write_pregame_probabilities(
    games: list[Game],
    elo_snapshots: list[tuple[date, dict[str, float], dict[str, int]]],
    initial_ratings: dict[str, float],
    season: int,
    elo_cfg: EloConfig,
) -> int:
    """Persist ``pregame_prob`` onto both mirror rows of every final game.

    See ``compute_pregame_prob_rows`` for the (pure, unit-tested) selection
    and lookup logic; this task just writes the resulting rows. Their dates are
    game dates (see ``fetch_all_season_games``), so each is matched to the
    school's row by ``game_date``: that row's own date can be a day earlier.
    """
    rows = compute_pregame_prob_rows(games, elo_snapshots, initial_ratings, elo_cfg)
    if not rows:
        return 0

    sql = """
        UPDATE games AS g
        SET pregame_prob = v.prob, pregame_prob_computed_at = NOW()
        FROM (VALUES %s) AS v(school, game_date, prob), games_effective AS e
        WHERE e.school = v.school AND e.game_date = v.game_date::date
          AND g.school = e.school AND g.date = e.date
    """
    with get_database_connection() as conn:
        with conn.cursor() as cur:
            execute_values(cur, sql, rows, template="(%s, %s, %s)", page_size=500)
        conn.commit()

    return len(rows)


@task(retries=2, retry_delay_seconds=10, task_run_name="Fetch {season} Completed Region Games for {teams}")
def fetch_completed_pairs(teams: list[str], season: int, cutoff_date: date | None = None) -> list[CompletedGame]:
    """Fetch and normalize all finalized region games among the given teams.

    Rows are dated by ``game_date``, so a game's two rows dedupe to one game (and
    fall on the same side of a cutoff) even when the source dated them differently.

    Args:
        cutoff_date: When provided, only games on or before this date are returned.
                     Used by the historical backfill flow to reconstruct past state.
    """
    base_query = (
        "SELECT school, opponent, game_date, result, points_for, points_against, game_status "
        "FROM games_effective "
        "WHERE season=%s AND final=TRUE AND region_game=TRUE"
    )
    if cutoff_date is not None:
        base_query += " AND game_date <= %s"
        params: tuple = (season, cutoff_date, teams, teams)
    else:
        params = (season, teams, teams)
    base_query += " AND school = ANY(%s) AND opponent = ANY(%s)"
    with get_database_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(base_query, params)
            rows = cur.fetchall()

    raw_results: list[RawCompletedGame] = [
        {
            "school": s,
            "opponent": o,
            "date": d,
            "result": r,
            "points_for": pf,
            "points_against": pa,
            "game_status": st,
        }
        for (s, o, d, r, pf, pa, st) in rows
    ]

    logger = get_run_logger()
    logger.info(f"Fetched rows for completed region games: {raw_results}")

    completed = get_completed_games(raw_results)
    logger.info(f"Completed Games: {completed}")
    return completed


@task(retries=2, retry_delay_seconds=10, task_run_name="Fetch {season} Remaining Region Games for {teams}")
def fetch_remaining_pairs(teams: list[str], season: int, cutoff_date: date | None = None) -> list[RemainingGame]:
    """Fetch all unfinished region game pairs (deduplicated, canonical order) with location.

    Returns one RemainingGame per unplayed contest.  ``location_a`` is the
    location from the lex-first team's perspective ('home'/'away'/'neutral').

    Args:
        cutoff_date: When provided, treats games played after cutoff_date as
                     remaining (historical reconstruction mode). Without it,
                     fetches games currently marked final=FALSE, except canceled ones.
    """
    if cutoff_date is not None:
        date_filter = "game_date > %s AND region_game=TRUE"
        params: tuple = (season, cutoff_date, teams, teams)
    else:
        date_filter = "final=FALSE AND region_game=TRUE AND game_status IS DISTINCT FROM 'canceled'"
        params = (season, teams, teams)

    base_query = (
        "WITH cand AS ("
        "  SELECT"
        "    LEAST(school, opponent) AS a,"
        "    GREATEST(school, opponent) AS b,"
        "    CASE"
        "      WHEN school < opponent THEN location"
        "      WHEN school > opponent THEN"
        "        CASE location"
        "          WHEN 'home' THEN 'away'"
        "          WHEN 'away' THEN 'home'"
        "          ELSE 'neutral'"
        "        END"
        "      ELSE 'neutral'"
        "    END AS location_a"
        "  FROM games_effective"
        "  WHERE season=%s AND " + date_filter + "    AND school = ANY(%s) AND opponent = ANY(%s)"
        ") SELECT DISTINCT ON (a, b) a, b, location_a FROM cand"
    )
    with get_database_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(base_query, params)
            return [RemainingGame(a, b, loc) for a, b, loc in cur.fetchall()]


@task(retries=2, retry_delay_seconds=10, task_run_name="Fetch {season} Region Standings for {region}-{clazz}A")
def fetch_region_standings(clazz: int, region: int, season: int, cutoff_date: date | None = None) -> list[Standings]:
    """Fetch overall and region W/L/T records via the ``get_standings_for_region`` stored proc.

    Args:
        cutoff_date: When provided, only games on or before this date are counted.
                     Used by the historical backfill flow to reconstruct past records.
    """
    with get_database_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT school, class, region, season, wins, losses, ties, region_wins, region_losses, region_ties "
                "FROM get_standings_for_region(%s, %s, %s, %s)",
                (clazz, region, season, cutoff_date),
            )
            return [Standings(*r) for r in cur.fetchall()]


@task(retries=2, retry_delay_seconds=10, task_run_name="Fetch {season} Num Rounds for {clazz}A")
def fetch_num_rounds(clazz: int, season: int) -> int:
    """Fetch the total number of playoff rounds for this class/season from ``playoff_formats``.

    Args:
        clazz: MHSAA classification (1–7).
        season: Football season year.

    Returns:
        Total playoff rounds (4 for 5A–7A, 5 for 1A–4A).

    Raises:
        ValueError: If no format row is found for the given class and season.
    """
    with get_database_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT num_rounds FROM playoff_formats WHERE season = %s AND class = %s",
                (season, clazz),
            )
            row = cur.fetchone()
            if row is None:
                raise ValueError(f"No playoff_formats entry for season={season}, class={clazz}")
            return row[0]


@task(retries=2, retry_delay_seconds=10, task_run_name="Fetch {season} First-Round Home Seeds for {region}-{clazz}A")
def fetch_first_round_home_seeds(clazz: int, region: int, season: int) -> frozenset[int]:
    """Fetch the seed numbers for which a team in this region hosts their round-1 game.

    Queries ``playoff_format_slots`` for slots where ``home_region`` matches
    this region in the given season/class format.

    Args:
        clazz: MHSAA classification (1–7).
        region: Region number within the class.
        season: Football season year.

    Returns:
        A frozenset of seed numbers (subset of {1, 2, 3, 4}) that are
        designated as the home team in round 1 for this region.
    """
    with get_database_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pfs.home_seed "
                "FROM playoff_format_slots pfs "
                "JOIN playoff_formats pf ON pf.id = pfs.format_id "
                "WHERE pf.season = %s AND pf.class = %s AND pfs.home_region = %s",
                (season, clazz, region),
            )
            return frozenset(row[0] for row in cur.fetchall())


@task(retries=2, retry_delay_seconds=10, task_run_name="Fetch {season} Format Slots for {clazz}A")
def fetch_all_format_slots(clazz: int, season: int) -> list[FormatSlot]:
    """Fetch all first-round playoff format slots for this class/season.

    Args:
        clazz: MHSAA classification (1–7).
        season: Football season year.

    Returns:
        List of FormatSlot instances sorted by slot number.
    """
    with get_database_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pfs.slot, pfs.home_region, pfs.home_seed, "
                "       pfs.away_region, pfs.away_seed, pfs.north_south "
                "FROM playoff_format_slots pfs "
                "JOIN playoff_formats pf ON pf.id = pfs.format_id "
                "WHERE pf.season = %s AND pf.class = %s "
                "ORDER BY pfs.slot",
                (season, clazz),
            )
            return [FormatSlot(*row) for row in cur.fetchall()]


@task(task_run_name="Write {season} Region Standings for {region}-{clazz}A")
def write_region_standings(
    standings: list[Standings],
    odds: dict[str, StandingsOdds],
    clazz: int,
    region: int,
    season: int,
    as_of_date: date,
    coinflip_teams: set[str] | None = None,
    bracket_odds: dict[str, BracketOdds] | None = None,
    bracket_odds_weighted: dict[str, BracketOdds] | None = None,
    home_odds: HomeOdds | None = None,
    home_odds_weighted: HomeOdds | None = None,
    odds_weighted: dict[str, StandingsOdds] | None = None,
):
    """Upsert standings and odds into the ``region_standings`` table.

    Constructs one row per school and performs an INSERT ... ON CONFLICT UPDATE
    so that re-running the flow is idempotent. Each row is stamped with
    ``computed_at`` and ``MODEL_VERSION``; a database trigger appends every
    write to ``region_standings_archive``, which nothing rewrites, so the odds
    as published survive later reruns and backfills.

    Home-odds parameters are **p_host_given_reach** probabilities: P(hosts round |
    reaches round).  The overall P(hosts round) can be recovered at query
    time by multiplying the stored ``odds_*_home`` value by the matching
    ``odds_*`` advancement probability.

    Args:
        standings: List of Standings instances from ``fetch_region_standings``.
        odds: Dict mapping school name to StandingsOdds (from ``odds_from_results``).
        clazz: MHSAA classification (1-7).
        region: Region number within the class.
        season: Football season year.
        coinflip_teams: Set of team names that required a coin flip in at least
            one outcome scenario.  Defaults to empty set if not provided.
        bracket_odds: Dict mapping school name to ``BracketOdds`` (50/50
            advancement probabilities).  Defaults to all zeros if not provided.
        bracket_odds_weighted: Weighted advancement probabilities (same
            structure as ``bracket_odds``).  Defaults to all zeros.
        home_odds: p_host_given_reach home-game odds (50/50) for all applicable
            rounds.  Defaults to all zeros if not provided.
        home_odds_weighted: Weighted p_host_given_reach home-game odds.  Defaults to
            all zeros if not provided.

    Returns:
        The number of rows written to the database.
    """
    coinflip_teams = coinflip_teams or set()
    bracket_odds = bracket_odds or {}
    bracket_odds_weighted = bracket_odds_weighted or {}
    odds_weighted = odds_weighted or {}
    _empty_bracket = BracketOdds("", 0.0, 0.0, 0.0, 0.0, 0.0)
    _empty_home = HomeOdds(first_round={}, second_round={}, quarterfinals={}, semifinals={})
    ho = home_odds or _empty_home
    how = home_odds_weighted or _empty_home

    _empty_odds = StandingsOdds("", 0, 0, 0, 0, 0, 0, False, False)

    data_by_school = []
    for team in standings:
        o = odds.get(team.school, _empty_odds)
        ow = odds_weighted.get(team.school, _empty_odds)
        b = bracket_odds.get(team.school, _empty_bracket)
        bw = bracket_odds_weighted.get(team.school, _empty_bracket)
        # Each Toss-up chance and its Projected twin, settled together: 0% and 100% only for
        # certainties (backend.helpers.certainty). The seeding odds already are; the advancement and
        # hosting odds built from them may carry float noise or be smaller than any rounding keeps.
        (
            (p1, p1w),
            (p2, p2w),
            (p3, p3w),
            (p4, p4w),
            (pp, ppw),
            (r2, r2w),
            (qf, qfw),
            (sf, sfw),
            (fi, fiw),
            (ch, chw),
            (h1, h1w),
            (h2, h2w),
            (hq, hqw),
            (hs, hsw),
        ) = (
            settle_pair(t, w)
            for t, w in (
                (o.p1, ow.p1),
                (o.p2, ow.p2),
                (o.p3, ow.p3),
                (o.p4, ow.p4),
                (o.p_playoffs, ow.p_playoffs),
                (b.second_round, bw.second_round),
                (b.quarterfinals, bw.quarterfinals),
                (b.semifinals, bw.semifinals),
                (b.finals, bw.finals),
                (b.champion, bw.champion),
                (ho.first_round.get(team.school, 0.0), how.first_round.get(team.school, 0.0)),
                (ho.second_round.get(team.school, 0.0), how.second_round.get(team.school, 0.0)),
                (ho.quarterfinals.get(team.school, 0.0), how.quarterfinals.get(team.school, 0.0)),
                (ho.semifinals.get(team.school, 0.0), how.semifinals.get(team.school, 0.0)),
            )
        )
        data_by_school.append(
            (
                team.school,
                season,
                as_of_date,
                clazz,
                region,
                team.wins,
                team.losses,
                team.ties,
                team.region_wins,
                team.region_losses,
                team.region_ties,
                p1,
                p2,
                p3,
                p4,
                p1w,  # odds_1st_weighted
                p2w,  # odds_2nd_weighted
                p3w,  # odds_3rd_weighted
                p4w,  # odds_4th_weighted
                pp,  # odds_playoffs
                o.clinched,
                o.eliminated,
                r2,
                qf,
                sf,
                fi,
                ch,
                ppw,  # odds_playoffs_weighted
                r2w,  # odds_second_round_weighted
                qfw,  # odds_quarterfinals_weighted
                sfw,  # odds_semifinals_weighted
                fiw,  # odds_finals_weighted
                chw,  # odds_champion_weighted
                h1,  # odds_first_round_home
                h2,  # odds_second_round_home
                hq,  # odds_quarterfinals_home
                hs,  # odds_semifinals_home
                h1w,  # odds_first_round_home_weighted
                h2w,  # odds_second_round_home_weighted
                hqw,  # odds_quarterfinals_home_weighted
                hsw,  # odds_semifinals_home_weighted
                team.school in coinflip_teams,  # coin_flip_needed
                MODEL_VERSION,  # model_version (computed_at is NOW(), in the template)
            )
        )

    sql = """
        INSERT INTO region_standings (
            school, season, as_of_date, class, region,
            wins, losses, ties, region_wins, region_losses, region_ties,
            odds_1st, odds_2nd, odds_3rd, odds_4th,
            odds_1st_weighted, odds_2nd_weighted, odds_3rd_weighted, odds_4th_weighted,
            odds_playoffs, clinched, eliminated,
            odds_second_round, odds_quarterfinals, odds_semifinals, odds_finals, odds_champion,
            odds_playoffs_weighted, odds_second_round_weighted, odds_quarterfinals_weighted,
            odds_semifinals_weighted, odds_finals_weighted, odds_champion_weighted,
            odds_first_round_home, odds_second_round_home, odds_quarterfinals_home, odds_semifinals_home,
            odds_first_round_home_weighted, odds_second_round_home_weighted,
            odds_quarterfinals_home_weighted, odds_semifinals_home_weighted,
            coin_flip_needed, model_version, computed_at
        )
        VALUES %s
        ON CONFLICT (school, season, as_of_date) DO UPDATE SET
            class  = COALESCE(EXCLUDED.class,  region_standings.class),
            region = COALESCE(EXCLUDED.region, region_standings.region),
            wins   = EXCLUDED.wins,
            losses = EXCLUDED.losses,
            ties   = EXCLUDED.ties,
            region_wins   = EXCLUDED.region_wins,
            region_losses = EXCLUDED.region_losses,
            region_ties   = EXCLUDED.region_ties,
            odds_1st      = EXCLUDED.odds_1st,
            odds_2nd      = EXCLUDED.odds_2nd,
            odds_3rd      = EXCLUDED.odds_3rd,
            odds_4th      = EXCLUDED.odds_4th,
            odds_1st_weighted = EXCLUDED.odds_1st_weighted,
            odds_2nd_weighted = EXCLUDED.odds_2nd_weighted,
            odds_3rd_weighted = EXCLUDED.odds_3rd_weighted,
            odds_4th_weighted = EXCLUDED.odds_4th_weighted,
            odds_playoffs = EXCLUDED.odds_playoffs,
            clinched      = EXCLUDED.clinched,
            eliminated    = EXCLUDED.eliminated,
            odds_second_round = EXCLUDED.odds_second_round,
            odds_quarterfinals  = EXCLUDED.odds_quarterfinals,
            odds_semifinals   = EXCLUDED.odds_semifinals,
            odds_finals       = EXCLUDED.odds_finals,
            odds_champion     = EXCLUDED.odds_champion,
            odds_playoffs_weighted = EXCLUDED.odds_playoffs_weighted,
            odds_second_round_weighted = EXCLUDED.odds_second_round_weighted,
            odds_quarterfinals_weighted  = EXCLUDED.odds_quarterfinals_weighted,
            odds_semifinals_weighted   = EXCLUDED.odds_semifinals_weighted,
            odds_finals_weighted       = EXCLUDED.odds_finals_weighted,
            odds_champion_weighted     = EXCLUDED.odds_champion_weighted,
            odds_first_round_home = EXCLUDED.odds_first_round_home,
            odds_second_round_home = EXCLUDED.odds_second_round_home,
            odds_quarterfinals_home = EXCLUDED.odds_quarterfinals_home,
            odds_semifinals_home = EXCLUDED.odds_semifinals_home,
            odds_first_round_home_weighted = EXCLUDED.odds_first_round_home_weighted,
            odds_second_round_home_weighted = EXCLUDED.odds_second_round_home_weighted,
            odds_quarterfinals_home_weighted = EXCLUDED.odds_quarterfinals_home_weighted,
            odds_semifinals_home_weighted = EXCLUDED.odds_semifinals_home_weighted,
            coin_flip_needed = EXCLUDED.coin_flip_needed,
            model_version = EXCLUDED.model_version,
            computed_at = EXCLUDED.computed_at
        ;
    """

    template = "(" + ", ".join(["%s"] * 43) + ", NOW())"
    with get_database_connection() as conn:
        with conn.cursor() as cur:
            execute_values(cur, sql, data_by_school, template=template, page_size=500)
        conn.commit()

    return len(data_by_school)


# -------------------------
# Main task + flow
# -------------------------


@task(retries=2, retry_delay_seconds=10, task_run_name="Write {season} Region Scenarios for {region}-{clazz}A")
def write_region_scenarios(
    clazz: int,
    region: int,
    season: int,
    as_of_date: date,
    remaining: list[RemainingGame],
    scenario_atoms: dict,
    complete_scenarios: list[dict],
    r_remaining: int,
    margin_sensitive: bool,
    margin_compute_status: str,
    margin_computed_at_now: bool = False,
    key_insights: list | None = None,
) -> None:
    """Serialize and upsert pre-computed scenario data into ``region_scenarios``
    and update ``region_computation_state`` accordingly.

    Args:
        clazz: MHSAA classification (1-7).
        region: Region number within the class.
        season: Football season year.
        remaining: Unplayed region game pairs.
        scenario_atoms: Per-team per-seed condition atoms.
        complete_scenarios: Full seeding scenario list.
        r_remaining: Number of remaining games (stored in state table).
        margin_sensitive: Whether this write reflects full margin-sensitive data.
        margin_compute_status: Lifecycle state for ``region_computation_state``.
        margin_computed_at_now: When True, sets ``margin_computed_at = NOW()``.
        key_insights: Pre-computed actionable insights extracted from atoms.
    """
    logger = get_run_logger()
    logger.info(
        "Writing region scenarios for season %d, class %d, region %d (%d complete scenarios, margin_sensitive=%s)",
        season,
        clazz,
        region,
        len(complete_scenarios),
        margin_sensitive,
    )

    remaining_json = Json(serialize_remaining_games(remaining))
    atoms_json = Json(serialize_scenario_atoms(scenario_atoms))
    scenarios_json = Json(serialize_complete_scenarios(complete_scenarios))
    insights_json = Json(serialize_insights(key_insights or []))

    scenarios_sql = """
        INSERT INTO region_scenarios
            (season, class, region, as_of_date, computed_at, remaining_games, scenario_atoms, complete_scenarios, key_insights)
        VALUES (%s, %s, %s, %s, NOW(), %s, %s, %s, %s)
        ON CONFLICT (season, class, region, as_of_date) DO UPDATE SET
            computed_at        = EXCLUDED.computed_at,
            remaining_games    = EXCLUDED.remaining_games,
            scenario_atoms     = EXCLUDED.scenario_atoms,
            complete_scenarios = EXCLUDED.complete_scenarios,
            key_insights       = EXCLUDED.key_insights
    """

    state_sql = """
        INSERT INTO region_computation_state
            (season, class, region, as_of_date, r_remaining, margin_sensitive, margin_compute_status,
             computed_at, margin_computed_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, NOW(), %s)
        ON CONFLICT (season, class, region, as_of_date) DO UPDATE SET
            r_remaining           = EXCLUDED.r_remaining,
            margin_sensitive      = EXCLUDED.margin_sensitive,
            margin_compute_status = EXCLUDED.margin_compute_status,
            computed_at           = EXCLUDED.computed_at,
            margin_computed_at    = COALESCE(EXCLUDED.margin_computed_at,
                                             region_computation_state.margin_computed_at)
    """
    margin_computed_at = "NOW()" if margin_computed_at_now else None

    with get_database_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                scenarios_sql,
                (season, str(clazz), region, as_of_date, remaining_json, atoms_json, scenarios_json, insights_json),
            )
            cur.execute(
                state_sql,
                (
                    season,
                    clazz,
                    region,
                    as_of_date,
                    r_remaining,
                    margin_sensitive,
                    margin_compute_status,
                    margin_computed_at,
                ),
            )
        conn.commit()


# R thresholds for margin computation mode
# FULL_MARGINS_MAX_LEFT (R ≤ this: always full margin, synchronous) and ENUMERATE_MAX_LEFT (R > this:
# Monte Carlo odds, no scenario enumeration) are in backend.helpers.engine_settings.
_R_MAX_ATOMS = 10  # R > this: no per-team atoms (the insights read off them aren't shown past 10 left)


class Reuse:
    """What a backfill can reuse from one date to the next, region by region.

    A region's seeding odds are worked out from its teams, its games played and left, and each game
    left's win chance, and nothing else (the sampling past 15 games left is seeded from the games), so
    a date where all of those are what they were on the region's last date gives the same odds. Its
    scenarios, team paths and insights don't depend on the win chances at all with more than
    ``FULL_MARGINS_MAX_LEFT`` games left (each scenario's Projected chance does, with fewer), so they
    carry over as long as the games do. And with six to fifteen games left, where the odds take
    each outcome's standings at face value, those standings don't depend on the win chances either,
    so when only the win chances changed, the odds are re-weighted from the last date's standings
    rather than worked out again (``determine_scenarios``' ``resolved``). Only the last date's results
    are kept for each region: most dates repeat the one before, and keeping every date would hold
    far more in memory.

    The daily update keeps them from one day to the next (``save``, ``load``): on a day with no new
    scores and no change in the ratings, every region's results are yesterday's. They're kept with a
    hash of the code that works them out (``engine_fingerprint``), so new code never reuses them.
    """

    def __init__(self) -> None:
        self._last: dict[tuple, tuple] = {}
        self.reused = {"odds": 0, "standings": 0, "scenarios": 0}
        self.worked_out = {"odds": 0, "standings": 0, "scenarios": 0}

    # Kept pickled and compressed, since every region's last results are held at once: with fifteen
    # games left a 6-team region's outcome standings take ~90-120 MB as they are (twelve such regions
    # ran a backfill out of its 2 GB) and ~0.5 MB packed, its ~19,000 scenarios ~25 MB and ~0.2 MB.
    # Each comes back in under a second, against about a minute to work them out again.
    _PACKED = frozenset({"standings", "scenarios"})

    def get(self, kind: str, clazz: int, region: int, key: tuple):
        """The region's last *kind* result if it came from *key*, else None."""
        last = self._last.get((kind, clazz, region))
        if last is not None and last[0] == key:
            self.reused[kind] += 1
            return pickle.loads(zlib.decompress(last[1])) if kind in self._PACKED else last[1]  # noqa: S301
        return None

    def put(self, kind: str, clazz: int, region: int, key: tuple, value) -> None:
        """Keep *value*, worked out from *key*, as the region's last *kind* result."""
        self.worked_out[kind] += 1
        if kind in self._PACKED:
            value = zlib.compress(pickle.dumps(value, protocol=pickle.HIGHEST_PROTOCOL), 6)
        self._last[(kind, clazz, region)] = (key, value)

    def save(self, path: Path, code: str) -> None:
        """Keep every region's last results in *path*, with *code* (``engine_fingerprint``), atomically."""
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                pickle.dump({"code": code, "last": self._last}, f, protocol=pickle.HIGHEST_PROTOCOL)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    @classmethod
    def load(cls, path: Path, code: str) -> "Reuse":
        """The results ``save``d in *path* if worked out by the same *code*; otherwise none."""
        reuse = cls()
        try:
            with path.open("rb") as f:
                kept = pickle.load(f)  # noqa: S301 (written only by this flow, on the worker's own volume)
        except (OSError, EOFError, pickle.UnpicklingError, AttributeError, ImportError, ValueError):
            return reuse
        if isinstance(kept, dict) and kept.get("code") == code:
            reuse._last = kept["last"]
        return reuse


def reuse_path() -> Path | None:
    """Where the daily update keeps its ``Reuse`` between runs: ``state/region_reuse.pkl`` in the worker's
    share folder (``SHARE_OUTPUT_DIR``, which nginx doesn't serve ``state/`` from), or None (not kept)
    when that isn't set."""
    share = os.environ.get("SHARE_OUTPUT_DIR")
    return Path(share) / "state" / "region_reuse.pkl" if share else None


def engine_fingerprint() -> str:
    """A hash of the code the region results are worked out with: this module and every ``backend``
    module it imports, in turn."""
    import hashlib
    import importlib.util

    from backend.helpers.image_jobs import code_modules

    h = hashlib.sha256()
    for name in code_modules("backend.prefect.region_scenarios_pipeline"):
        h.update(name.encode())
        h.update(Path(importlib.util.find_spec(name).origin).read_bytes())
    return h.hexdigest()
# R > FULL_MARGINS_MAX_LEFT and R ≤ ENUMERATE_MAX_LEFT: win/loss enumeration, no margin


@task(retries=2, retry_delay_seconds=10, task_run_name="Seeding Odds {season} {region}-{clazz}A")
def get_region_seeding_odds(
    clazz: int,
    region: int,
    season: int,
    elo_ratings: dict[str, float] | None = None,
    elo_snapshots: list[tuple[date, dict[str, float], dict[str, int]]] | None = None,
    elo_config: EloConfig | None = None,
    cutoff_date: date | None = None,
    reuse: Reuse | None = None,
) -> RegionSeedingData:
    """Phase 1: fetch games, enumerate outcomes, and return seeding odds.

    Fetches all game data for the region, runs ``determine_scenarios``, and
    converts raw counts to ``StandingsOdds`` probabilities.  Results are
    returned as a ``RegionSeedingData`` bundle for consumption by
    ``get_region_finish_scenarios`` in Phase 2.

    Args:
        clazz:         MHSAA classification (1–7).
        region:        Region number within the class.
        season:        Football season year.
        elo_ratings:   Pre-computed final Elo ratings for all teams.  When
                       provided, win probabilities are Elo-based; otherwise
                       falls back to equal 50/50.
        elo_snapshots: Date-ordered rating snapshots paired with
                       ``elo_ratings``; ignored when ``elo_ratings`` is None.
        elo_config:    Elo configuration.  Defaults to ``EloConfig()``.
        cutoff_date:   When provided, only games on or before this date are
                       treated as completed; later games are treated as remaining.
                       Used by the historical backfill flow.
        reuse:         The backfill's ``Reuse``: the region's last odds, returned
                       as they are when its teams, games and win chances match.

    Returns:
        A ``RegionSeedingData`` containing unweighted and weighted seeding
        odds, coinflip teams, and the fetched game lists.
    """
    teams = fetch_region_teams.fn(clazz, region, season)
    if not teams:
        raise SystemExit("No teams found.")
    completed = fetch_completed_pairs.fn(teams, season, cutoff_date=cutoff_date)
    remaining = fetch_remaining_pairs.fn(teams, season, cutoff_date=cutoff_date)

    win_prob_fn: WinProbFn | None = None
    if elo_ratings is not None:
        win_prob_fn = make_win_prob_fn_from_ratings(elo_ratings, elo_snapshots or [], elo_config)
    win_probs = [win_prob_fn(g.a, g.b, None, g.location_a) for g in remaining] if win_prob_fn else None

    # Everything the odds are worked out from (determine_scenarios asks win_prob_fn only for these).
    key = (tuple(teams), tuple(completed), tuple(remaining), tuple(win_probs) if win_probs is not None else None)
    if reuse is not None and (same := reuse.get("odds", clazz, region, key)) is not None:
        return same

    R = len(remaining)
    use_sampling = R > ENUMERATE_MAX_LEFT
    # Each outcome's standings, which the win chances don't change: re-weighted rather than resolved
    # again while the games stay the same (win/loss enumeration only; see Reuse).
    resolved = None
    games = (tuple(teams), tuple(completed), tuple(remaining))
    if reuse is not None and FULL_MARGINS_MAX_LEFT < R <= ENUMERATE_MAX_LEFT:
        resolved = reuse.get("standings", clazz, region, games)
    fresh = resolved is None and reuse is not None and FULL_MARGINS_MAX_LEFT < R <= ENUMERATE_MAX_LEFT
    if fresh:
        resolved = ResolvedOutcomes()
    r = determine_scenarios(
        teams,
        completed,
        remaining,
        win_prob_fn=win_prob_fn,
        ignore_margins=use_sampling or (R > FULL_MARGINS_MAX_LEFT),
        n_samples=MONTE_CARLO_SAMPLES if use_sampling else None,
        resolved=resolved,
    )
    if fresh:  # kept only once complete, so a retried task never finds half the outcomes
        reuse.put("standings", clazz, region, games, resolved)  # type: ignore[union-attr]

    odds, odds_weighted = odds_from_results(teams, r)
    data = RegionSeedingData(
        odds=odds,
        odds_weighted=odds_weighted,
        coinflip_teams=r.coinflip_teams,
        teams=teams,
        completed=completed,
        remaining=remaining,
        seed_pairs={k: v / r.denom for k, v in r.seed_pairs.items()} if r.denom else {},
        seed_pairs_weighted=(
            {k: v / r.denom_weighted for k, v in r.seed_pairs_weighted.items()} if r.denom_weighted else {}
        ),
        remaining_win_probs=win_probs,
    )
    if reuse is not None:
        reuse.put("odds", clazz, region, key, data)
    return data


def _pairs_json(pairs: dict[tuple[str, int, str, int], float]) -> str:
    """Seed pairs as a JSON array of [team_a, seed_a, team_b, seed_b, p], dropping impossible ones."""
    return json.dumps([[a, sa, b, sb, p] for (a, sa, b, sb), p in sorted(pairs.items()) if p > 0])


@task(retries=2, retry_delay_seconds=10, task_run_name="Write {season} Seed Pairs for {region}-{clazz}A")
def write_region_seed_pairs(
    clazz: int,
    region: int,
    season: int,
    as_of_date: date,
    pairs: dict[tuple[str, int, str, int], float],
    pairs_weighted: dict[tuple[str, int, str, int], float],
) -> None:
    """Upsert one region's same-region seed-pair probabilities for a snapshot date.

    Written alongside the region's ``region_standings`` rows so the bracket
    matchup odds can pair two teams from the same region exactly.
    """
    with get_database_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO region_seed_pairs (season, class, region, as_of_date, pairs, pairs_weighted)
                VALUES (%s, %s, %s, %s, %s::jsonb, %s::jsonb)
                ON CONFLICT (season, class, region, as_of_date) DO UPDATE SET
                    pairs          = EXCLUDED.pairs,
                    pairs_weighted = EXCLUDED.pairs_weighted,
                    computed_at    = NOW()
                """,
                (season, clazz, region, as_of_date, _pairs_json(pairs), _pairs_json(pairs_weighted)),
            )
        conn.commit()


ClassPlayoffOdds = tuple[dict[str, TeamPlayoffOdds], dict[str, TeamPlayoffOdds]]


def _seed_odds(by_region: dict[int, dict[str, StandingsOdds]]) -> dict[int, dict[str, dict[int, float]]]:
    """region -> team -> {seed: p}, as the bracket model takes it."""
    return {
        region: {t: {1: o.p1, 2: o.p2, 3: o.p3, 4: o.p4} for t, o in teams.items()}
        for region, teams in by_region.items()
    }


def class_playoff_odds(
    clazz: int,
    season: int,
    seeding: dict[int, RegionSeedingData],
    regions: list[int],
    win_prob_fn: MatchupProbFn | None,
    results: list[tuple[str, str]] | None = None,
) -> ClassPlayoffOdds | None:
    """Every team's (Toss-up, Projected) chances to reach, host and win each playoff round, from the
    bracket's own recursion (``team_playoff_odds``), the one ``/bracket/matchups`` shows.

    Worked out from the whole class: the seeding odds readers see (``standings_odds`` in the
    playoffs, where every playoff team keeps its seed) with the playoff *results*, so a played game
    is fixed and a bye is known. None when a region of the class is missing from *seeding* (a run
    for one region) or the class has no playoff format: its regions then use the per-region odds.

    Args:
        clazz:       MHSAA classification (1–7).
        season:      Football season year.
        seeding:     region -> its Phase 1 seeding data.
        regions:     Every region in the class.
        win_prob_fn: The class's Projected (Elo) position win function; None for Toss-up only.
        results:     Playoff results so far, (winner, loser); none in the regular season.
    """
    if not regions or any(r not in seeding for r in regions):
        return None
    slots = fetch_all_format_slots.fn(clazz, season)
    if not slots:
        return None
    toss = {r: seeding[r].standings_odds or seeding[r].odds for r in regions}
    proj = {r: seeding[r].standings_odds_weighted or seeding[r].odds_weighted for r in regions}
    tossup = team_playoff_odds(slots, season, _seed_odds(toss), equal_matchup_prob, results or ())
    projected = (
        team_playoff_odds(slots, season, _seed_odds(proj), win_prob_fn, results or ())
        if win_prob_fn is not None
        else tossup
    )
    return tossup, projected


def _bracket_and_hosting(
    teams: dict[str, StandingsOdds], playoff: dict[str, TeamPlayoffOdds]
) -> tuple[dict[str, BracketOdds], HomeOdds]:
    """One mode's ``BracketOdds`` and hosting (P(host | reach)) for a region's *teams*.

    The first round's hosting is given making the playoffs, as readers show it (a bye isn't a
    home game); each later round's is given reaching it.
    """
    bracket: dict[str, BracketOdds] = {}
    host: dict[str, dict[str, float]] = {k: {} for k in ("first_round", "second_round", "quarterfinals", "semifinals")}
    for school, o in teams.items():
        p = playoff.get(school, TeamPlayoffOdds())
        bracket[school] = BracketOdds(
            school=school,
            second_round=p.reach.get("second_round", 0.0),
            quarterfinals=p.reach.get("quarterfinals", 0.0),
            semifinals=p.reach.get("semifinals", 0.0),
            finals=p.reach.get("finals", 0.0),
            champion=p.champion,
        )
        made = o.p1 + o.p2 + o.p3 + o.p4
        for k in host:
            reach = made if k == "first_round" else p.reach.get(k, 0.0)
            host[k][school] = min(1.0, p.host.get(k, 0.0) / reach) if reach > 0 else 0.0
    return bracket, HomeOdds(**host)


@task(retries=2, retry_delay_seconds=10, task_run_name="Get {season} Region Finish Scenarios for {region}-{clazz}A")
def get_region_finish_scenarios(
    clazz: int,
    region: int,
    season: int,
    seeding_data: RegionSeedingData,
    matchup_prob_fn: MatchupProbFn | None = None,
    as_of_date: date | None = None,
    rounds_completed: int = 0,
    all_region_odds: dict[int, dict[str, StandingsOdds]] | None = None,
    round_snapshots: dict[int, dict[int, dict[str, StandingsOdds]]] | None = None,
    reuse: Reuse | None = None,
    return_atoms: bool = True,
    class_odds: ClassPlayoffOdds | None = None,
):
    """Phase 2: compute bracket/home odds and write results to DB.

    Consumes pre-computed seeding odds from ``get_region_seeding_odds`` and an
    optional Elo-based ``MatchupProbFn`` built at flow level from all-region
    seeding odds.  Computes bracket advancement and home-game probabilities,
    writes ``region_standings``, and then writes scenario atoms.

    Args:
        clazz:              MHSAA classification (1–7).
        region:             Region number within the class.
        season:             Football season year.
        seeding_data:       Pre-computed seeding odds from Phase 1.
        matchup_prob_fn:    Elo-based matchup probability function built from all
                            regions in the class.  Falls back to equal 50/50 when
                            ``None``.
        as_of_date:         Date to write snapshots for.  Defaults to today;
                            backfills pass each past date.
        rounds_completed:   Playoff rounds already played (0 during regular season).
                            Passed through to bracket-odds helpers so alive teams
                            show 1.0 for past rounds and correct forward odds for
                            remaining rounds.
        all_region_odds:    Post-round seeding odds for all regions in this class.
                            When provided alongside rounds_completed >= 1, enables
                            deterministic (exactly 0 or 1) home odds for completed
                            rounds instead of probabilistic estimates.
        round_snapshots:    Accumulated per-round survivor odds, keyed by
                            rounds_completed at the time of each snapshot.
                            Searched newest-first when opponents are no longer
                            alive in *all_region_odds* or when r2_home history
                            must be resolved from an earlier round's data.
        reuse:              The backfill's ``Reuse``: the region's last scenarios,
                            team paths and insights, used as they are when its
                            games (and, with five or fewer left, win chances) match.
                            The bracket and hosting odds, which turn on the whole
                            class, are always worked out.
        return_atoms:       Return the region's team paths (``scenario_atoms``);
                            False returns None. Prefect keeps every task's result
                            until its flow run ends, so a flow that calls this for
                            every region on every date (the backfill, the playoff
                            update) and doesn't use the result passes False: kept,
                            a season's paths came to over a gigabyte.
        class_odds:         The class's (Toss-up, Projected) playoff odds from
                            ``class_playoff_odds``: the bracket's own reach and
                            hosting odds, which every flow passes. Without it
                            (a run for one region), the per-region odds below.
    """
    odds = seeding_data.odds
    odds_weighted = seeding_data.odds_weighted
    if class_odds is not None:
        bracket, home_odds = _bracket_and_hosting(seeding_data.standings_odds or odds, class_odds[0])
        bracket_weighted, home_odds_weighted = _bracket_and_hosting(
            seeding_data.standings_odds_weighted or odds_weighted, class_odds[1]
        )
    else:
        bracket, bracket_weighted, home_odds, home_odds_weighted = _region_bracket_and_hosting(
            clazz, region, season, seeding_data, matchup_prob_fn, rounds_completed, all_region_odds, round_snapshots
        )
    _write_finish(
        clazz, region, season, seeding_data, as_of_date, bracket, bracket_weighted, home_odds, home_odds_weighted
    )
    return _write_scenarios(clazz, region, season, seeding_data, as_of_date, reuse, return_atoms)


def _region_bracket_and_hosting(
    clazz: int,
    region: int,
    season: int,
    seeding_data: RegionSeedingData,
    matchup_prob_fn: MatchupProbFn | None,
    rounds_completed: int,
    all_region_odds: dict[int, dict[str, StandingsOdds]] | None,
    round_snapshots: dict[int, dict[int, dict[str, StandingsOdds]]] | None,
) -> tuple[dict[str, BracketOdds], dict[str, BracketOdds], HomeOdds, HomeOdds]:
    """A region's bracket and hosting odds worked out from the region alone, for a run that
    doesn't have the whole class (see ``class_playoff_odds``). Opponents in later rounds are
    averaged over the seeds that could be there."""
    odds = seeding_data.odds
    odds_weighted = seeding_data.odds_weighted
    mp_fn = matchup_prob_fn or equal_matchup_prob

    num_rounds = fetch_num_rounds.fn(clazz, season)
    bracket = compute_bracket_odds(num_rounds, odds, rounds_completed)

    home_seeds = fetch_first_round_home_seeds.fn(clazz, region, season)
    first_round_home_overall = compute_first_round_home_odds(home_seeds, odds)
    first_round_home_overall_w = compute_first_round_home_odds(home_seeds, odds_weighted)

    # Correct R1 overall hosting probability for eliminated playoff teams that can be
    # recovered from round_snapshots (R2+ losers only; R1 losers remain at 0 since
    # they are dead in all snapshots).
    if round_snapshots:
        for school, o in odds.items():
            if o.clinched and o.eliminated and not first_round_home_overall.get(school):
                for rc in sorted(round_snapshots, reverse=True):
                    od = round_snapshots.get(rc, {}).get(region, {}).get(school)
                    if od is not None and od.p_playoffs > 0:
                        hs = next((s for s, p in ((1, od.p1), (2, od.p2), (3, od.p3), (4, od.p4)) if p > 0.5), None)
                        if hs is not None:
                            first_round_home_overall[school] = 1.0 if hs in home_seeds else 0.0
                        break
        for school, o in odds_weighted.items():
            if o.clinched and o.eliminated and not first_round_home_overall_w.get(school):
                for rc in sorted(round_snapshots, reverse=True):
                    od = round_snapshots.get(rc, {}).get(region, {}).get(school)
                    if od is not None and od.p_playoffs > 0:
                        hs = next((s for s, p in ((1, od.p1), (2, od.p2), (3, od.p3), (4, od.p4)) if p > 0.5), None)
                        if hs is not None:
                            first_round_home_overall_w[school] = 1.0 if hs in home_seeds else 0.0
                        break

    slots = fetch_all_format_slots.fn(clazz, season)
    second_round_home_overall = (
        compute_second_round_home_odds(region, odds, slots, season, rounds_completed=rounds_completed, all_region_odds=all_region_odds, round_snapshots=round_snapshots)
        if clazz <= 4 else {}
    )
    quarterfinals_home_overall = compute_quarterfinal_home_odds(region, odds, slots, season, rounds_completed=rounds_completed, all_region_odds=all_region_odds, round_snapshots=round_snapshots)
    semifinals_home_overall = compute_semifinal_home_odds(region, odds, slots, season, rounds_completed=rounds_completed, all_region_odds=all_region_odds, round_snapshots=round_snapshots)

    bracket_weighted = compute_bracket_advancement_odds(region, odds_weighted, slots, mp_fn, rounds_completed)
    second_round_home_overall_w = (
        compute_second_round_home_odds(region, odds_weighted, slots, season, mp_fn, rounds_completed=rounds_completed, all_region_odds=all_region_odds, round_snapshots=round_snapshots)
        if clazz <= 4 else {}
    )
    quarterfinals_home_overall_w = compute_quarterfinal_home_odds(region, odds_weighted, slots, season, mp_fn, rounds_completed=rounds_completed, all_region_odds=all_region_odds, round_snapshots=round_snapshots)
    semifinals_home_overall_w = compute_semifinal_home_odds(region, odds_weighted, slots, season, mp_fn, rounds_completed=rounds_completed, all_region_odds=all_region_odds, round_snapshots=round_snapshots)

    # Override bracket advancement for eliminated playoff teams with historical facts.
    # For each eliminated team, we know exactly which rounds they reached from round_snapshots:
    # alive in round_snapshots[rc] ↔ they survived through round rc.
    if round_snapshots and rounds_completed > 0:
        qf_off = num_rounds - 3  # 2 for 1A-4A, 1 for 5A-7A
        sf_off = qf_off + 1
        for school, o in odds.items():
            if not (o.eliminated and o.clinched):
                continue
            def _reached(rc: int, _s: str = school) -> bool:
                """Return True if the team had a positive playoff probability at the given round snapshot."""
                od = round_snapshots.get(rc, {}).get(region, {}).get(_s)
                return od is not None and od.p_playoffs > 0
            bracket[school] = BracketOdds(
                school=school,
                second_round=1.0 if num_rounds >= 5 and _reached(1) else 0.0,
                quarterfinals=1.0 if _reached(qf_off) else 0.0,
                semifinals=1.0 if _reached(sf_off) else 0.0,
                # A championship-game loser reached the final.
                finals=1.0 if _reached(num_rounds - 1) else 0.0,
                champion=0.0,
            )
            # Reuse unweighted result for weighted (same deterministic odds in playoff pipeline).
            bracket_weighted[school] = bracket[school]

    # Convert overall home odds to p_host_given_reach: P(hosts | reaches).
    _empty_bracket = BracketOdds("", 0.0, 0.0, 0.0, 0.0, 0.0)

    def _safe_p_host_given_reach(overall: float, advancement: float) -> float:
        """Return overall / advancement, or 0.0 when advancement is zero."""
        return overall / advancement if advancement > 0 else 0.0

    first_round_home_given_reach = {
        school: _safe_p_host_given_reach(
            m,
            (1.0 if odds[school].clinched else odds[school].p_playoffs) if school in odds else 0.0,
        )
        for school, m in first_round_home_overall.items()
    }
    second_round_home_given_reach = (
        {
            school: _safe_p_host_given_reach(m, bracket.get(school, _empty_bracket).second_round)
            for school, m in second_round_home_overall.items()
        }
        if clazz <= 4
        else {}
    )
    quarterfinals_home_given_reach = {
        school: _safe_p_host_given_reach(m, bracket.get(school, _empty_bracket).quarterfinals)
        for school, m in quarterfinals_home_overall.items()
    }
    semifinals_home_given_reach = {
        school: _safe_p_host_given_reach(m, bracket.get(school, _empty_bracket).semifinals)
        for school, m in semifinals_home_overall.items()
    }

    first_round_home_given_reach_w = {
        school: _safe_p_host_given_reach(
            m,
            (1.0 if odds_weighted[school].clinched else odds_weighted[school].p_playoffs) if school in odds_weighted else 0.0,
        )
        for school, m in first_round_home_overall_w.items()
    }
    second_round_home_given_reach_w = (
        {
            school: _safe_p_host_given_reach(m, bracket_weighted.get(school, _empty_bracket).second_round)
            for school, m in second_round_home_overall_w.items()
        }
        if clazz <= 4
        else {}
    )
    quarterfinals_home_given_reach_w = {
        school: _safe_p_host_given_reach(m, bracket_weighted.get(school, _empty_bracket).quarterfinals)
        for school, m in quarterfinals_home_overall_w.items()
    }
    semifinals_home_given_reach_w = {
        school: _safe_p_host_given_reach(m, bracket_weighted.get(school, _empty_bracket).semifinals)
        for school, m in semifinals_home_overall_w.items()
    }

    home_odds = HomeOdds(
        first_round=first_round_home_given_reach,
        second_round=second_round_home_given_reach,
        quarterfinals=quarterfinals_home_given_reach,
        semifinals=semifinals_home_given_reach,
    )
    home_odds_weighted = HomeOdds(
        first_round=first_round_home_given_reach_w,
        second_round=second_round_home_given_reach_w,
        quarterfinals=quarterfinals_home_given_reach_w,
        semifinals=semifinals_home_given_reach_w,
    )
    return bracket, bracket_weighted, home_odds, home_odds_weighted


def _write_finish(
    clazz: int,
    region: int,
    season: int,
    seeding_data: RegionSeedingData,
    as_of_date: date | None,
    bracket: dict[str, BracketOdds],
    bracket_weighted: dict[str, BracketOdds],
    home_odds: HomeOdds,
    home_odds_weighted: HomeOdds,
) -> None:
    """Write the region's standings row (with its bracket and hosting odds) and seed pairs."""
    logger = get_run_logger()
    odds = seeding_data.odds
    odds_weighted = seeding_data.odds_weighted
    region_standings = fetch_region_standings.fn(clazz, region, season, cutoff_date=as_of_date)
    run_date = as_of_date if as_of_date is not None else date.today()

    logger.info("Writing region standings for season %d, class %d, region %d", season, clazz, region)
    logger.info("Region standings: %s", region_standings)
    logger.info("Odds: %s", odds)
    # What gets stored (and what insights are judged against): the seeding
    # odds readers see, which in the playoffs differ from the alive markers.
    stored_odds = seeding_data.standings_odds or odds
    write_region_standings.fn(
        region_standings,
        stored_odds,
        clazz,
        region,
        season,
        as_of_date=run_date,
        coinflip_teams=seeding_data.coinflip_teams,
        bracket_odds=bracket,
        bracket_odds_weighted=bracket_weighted,
        home_odds=home_odds,
        home_odds_weighted=home_odds_weighted,
        odds_weighted=seeding_data.standings_odds_weighted or odds_weighted,
    )
    if seeding_data.seed_pairs is not None and seeding_data.seed_pairs_weighted is not None:
        write_region_seed_pairs.fn(
            clazz, region, season, run_date, seeding_data.seed_pairs, seeding_data.seed_pairs_weighted
        )


def _write_scenarios(
    clazz: int,
    region: int,
    season: int,
    seeding_data: RegionSeedingData,
    as_of_date: date | None,
    reuse: Reuse | None,
    return_atoms: bool,
):
    """Work out (or reuse) the region's scenarios, team paths and insights, and write them."""
    odds = seeding_data.odds
    teams = seeding_data.teams
    completed = seeding_data.completed
    remaining = seeding_data.remaining
    stored_odds = seeding_data.standings_odds or odds
    run_date = as_of_date if as_of_date is not None else date.today()

    R = len(remaining)
    # What the scenarios, paths and insights are worked out from: the games, and with five or fewer
    # left also the win chances (each scenario's Projected chance). The insights also read the
    # Toss-up odds, which the games alone decide.
    key = (
        tuple(teams),
        tuple(completed),
        tuple(remaining),
        tuple(seeding_data.remaining_win_probs or ()) if R <= FULL_MARGINS_MAX_LEFT else None,
    )
    same = reuse.get("scenarios", clazz, region, key) if reuse is not None and R <= ENUMERATE_MAX_LEFT else None

    if R <= FULL_MARGINS_MAX_LEFT:
        # Full margin-sensitive computation synchronously. Team paths and insights are read off the
        # complete scenarios, which state only what the tiebreaker decides.
        if same is not None:
            complete_scenarios, scenario_atoms, insights = same
        else:
            complete_scenarios = enumerate_division_scenarios(
                teams, completed, remaining, scenario_odds=True, win_probs=seeding_data.remaining_win_probs
            )
            scenario_atoms = team_atoms_from_scenarios(complete_scenarios, remaining)
            insights = extract_insights(
                scenario_atoms,
                teams,
                completed,
                remaining,
                odds=stored_odds,
                r_computed=R,
                complete_scenarios=complete_scenarios,
            )
            if reuse is not None:
                reuse.put("scenarios", clazz, region, key, (complete_scenarios, scenario_atoms, insights))
        write_region_scenarios.fn(
            clazz,
            region,
            season,
            as_of_date=run_date,
            remaining=remaining,
            scenario_atoms=scenario_atoms,
            complete_scenarios=complete_scenarios,
            r_remaining=R,
            margin_sensitive=True,
            margin_compute_status="not_needed",
            key_insights=insights,
        )
    elif R > ENUMERATE_MAX_LEFT:
        # Too many remaining games to enumerate scenarios: write empty atoms/scenarios.
        # Monte Carlo odds are written by get_region_seeding_odds; scenario text is
        # not meaningful or displayable at this R.
        write_region_scenarios.fn(
            clazz,
            region,
            season,
            as_of_date=run_date,
            remaining=remaining,
            scenario_atoms={},
            complete_scenarios=[],
            r_remaining=R,
            margin_sensitive=False,
            margin_compute_status="skipped",
        )
        return {} if return_atoms else None
    else:
        # R > FULL_MARGINS_MAX_LEFT and R ≤ ENUMERATE_MAX_LEFT: win/loss-only, no margin.
        if same is not None:
            complete_scenarios, scenario_atoms, insights = same
        else:
            precomputed_wl = enumerate_outcomes(teams, completed, remaining, ignore_margins=True)
            complete_scenarios = enumerate_division_scenarios(teams, completed, remaining, precomputed=precomputed_wl)
            scenario_atoms = team_atoms_from_scenarios(complete_scenarios, remaining) if R <= _R_MAX_ATOMS else {}
            insights = extract_insights(
                scenario_atoms,
                teams,
                completed,
                remaining,
                odds=stored_odds,
                r_computed=R,
                complete_scenarios=complete_scenarios,
            )
            if reuse is not None:
                reuse.put("scenarios", clazz, region, key, (complete_scenarios, scenario_atoms, insights))
        write_region_scenarios.fn(
            clazz,
            region,
            season,
            as_of_date=run_date,
            remaining=remaining,
            scenario_atoms=scenario_atoms,
            complete_scenarios=complete_scenarios,
            r_remaining=R,
            margin_sensitive=False,
            margin_compute_status="skipped",
            key_insights=insights,
        )

    return scenario_atoms if return_atoms else None


@flow(name="Region Scenarios Data Flow")
@holds_update_lock
def region_scenarios_data_flow(
    season: int | None = None,
    clazz: int | None = None,
    region: int | None = None,
    share_assets: bool = True,
) -> dict[str, object]:
    """Region Scenarios Data Flow

    Ends by redrawing the share images, unless *share_assets* is False (the daily update draws
    them itself, once its transaction has committed).
    """
    if season is None:
        season = CURRENT_SEASON
    logger = get_run_logger()
    logger.info(
        "Running region scenarios data flow for season %d, class %d, region %d",
        season,
        clazz,
        region,
    )

    times = StepTimes()
    # Compute Elo ratings once at flow level from all season games.
    # Ratings and RPI are written to team_ratings before region tasks run,
    # guaranteeing that region_standings and team_ratings reflect the same computation.
    all_games = fetch_all_season_games(season)
    all_schools = fetch_all_season_schools(season)
    elo_cfg = EloConfig()
    prior_elo = with_predecessor_ratings(fetch_prior_season_elo(season - 1), season)
    elo_ratings, games_count, elo_snapshots = compute_elo_ratings(
        all_games, all_schools, elo_cfg, prior_ratings=prior_elo or None
    )
    rpi = compute_rpi(all_games)
    # Restrict to MS schools only — out-of-state opponents get Elo ratings during
    # computation (for win probability accuracy) but have no row in schools/school_seasons.
    ms_schools = {s.school for s in all_schools}
    ms_elo_ratings = {k: v for k, v in elo_ratings.items() if k in ms_schools}
    ms_games_count = {k: v for k, v in games_count.items() if k in ms_schools}
    flow_run_date = date.today()
    write_team_ratings(quote(ms_elo_ratings), quote(rpi), quote(ms_games_count), season, as_of_date=flow_run_date)
    n_snap = write_elo_game_date_snapshots(
        quote(elo_snapshots), season, skip_date=flow_run_date, known_schools=quote(ms_schools)
    )
    logger.info("Wrote team ratings for %d teams; %d historical game-date snapshot rows", len(elo_ratings), n_snap)

    initial_ratings = initial_elo_ratings(all_schools, elo_cfg, prior_elo or None)
    n_pregame = write_pregame_probabilities(
        quote(all_games), quote(elo_snapshots), quote(initial_ratings), season, elo_cfg
    )
    logger.info("Wrote pregame_prob for %d game rows", n_pregame)

    # Cache quoted versions to avoid re-quoting on every loop iteration.
    q_elo_ratings = quote(elo_ratings)
    q_elo_snapshots = quote(elo_snapshots)

    class_regions = fetch_class_regions(season)

    def _regions_for(c: int) -> list[int]:
        """The class's region numbers this season (from its schools: 1–8 for 1A–4A and 1–4 for 5A–7A in 2025–26)."""
        return class_regions.get(c, [])

    # Classes already in the playoffs belong to the playoff bracket update,
    # which runs at the end of this flow; computing them here would write
    # rows that ignore every playoff result.
    in_playoffs = classes_in_playoffs(fetch_playoff_start_dates(season), flow_run_date)
    if clazz is None or region is None:
        targets = [(c, r) for c in CLASSES for r in _regions_for(c)]
    else:
        targets = [(clazz, region)]
    skipped = sorted({c for c, _ in targets if c in in_playoffs})
    if skipped:
        logger.info("Classes in the playoffs, left to the playoff bracket update: %s", skipped)
    targets = [(c, r) for c, r in targets if c not in in_playoffs]

    # -----------------------------------------------------------------------
    # Phase 1: enumerate seeding odds for every region.
    # All regions must finish before we can build the per-class matchup fn.
    # -----------------------------------------------------------------------
    times.lap("Ratings")
    # Yesterday's results for each region, reused where nothing they're worked out from has changed.
    kept_at, code = reuse_path(), engine_fingerprint()
    reuse = Reuse.load(kept_at, code) if kept_at else Reuse()
    seeding: dict[tuple[int, int], RegionSeedingData] = {}
    for c, r in targets:
        seeding[(c, r)] = get_region_seeding_odds(
            c, r, season, q_elo_ratings, q_elo_snapshots, elo_cfg, reuse=quote(reuse)
        )
    times.lap("Seeding odds")

    # -----------------------------------------------------------------------
    # Build one MatchupProbFn per class using all-region weighted seeding odds.
    # expected_elo[region, seed] = Σ_t  P(t achieves seed)  ×  elo[t]
    # -----------------------------------------------------------------------
    matchup_fns: dict[int, MatchupProbFn] = {}
    for c in sorted({c for c, _ in targets}):
        class_weighted_odds = {r: seeding[(c, r)].odds_weighted for r in _regions_for(c) if (c, r) in seeding}
        matchup_fns[c] = make_matchup_prob_fn(elo_ratings, class_weighted_odds, elo_cfg)

    # -----------------------------------------------------------------------
    # Phase 2: compute bracket/home odds and write all results to DB.
    # -----------------------------------------------------------------------
    # The bracket's own reach and hosting odds, from the whole class.
    playoff_odds = {
        c: class_playoff_odds(
            c,
            season,
            {r: seeding[(c, r)] for r in _regions_for(c) if (c, r) in seeding},
            _regions_for(c),
            matchup_fns[c],
        )
        for c in matchup_fns
    }
    scenario_dicts: dict = {}
    for c, r in targets:
        scenario_dicts.setdefault(c, {})[r] = get_region_finish_scenarios(
            c, r, season, quote(seeding[(c, r)]), matchup_fns[c], reuse=quote(reuse), class_odds=quote(playoff_odds[c])
        )
    times.lap("Bracket odds and scenarios")
    logger.info(
        "Reused odds for %d regions (worked out %d, %d of those re-weighted from the last run's standings); "
        "reused scenarios for %d (worked out %d)",
        reuse.reused["odds"],
        reuse.worked_out["odds"],
        reuse.reused["standings"],
        reuse.reused["scenarios"],
        reuse.worked_out["scenarios"],
    )
    if kept_at:
        try:
            reuse.save(kept_at, code)
        except OSError:
            logger.exception("Keeping the region results for the next run failed; the update itself is unaffected")

    # Last, so playoff-aware rows are what's left for every playoff date.
    if skipped:
        run_playoff_bracket_update(season)
        times.lap("Playoff update")

    # Link previews: redraw every region and class card from what the site now
    # serves. A failure here shouldn't fail the data update itself.
    if share_assets:
        try:
            write_share_assets(season)
        except Exception:
            logger.exception("Share assets failed; the region update itself completed")
        times.lap("Share images")
    logger.info("Region update steps: %s", times.line())
    return scenario_dicts


@flow(name="Backfill Historical Snapshots")
@holds_update_lock
def backfill_historical_snapshots(
    season: int | None = None, from_date: date | None = None, superseded_after: datetime | None = None
) -> bool:
    """Populate dated snapshots for every computed table across all game-dates in a season.

    With *from_date*, only the snapshots dated on or after it are worked out again (the recompute
    after a correction: earlier dates can't have changed); the ratings are always worked out for
    the whole season. With *superseded_after*, it stops between dates once a newer correction has
    been approved for the season (``recompute_requests.requested_at`` later than it), and returns
    False: the recompute starts over once corrections stop coming in. It returns True when done.

    Run this once after importing a full historical season's games, or after a
    model change.  It writes team_ratings, region_standings, region_scenarios,
    region_seed_pairs and region_computation_state rows for each unique
    game-date so the frontend timeline can serve any past date without
    on-the-fly recomputation, then deletes the regular-season rows dated between
    game dates (``clear_off_date_snapshots``), which would otherwise shadow them.

    All data in the historical snapshots — seeding odds, weighted odds, W/L
    records, and tiebreaker inputs — are historically accurate at each snapshot
    date.  ``get_standings_for_region`` accepts a ``p_cutoff_date`` parameter
    and applies it to every aggregation (region W/L, overall W/L, head-to-head,
    capped point differential, and points-allowed).  ``fetch_completed_pairs``
    and ``fetch_remaining_pairs`` are likewise cutoff-date filtered.
    """
    if season is None:
        season = CURRENT_SEASON
    logger = get_run_logger()

    all_games = fetch_all_season_games(season)
    all_schools = fetch_all_season_schools(season)
    elo_cfg = EloConfig()
    prior_elo = with_predecessor_ratings(fetch_prior_season_elo(season - 1), season)
    elo_ratings, games_count, elo_snapshots = compute_elo_ratings(
        all_games, all_schools, elo_cfg, prior_ratings=prior_elo or None
    )
    rpi = compute_rpi(all_games)
    ms_schools = {s.school for s in all_schools}
    ms_elo_ratings = {k: v for k, v in elo_ratings.items() if k in ms_schools}
    ms_games_count = {k: v for k, v in games_count.items() if k in ms_schools}

    today = date.today()
    write_team_ratings(quote(ms_elo_ratings), quote(rpi), quote(ms_games_count), season, as_of_date=today)
    n_snap = write_elo_game_date_snapshots(
        quote(elo_snapshots), season, skip_date=today, known_schools=quote(ms_schools)
    )
    logger.info("Wrote %d Elo game-date snapshot rows for season %d", n_snap, season)

    initial_ratings = initial_elo_ratings(all_schools, elo_cfg, prior_elo or None)
    n_pregame = write_pregame_probabilities(
        quote(all_games), quote(elo_snapshots), quote(initial_ratings), season, elo_cfg
    )
    logger.info("Wrote pregame_prob for %d game rows", n_pregame)

    if not elo_snapshots:
        logger.info("No game-date snapshots — nothing to backfill.")
        return True

    snap_dates = [snap[0] for snap in elo_snapshots]

    logger.info("Backfilling region standings for %d game dates", len(snap_dates))

    def _ratings_at_cutoff(cutoff: date) -> dict[str, float]:
        """Return Elo ratings as of cutoff by finding the last snapshot on or before it."""
        idx = bisect.bisect_right(snap_dates, cutoff) - 1
        return elo_snapshots[idx][1] if idx >= 0 else elo_ratings

    all_class_regions = fetch_class_regions(season)
    playoff_starts = fetch_playoff_start_dates(season)
    # Each region's last results, reused on a date where what they're worked out from hasn't changed.
    reuse = Reuse()

    worked = 0
    for cutoff_date in snap_dates:
        if from_date is not None and cutoff_date < from_date:
            continue
        if superseded_after is not None and recompute_superseded(season, superseded_after):
            logger.info("A newer correction was approved for %d; stopping before %s to start over", season, cutoff_date)
            return False
        # From a class's first playoff game on, its dates are written by the
        # playoff bracket update below; snapshots computed here would ignore
        # the playoff results and overwrite (or shadow) the playoff-aware rows.
        in_playoffs = classes_in_playoffs(playoff_starts, cutoff_date)
        class_regions = {c: regions for c, regions in all_class_regions.items() if c not in in_playoffs}
        if not class_regions:
            continue
        logger.info("Backfilling region standings/scenarios for %s", cutoff_date)
        worked += 1
        ratings_at = _ratings_at_cutoff(cutoff_date)
        q_ratings_at = quote(ratings_at)

        # Phase 1: seeding odds per region.  Pass ratings_at and empty snapshots
        # so win probability for remaining games uses cutoff-date ratings only.
        seeding: dict[tuple[int, int], RegionSeedingData] = {}
        for c, regions in class_regions.items():
            for r in regions:
                seeding[(c, r)] = get_region_seeding_odds(
                    c,
                    r,
                    season,
                    elo_ratings=q_ratings_at,
                    elo_snapshots=quote([]),
                    elo_config=elo_cfg,
                    cutoff_date=cutoff_date,
                    reuse=quote(reuse),
                )

        # Build per-class matchup probability functions from cutoff-date ratings.
        matchup_fns: dict[int, MatchupProbFn] = {}
        for c, regions in class_regions.items():
            class_weighted_odds = {r: seeding[(c, r)].odds_weighted for r in regions}
            matchup_fns[c] = make_matchup_prob_fn(ratings_at, class_weighted_odds, elo_cfg)

        # Phase 2: bracket/home odds and write all results with as_of_date=cutoff_date.
        for c, regions in class_regions.items():
            playoff_odds = class_playoff_odds(c, season, {r: seeding[(c, r)] for r in regions}, regions, matchup_fns[c])
            for r in regions:
                get_region_finish_scenarios(
                    c,
                    r,
                    season,
                    quote(seeding[(c, r)]),
                    matchup_fns[c],
                    as_of_date=cutoff_date,
                    reuse=quote(reuse),
                    return_atoms=False,
                    class_odds=quote(playoff_odds),
                )

    logger.info(
        "Reused odds for %d region-dates (worked out %d, %d of those re-weighted from the last date's "
        "standings) and scenarios for %d (worked out %d)",
        reuse.reused["odds"],
        reuse.worked_out["odds"],
        reuse.reused["standings"],
        reuse.reused["scenarios"],
        reuse.worked_out["scenarios"],
    )

    # The daily rows between game dates would shadow what was just written.
    deleted = clear_off_date_snapshots(season, snap_dates, playoff_starts, today)
    logger.info("Cleared regular-season snapshots dated off the game dates: %s", deleted)

    # Last, so every playoff date ends with playoff-aware rows no matter what
    # this backfill (or an earlier run) wrote.
    if playoff_starts:
        run_playoff_bracket_update(season)

    logger.info("Backfill complete for season %d: %d dates processed", season, worked)
    return True


def recompute_superseded(season: int, requested_at: datetime) -> bool:
    """Whether a correction for *season* was approved after *requested_at* (see ``recompute_requests``)."""
    with get_database_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT requested_at > %s FROM recompute_requests WHERE season = %s", (requested_at, season))
        row = cur.fetchone()
    return bool(row and row[0])


# Stored with the scenarios but not compared when explanations are refreshed: the odds (worked out
# with each game's win chance, which isn't needed to rebuild the scenarios) and the explanations.
_NOT_COMPARED = ("p", "p_weighted", "explanation")
# Fields scenarios no longer carry: older snapshots still store them (always null), so they aren't
# compared, and a refresh writes the scenarios back without them.
_RETIRED = ("tiebreaker_groups", "coinflip_groups")


def refreshed_scenarios(
    stored: list[dict], teams: list[str], completed: list[CompletedGame], remaining: list[RemainingGame]
) -> list[dict] | None:
    """A snapshot's stored scenarios (*stored*, as ``serialize_complete_scenarios`` wrote them) with
    each one's "why this order" explanation worked out again from the games, and nothing else changed.

    Returns None when the scenarios rebuilt from *completed* and *remaining* aren't the stored ones
    (their numbers, conditions or finishes differ): those games aren't the ones the snapshot was
    computed from, or the scenarios have changed since, so it needs a full recomputation instead.
    """
    fresh = json.loads(
        json.dumps(serialize_complete_scenarios(enumerate_division_scenarios(teams, completed, remaining)))
    )

    def compared(sc: dict) -> dict:
        """A scenario without what a refresh doesn't compare."""
        return {k: v for k, v in sc.items() if k not in _NOT_COMPARED + _RETIRED}

    if [compared(sc) for sc in stored] != [compared(sc) for sc in fresh]:
        return None
    return [
        {**{k: v for k, v in old.items() if k not in _RETIRED}, "explanation": new.get("explanation", [])}
        for old, new in zip(stored, fresh, strict=True)
    ]


@flow(name="Refresh Scenario Explanations")
@holds_update_lock
def refresh_scenario_explanations(season: int | None = None) -> dict[str, int]:
    """Work out again the "why this order" explanations stored with a season's scenario snapshots.

    For use after a change to how explanations are worded or labelled, instead of a full backfill:
    each stored snapshot with 1 to ``FULL_MARGINS_MAX_LEFT`` region games left (the only ones that
    carry explanations that depend on games still to play) has its scenarios rebuilt from the games
    as of its date (the games it stored as left to play, and every final game before them), and,
    when they match what is stored, only the explanations are written back: odds, standings,
    insights and brackets are left as they are. A snapshot whose rebuilt scenarios don't match is
    left alone and counted as ``mismatched`` (it needs the region scenarios pipeline or a backfill).
    """
    if season is None:
        season = CURRENT_SEASON
    logger = get_run_logger()
    # Only the snapshots that carry explanations, by key: a season's stored scenarios together run to
    # gigabytes once parsed (those with many games left list thousands), so each is loaded on its own.
    with get_database_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT class, region, as_of_date, jsonb_array_length(remaining_games) BETWEEN 1 AND %s "
                "FROM region_scenarios WHERE season = %s ORDER BY as_of_date, class, region",
                (FULL_MARGINS_MAX_LEFT, season),
            )
            keys = cur.fetchall()
    counts = {"refreshed": 0, "unchanged": 0, "mismatched": 0, "skipped": 0}
    teams_of: dict[tuple[int, int], list[str]] = {}
    for clazz, region, as_of, explained in keys:
        if not explained:
            counts["skipped"] += 1
            continue
        with get_database_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT remaining_games, complete_scenarios FROM region_scenarios "
                    "WHERE season = %s AND class = %s AND region = %s AND as_of_date = %s",
                    (season, clazz, region, as_of),
                )
                remaining_json, stored = cur.fetchone()
        remaining = deserialize_remaining_games(remaining_json or [])
        if not stored:
            counts["skipped"] += 1
            continue
        c, r = int(clazz), int(region)
        if (c, r) not in teams_of:
            teams_of[(c, r)] = fetch_region_teams.fn(c, r, season)
        teams = teams_of[(c, r)]
        left = {frozenset((g.a, g.b)) for g in remaining}
        completed = [
            g for g in fetch_completed_pairs.fn(teams, season, cutoff_date=as_of) if frozenset((g.a, g.b)) not in left
        ]
        new = refreshed_scenarios(stored, teams, completed, remaining)
        if new is None:
            logger.warning("%dA Region %d on %s: rebuilt scenarios don't match the stored ones; left as is", c, r, as_of)
            counts["mismatched"] += 1
            continue
        if new == stored:
            counts["unchanged"] += 1
            continue
        with get_database_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE region_scenarios SET complete_scenarios = %s "
                    "WHERE season = %s AND class = %s AND region = %s AND as_of_date = %s",
                    (Json(new), season, clazz, region, as_of),
                )
            conn.commit()
        counts["refreshed"] += 1
        logger.info("%dA Region %d on %s: explanations refreshed", c, r, as_of)
    logger.info("Scenario explanations for %d: %s", season, counts)
    return counts
