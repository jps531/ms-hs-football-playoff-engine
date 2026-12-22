"""Navigation and metadata endpoints: seasons, structure, teams, and the browser's client config."""

import os
from typing import Annotated, Any, Literal, LiteralString

from fastapi import APIRouter, HTTPException, Query, Request, Response
from psycopg import sql

from backend.api.db import get_conn
from backend.api.models.responses import (
    ChampionshipVenueModel,
    ClassStructure,
    ClientConfig,
    HelmetDesignModel,
    HelmetDetailModel,
    HelmetListItemModel,
    HelmetShellModel,
    LocationDetailModel,
    RegionSummary,
    RoadmapResponse,
    SeasonDatesResponse,
    SeasonModel,
    SeasonStructureResponse,
    TeamLogoModel,
    TeamModel,
)
from backend.api.routers.flags import features_for
from backend.api.turnstile import turnstile_site_key
from backend.helpers.api_helpers import (
    HELMET_DESIGNS_SELECT,
    HELMET_STATS_SELECT,
    build_helmet_from_fields,
    build_helmet_from_row,
    build_helmet_game_worn,
    build_helmet_stats_fields,
    build_roadmap_games,
    build_season_dates,
    load_championship_venue,
    load_home_venues,
    venue_distance_miles,
)
from backend.helpers.image_helpers import LogoProgram, LogoTreatment, LogoType, logo_url
from backend.helpers.logo_helpers import TEAM_LOGOS_SELECT, build_logo_from_row
from backend.helpers.query_helpers import and_join_conditions, require_school_exists
from backend.season import CURRENT_SEASON

router = APIRouter(prefix="/api/v1", tags=["meta"])
_404: dict[int | str, dict[str, Any]] = {404: {"description": "Not found"}}


def _row_to_team_model(r) -> TeamModel:
    """Map a schools_effective/school_seasons join row to a TeamModel."""
    return TeamModel(
        school=r[0],
        display_name=r[1],
        season=r[2],
        class_=r[3],
        region=r[4],
        city=r[5] or "",
        mascot=r[6] or "",
        primary_color=r[7] or "",
        secondary_color=r[8] or "",
        logo_primary=logo_url(r[9] or ""),
        logo_secondary=logo_url(r[10] or ""),
        logo_tertiary=logo_url(r[11] or ""),
        latitude=r[12],
        longitude=r[13],
        zip=r[14],
        secondary_color_hex=r[15],
        color_variants=r[16],
        helmet_url=logo_url(r[17]) if r[17] else None,
        helmet_left_url=logo_url(r[18]) if len(r) > 18 and r[18] else None,
        helmet_right_url=logo_url(r[19]) if len(r) > 19 and r[19] else None,
    )


# The team's default helmet image for its season, resolved in the same order as
# GET /teams/{team}/helmets/resolved (the design that's the default in the season, else
# the most recently introduced one), drawn on the shell that season shows
# (helmet_shell_for_season: the year rule, else the nearest shell the design has). Prefers the
# right-side view, which faces toward a team name set to its right; falls back to the left-side
# view. The two views on their own too (either may be missing), for a matchup's helmets facing
# each other.
_RESOLVED_HELMET_JOIN: LiteralString = """
    LEFT JOIN LATERAL (
        SELECT COALESCE(sh.image_right, sh.image_left) AS helmet_image,
               sh.image_left AS helmet_left, sh.image_right AS helmet_right
        FROM helmet_designs hd
        LEFT JOIN helmet_design_shells sh
          ON sh.design_id = hd.id AND sh.shell = helmet_shell_for_season(hd.id, ss.season)
        WHERE hd.school = s.school
          AND helmet_covers_season(hd.years_worn, hd.year_first_worn, hd.year_last_worn, ss.season)
        ORDER BY helmet_primary_in_season(hd.primary_years, ss.season) DESC, hd.year_first_worn DESC
        LIMIT 1
    ) h ON TRUE
"""


# A team's look in its season (``ss.season``): a past look (school_looks_effective) covering it, else
# its look now. Its logos: an override always (as before); else the team_logos row covering the
# season; else none when the school has logos by season but none then, or has a past look then (never
# a logo it didn't use that year); else its logo now. Only the school-wide mark for light backgrounds
# (program 'athletics', treatment 'standard') is the site's logo: a football or inverse logo never shows.
_SEASON_LOOK_JOIN: LiteralString = """
    LEFT JOIN LATERAL (
        SELECT l.mascot, l.primary_color, l.secondary_color, l.secondary_color_hex, l.color_variants
        FROM school_looks_effective l
        WHERE l.school = s.school AND logo_covers_season(l.first_season, l.last_season, ss.season)
        ORDER BY l.first_season DESC NULLS LAST
        LIMIT 1
    ) lk ON TRUE
"""


# The site's logos among a school's team_logos rows (tl): image_helpers.SITE_LOGO_PROGRAM/_TREATMENT.
_SITE_LOGO: LiteralString = "tl.program = 'athletics' AND tl.treatment = 'standard'"


def _season_logo(kind: LiteralString) -> LiteralString:
    """The SQL for a team's *kind* logo ("primary", "secondary", "tertiary") in its season."""
    return (
        "COALESCE(NULLIF(s.overrides->>'logo_"
        + kind
        + "', ''), (SELECT tl.image_url FROM team_logos tl WHERE tl.school = s.school AND tl.logo_type = '"
        + kind
        + "' AND "
        + _SITE_LOGO
        + " AND logo_covers_season(tl.year_start, tl.year_end, ss.season)"
        " ORDER BY tl.is_primary DESC, tl.year_start DESC NULLS LAST LIMIT 1),"
        " CASE WHEN lk.mascot IS NOT NULL OR lk.primary_color IS NOT NULL OR EXISTS (SELECT 1 FROM team_logos tl"
        " WHERE tl.school = s.school AND tl.logo_type = '"
        + kind
        + "' AND "
        + _SITE_LOGO
        + ") THEN '' ELSE s.logo_"
        + kind
        + " END)"
    )


_LOOKED = "(lk.mascot IS NOT NULL OR lk.primary_color IS NOT NULL)"
_SEASON_LOOK_COLUMNS: LiteralString = (
    f"CASE WHEN {_LOOKED} THEN lk.mascot ELSE s.mascot END, "
    f"CASE WHEN {_LOOKED} THEN lk.primary_color ELSE s.primary_color END, "
    f"CASE WHEN {_LOOKED} THEN lk.secondary_color ELSE s.secondary_color END, "
    + _season_logo("primary")
    + ", "
    + _season_logo("secondary")
    + ", "
    + _season_logo("tertiary")
)
_SEASON_LOOK_COLORS: LiteralString = (
    f"CASE WHEN {_LOOKED} THEN lk.secondary_color_hex ELSE s.secondary_color_hex END, "
    f"CASE WHEN {_LOOKED} THEN lk.color_variants ELSE s.color_variants END"
)


@router.get("/seasons")
async def list_seasons(every: bool = Query(False, alias="all")) -> list[SeasonModel]:
    """Return the seasons with a schedule: schools enrolled and at least one game, newest first.

    The site takes the first as the current season, so the list stops at the season the site treats as
    current (``backend/season.py``): a later season's regions or schedule can be loaded ahead of time
    without changing readers' pages. *all*: every season with a schedule, later ones too (``/moderate``).
    """
    async with get_conn() as conn:
        rows = await conn.execute(
            "SELECT DISTINCT ss.season FROM school_seasons ss"
            " WHERE EXISTS (SELECT 1 FROM games g WHERE g.season = ss.season)"
            " AND (%s OR ss.season <= %s) ORDER BY ss.season DESC",
            (every, CURRENT_SEASON),
        )
        return [SeasonModel(season=r[0]) async for r in rows]


@router.get("/seasons/{season}/structure", responses=_404)
async def get_season_structure(season: int) -> SeasonStructureResponse:
    """Return all classes and regions with team counts for *season*."""
    async with get_conn() as conn:
        rows = await conn.execute(
            """
            SELECT class, region, COUNT(*) AS team_count
            FROM school_seasons
            WHERE season = %s AND region IS NOT NULL
            GROUP BY class, region
            ORDER BY class, region
            """,
            (season,),
        )
        by_class: dict[int, list[RegionSummary]] = {}
        async for class_, region, team_count in rows:
            by_class.setdefault(class_, []).append(RegionSummary(region=region, team_count=team_count))

    if not by_class:
        raise HTTPException(status_code=404, detail=f"Season {season} not found")

    classes = [ClassStructure(class_=c, regions=regions) for c, regions in sorted(by_class.items())]
    return SeasonStructureResponse(season=season, classes=classes)


@router.get("/seasons/{season}/dates", responses=_404)
async def get_season_dates(
    season: int,
    class_: Annotated[int | None, Query(alias="class", ge=1, le=7)] = None,
) -> SeasonDatesResponse:
    """Return the notable game dates for *season*, for a timeline scrubber.

    Pass ``class`` to scope ``round``/``week`` to one classification and
    resolve them unambiguously — 1A-4A and 5A-7A run offset playoff
    schedules, so a date can otherwise be a playoff date for one group of
    classes and still regular season for another (see ``SeasonDateEntry``).
    """
    # Every class is read even when one is requested: week numbers come from
    # the statewide schedule, so they agree across classes.
    query = (
        "SELECT g.date, g.round, ss.class, g.school, g.opponent "
        "FROM games_effective g "
        "JOIN school_seasons ss ON g.school = ss.school AND g.season = ss.season "
        "WHERE g.season = %s"
    )

    async with get_conn() as conn:
        rows = await conn.execute(query, [season])
        game_rows = [tuple(r) async for r in rows]

    if not game_rows or (class_ is not None and not any(r[2] == class_ for r in game_rows)):
        raise HTTPException(status_code=404, detail=f"Season {season} not found")

    return SeasonDatesResponse(season=season, dates=build_season_dates(game_rows, class_filter=class_))


@router.get("/teams")
async def list_teams(
    season: Annotated[int, Query()],
    class_: Annotated[int | None, Query(alias="class")] = None,
    region: Annotated[int | None, Query()] = None,
) -> list[TeamModel]:
    """Return teams for *season*, optionally filtered by class and region."""
    # Inactive schools (closed, merged, or not fielding a team) stay out of the
    # public list, matching the standings endpoints.
    conditions: list[LiteralString] = ["ss.season = %s", "ss.is_active"]
    params: list = [season]
    if class_ is not None:
        conditions.append("ss.class = %s")
        params.append(class_)
    if region is not None:
        conditions.append("ss.region = %s")
        params.append(region)

    where_clause = and_join_conditions(conditions)
    query = sql.SQL(
        """
        SELECT s.school, s.display_name, ss.season, ss.class, ss.region,
               s.city, """
        + _SEASON_LOOK_COLUMNS
        + """,
               s.latitude, s.longitude, s.zip, """
        + _SEASON_LOOK_COLORS
        + """, h.helmet_image, h.helmet_left, h.helmet_right
        FROM schools_effective s
        JOIN school_seasons ss ON s.school = ss.school
        """
        + _RESOLVED_HELMET_JOIN
        + _SEASON_LOOK_JOIN
        + """
        WHERE {}
        ORDER BY ss.class, ss.region, s.school
    """
    ).format(where_clause)
    async with get_conn() as conn:
        rows = await conn.execute(query, params)
        return [_row_to_team_model(r) async for r in rows]


@router.get("/teams/{team}", responses=_404)
async def get_team(team: str, season: Annotated[int, Query()]) -> TeamModel:
    """Return metadata for a single *team* in *season*."""
    async with get_conn() as conn:
        row = await conn.execute(
            """
            SELECT s.school, s.display_name, ss.season, ss.class, ss.region,
                   s.city, """
            + _SEASON_LOOK_COLUMNS
            + """,
                   s.latitude, s.longitude, s.zip, """
            + _SEASON_LOOK_COLORS
            + """, h.helmet_image, h.helmet_left, h.helmet_right
            FROM schools_effective s
            JOIN school_seasons ss ON s.school = ss.school
            """
            + _RESOLVED_HELMET_JOIN
            + _SEASON_LOOK_JOIN
            + """
            WHERE s.school = %s AND ss.season = %s
            """,
            (team, season),
        )
        r = await row.fetchone()

    if r is None:
        raise HTTPException(status_code=404, detail=f"Team '{team}' not found for season {season}")

    return _row_to_team_model(r)


_HELMET_SELECT = HELMET_DESIGNS_SELECT


@router.get("/teams/{team}/helmets", responses=_404)
async def list_team_helmets(
    team: str,
    year: Annotated[int | None, Query()] = None,
) -> list[HelmetDesignModel]:
    """Return all helmet designs for *team*, optionally filtered to designs worn in *year*."""
    conditions: list[LiteralString] = ["school = %s"]
    params: list = [team]
    if year is not None:
        conditions.append("year_first_worn <= %s AND (year_last_worn IS NULL OR year_last_worn >= %s)")
        params.extend([year, year])

    where_clause = and_join_conditions(conditions)
    query = sql.SQL(_HELMET_SELECT + " WHERE {} ORDER BY year_first_worn").format(where_clause)

    async with get_conn() as conn:
        rows = await conn.execute(query, params)
        results = [build_helmet_from_row(r) async for r in rows]

    if not results and year is None:
        async with get_conn() as conn:
            await require_school_exists(conn, team)

    return results


@router.get("/teams/{team}/helmets/resolved", responses=_404)
async def resolve_team_helmet(
    team: str,
    season: Annotated[int, Query(ge=1980, le=2040)],
) -> HelmetDesignModel | None:
    """Resolve the default helmet design to display for *team* in *season*.

    Fallback order: the school's default design in *season* (``primary_years``), else
    the most recently introduced design covering *season*, else ``null``. "Covering
    *season*" respects non-contiguous wear (``years_worn``) via
    ``helmet_covers_season()`` when set, not just the year_first_worn/
    year_last_worn outer bound. Does not consider per-game assignments —
    those are explicit on each game row (``GET /games``'s ``helmet_a``/
    ``helmet_b``) and take precedence over this endpoint when present; callers
    should only fall back here when a game has no explicit assignment, or for
    contexts (team headers) with no single game.
    """
    async with get_conn() as conn:
        await require_school_exists(conn, team)

        query = sql.SQL(
            HELMET_DESIGNS_SELECT
            + " WHERE school = %s AND helmet_covers_season(years_worn, year_first_worn, year_last_worn, %s)"
            + " ORDER BY helmet_primary_in_season(primary_years, %s) DESC, year_first_worn DESC LIMIT 1"
        )
        row = await (await conn.execute(query, (team, season, season))).fetchone()

    return build_helmet_from_fields(*row) if row is not None else None


@router.get("/teams/{team}/logos", responses=_404)
async def list_team_logos(
    team: str,
    logo_type: Annotated[LogoType | None, Query()] = None,
    year: Annotated[int | None, Query()] = None,
    program: Annotated[LogoProgram | None, Query()] = None,
    treatment: Annotated[LogoTreatment | None, Query()] = None,
) -> list[TeamLogoModel]:
    """Return logo asset history for *team*, optionally filtered by logo_type, year,
    program and/or treatment, sorted by program, treatment, logo_type, then year_start.

    Mirrors GET /teams/{team}/helmets: ``year`` uses the same simplified
    outer-bound check the helmet endpoint uses (year_start <= year AND
    (year_end IS NULL OR year_end >= year)), not the full logo_covers_season
    — currently equivalent since logos have no non-contiguous-span case, but
    this is "the" documented semantics for that filter.
    """
    conditions: list[LiteralString] = ["school = %s"]
    params: list = [team]
    if logo_type is not None:
        conditions.append("logo_type = %s")
        params.append(logo_type)
    if year is not None:
        conditions.append("(year_start IS NULL OR year_start <= %s) AND (year_end IS NULL OR year_end >= %s)")
        params.extend([year, year])
    if program is not None:
        conditions.append("program = %s")
        params.append(program)
    if treatment is not None:
        conditions.append("treatment = %s")
        params.append(treatment)

    where_clause = and_join_conditions(conditions)
    query = sql.SQL(TEAM_LOGOS_SELECT + " WHERE {} ORDER BY program, treatment, logo_type, year_start").format(
        where_clause
    )

    async with get_conn() as conn:
        rows = await conn.execute(query, params)
        results = [build_logo_from_row(r) async for r in rows]

    if not results and year is None and logo_type is None and program is None and treatment is None:
        async with get_conn() as conn:
            await require_school_exists(conn, team)

    return results


@router.get("/teams/{team}/logos/resolved", responses=_404)
async def resolve_team_logo(
    team: str,
    season: Annotated[int, Query(ge=1980, le=2040)],
    logo_type: Annotated[LogoType, Query()] = "primary",
    program: Annotated[LogoProgram, Query()] = "athletics",
    treatment: Annotated[LogoTreatment, Query()] = "standard",
) -> TeamLogoModel | None:
    """Resolve the logo asset to display for *team*/*logo_type* in *season*, among its
    *program*/*treatment* logos (by default the school-wide mark for light backgrounds,
    the one the site shows).

    Fallback order: the row that is both is_primary and covers *season* via
    logo_covers_season(), else the row with the most recent year_start that
    covers *season*, else null. year_start is nullable (unlike helmets'
    NOT NULL year_first_worn), so the ORDER BY needs NULLS LAST — otherwise
    Postgres's default NULLS FIRST for DESC would put the unbounded-past
    ("current") row ahead of more specific historical matches, inverting the
    intended preference.
    """
    async with get_conn() as conn:
        await require_school_exists(conn, team)

        query = sql.SQL(
            TEAM_LOGOS_SELECT
            + " WHERE school = %s AND logo_type = %s AND program = %s AND treatment = %s"
            + " AND logo_covers_season(year_start, year_end, %s)"
            + " ORDER BY is_primary DESC, year_start DESC NULLS LAST LIMIT 1"
        )
        row = await (await conn.execute(query, (team, logo_type, program, treatment, season))).fetchone()

    return build_logo_from_row(row) if row is not None else None


@router.get("/teams/{team}/roadmap", responses=_404)
async def get_team_roadmap(team: str, season: Annotated[int, Query(ge=1980, le=2040)]) -> RoadmapResponse:
    """Return *team*'s full-season roadmap for *season* (regular season plus playoffs) with the
    straight-line distance traveled for each game, plus cumulative and championship-venue mileage.

    Home games always show ``distance_miles: 0`` (no travel). Away games resolve to an explicit
    venue on record, else fall back to the opponent's home venue (same campus-coordinate fallback
    as ``load_home_venues``). Neutral games only get a distance when the game has an explicit venue
    on record — no team's campus is a reasonable stand-in for a true neutral site — except the
    championship game, whose venue is resolved from the season/class's known championship venue.
    ``championship_distance_miles`` is computed the same way, independent of whether *team* has
    actually reached (or is scheduled for) the championship game. Regular-season games have
    ``round: null``.
    """
    async with get_conn() as conn:
        clazz_row = await (
            await conn.execute("SELECT class FROM school_seasons WHERE school = %s AND season = %s", (team, season))
        ).fetchone()
        if clazz_row is None:
            raise HTTPException(status_code=404, detail=f"Team '{team}' not found for season {season}")
        clazz = clazz_row[0]

        venues = await load_home_venues(conn)
        team_venue = venues.get(team)

        game_rows = await conn.execute(
            """
            SELECT g.round, g.date, g.opponent, g.location,
                   location_name_on(COALESCE(l.id, cvl.id), g.game_date), COALESCE(l.city, cvl.city),
                   COALESCE(l.latitude, cvl.latitude), COALESCE(l.longitude, cvl.longitude)
            FROM games_effective g
            JOIN school_seasons ss ON ss.school = g.school AND ss.season = g.season
            LEFT JOIN locations l ON g.location_id = l.id
            LEFT JOIN championship_venues cv
              ON g.round = 'Championship Game' AND cv.season = g.season AND cv.class = ss.class
            LEFT JOIN locations cvl ON cvl.id = cv.location_id
            WHERE g.school = %s AND g.season = %s
            ORDER BY g.date
            """,
            (team, season),
        )

        games, total_miles = build_roadmap_games([r async for r in game_rows], team_venue, venues)

        championship_venue = await load_championship_venue(conn, season, clazz)

    return RoadmapResponse(
        school=team,
        season=season,
        games=games,
        total_miles=total_miles,
        championship_distance_miles=venue_distance_miles(team_venue, championship_venue),
    )


@router.get("/helmet-shells")
async def list_helmet_shells() -> list[HelmetShellModel]:
    """The helmet shells (models), oldest first, each with the seasons the site shows it in for a
    high school: Classic through 2008, Speed 2009-2018, Speedflex from 2019. A season shows that
    shell, or the nearest shell the design has, the earlier one on a tie. Shells the year rule never
    picks have null seasons."""
    async with get_conn() as conn:
        rows = await conn.execute(
            """
            SELECT hs.shell, hs.name, r.first_season, r.last_season
            FROM helmet_shells hs
            LEFT JOIN helmet_shell_rules r ON r.shell = hs.shell AND r.level = 'high_school'
            ORDER BY hs.sort_order
            """
        )
        return [
            HelmetShellModel(shell=shell, name=name, first_season=first, last_season=last)
            async for shell, name, first, last in rows
        ]


@router.get("/helmets")
async def list_helmets(
    team: Annotated[str | None, Query()] = None,
    color: Annotated[str | None, Query()] = None,
    finish: Annotated[str | None, Query()] = None,
    tag: Annotated[str | None, Query()] = None,
    sort: Annotated[Literal["created_at"] | None, Query()] = None,
) -> list[HelmetListItemModel]:
    """Return helmet designs across all teams with optional filters, badged with
    a win/loss ``stats`` object (games with an explicit assignment only —
    never inferred). ``sort=created_at`` orders newest-added first; otherwise
    ordered by school, then year introduced."""
    conditions: list[LiteralString] = []
    params: list = []
    if team is not None:
        conditions.append("hd.school = %s")
        params.append(team)
    if color is not None:
        conditions.append("hd.color ILIKE %s")
        params.append(color)
    if finish is not None:
        conditions.append("hd.finish ILIKE %s")
        params.append(finish)
    if tag is not None:
        conditions.append("%s = ANY(hd.tags)")
        params.append(tag)

    order_by = "hd.created_at DESC" if sort == "created_at" else "hd.school, hd.year_first_worn"
    if conditions:
        where_clause = and_join_conditions(conditions)
        query = sql.SQL(HELMET_STATS_SELECT + " WHERE {} ORDER BY " + order_by).format(where_clause)
    else:
        query = sql.SQL(HELMET_STATS_SELECT + " ORDER BY " + order_by)

    async with get_conn() as conn:
        rows = await conn.execute(query, params)
        return [HelmetListItemModel(**build_helmet_stats_fields(*r)) async for r in rows]


@router.get("/helmets/{design_id}", responses=_404)
async def get_helmet_detail(design_id: int) -> HelmetDetailModel:
    """Return a single helmet design with full stats and the games it was worn in.

    Stats count only games with an explicit ``helmet_design_id`` assignment —
    games where the design would merely be inferred as the team's primary are
    never counted. ``games_played`` is the school's total final games across
    the seasons this design spans (see ``helmet_covers_season``), so the UI
    can render e.g. "6–1 in 7 tracked games (of 11 played)"."""
    async with get_conn() as conn:
        row = await (await conn.execute(HELMET_STATS_SELECT + " WHERE hd.id = %s", (design_id,))).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail=f"Helmet design {design_id} not found")

        games_rows = await conn.execute(
            """
            SELECT school, date, opponent, points_for, points_against, result, round
            FROM games_effective
            WHERE helmet_design_id = %s
            ORDER BY date
            """,
            (design_id,),
        )
        games_worn = [build_helmet_game_worn(r) async for r in games_rows]

    return HelmetDetailModel(**build_helmet_stats_fields(*row), games_worn=games_worn)


@router.get("/championships")
async def list_championships(
    season: Annotated[int | None, Query()] = None,
    class_: Annotated[int | None, Query(alias="class", ge=1, le=7)] = None,
) -> list[ChampionshipVenueModel]:
    """Return championship venue history, optionally filtered by season and/or class.

    Each entry's ``has_games`` is true when that season/class's Championship Game has
    been imported into ``games`` (so the UI can link through to the game page);
    pre-import seasons return ``has_games: false`` and render as pure almanac entries.
    ``kickoff`` is when the game starts, when known: a moderator's ``kickoff_time`` override on
    its rows, else ``championship_venues.kickoff``. (A row's own ``kickoff_time`` isn't used: AHSFHS
    gives none, and a row added from a score report holds the time it was added.)
    """
    conditions: list[LiteralString] = []
    params: list = []
    if season is not None:
        conditions.append("cv.season = %s")
        params.append(season)
    if class_ is not None:
        conditions.append("cv.class = %s")
        params.append(class_)

    query = """
        SELECT cv.season, cv.class, l.id, location_name_on(l.id, championship_day(cv.season, cv.kickoff)),
               l.city, l.home_team, l.latitude, l.longitude,
               EXISTS (
                 SELECT 1 FROM games g
                 JOIN school_seasons ss ON ss.school = g.school AND ss.season = g.season
                 WHERE g.season = cv.season AND ss.class = cv.class AND g.round = 'Championship Game'
               ) AS has_games,
               COALESCE(
                 (SELECT (g.overrides->>'kickoff_time')::timestamptz FROM games g
                  JOIN school_seasons ss ON ss.school = g.school AND ss.season = g.season
                  WHERE g.season = cv.season AND ss.class = cv.class AND g.round = 'Championship Game'
                    AND g.overrides ? 'kickoff_time'
                  LIMIT 1),
                 cv.kickoff
               ) AS kickoff
        FROM championship_venues cv
        JOIN locations l ON l.id = cv.location_id
    """
    if conditions:
        query += " WHERE " + " AND ".join(conditions)
    query += " ORDER BY cv.season DESC, cv.class"

    async with get_conn() as conn:
        rows = await conn.execute(query, params)
        return [
            ChampionshipVenueModel(
                season=r[0],
                class_=r[1],
                location=LocationDetailModel(id=r[2], name=r[3], city=r[4], home_team=r[5], latitude=r[6], longitude=r[7]),
                has_games=r[8],
                kickoff=r[9],
            )
            async for r in rows
        ]


@router.get("/client-config")
async def get_client_config(request: Request, response: Response) -> ClientConfig:
    """Return the public keys the site's pages need: Turnstile's site key, the moderation page's Auth0 app,
    the Swagger UI path when this environment serves it, the PostHog project visit counts go to, the PostHog
    dashboards linked for the owner on /moderate, and the feature flags on for this viewer.

    Nothing here is secret; a value is null when that feature isn't set up on this server. The flags differ
    for the owner's browser, so the answer is never stored by a browser or cache.
    """
    response.headers["Cache-Control"] = "no-store"
    return ClientConfig(
        features=await features_for(request),
        api_docs_url=request.app.docs_url,
        turnstile_site_key=turnstile_site_key(),
        auth0_domain=os.getenv("AUTH0_DOMAIN") or None,
        auth0_audience=os.getenv("AUTH0_AUDIENCE") or None,
        auth0_client_id=os.getenv("AUTH0_SPA_CLIENT_ID") or None,
        posthog_key=os.getenv("POSTHOG_PROJECT_KEY") or None,
        posthog_dashboard_url=os.getenv("POSTHOG_DASHBOARD_URL") or None,
        posthog_activity_url=os.getenv("POSTHOG_ACTIVITY_URL") or None,
    )
