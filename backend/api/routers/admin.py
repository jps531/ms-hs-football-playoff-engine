"""Admin endpoints for season setup and data maintenance."""

import asyncio
import logging
import re
from datetime import date as date_type
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg import sql
from psycopg.errors import UniqueViolation
from psycopg.types.json import Json

from backend.api.auth import require_moderator
from backend.api.db import get_conn
from backend.api.models.requests import (
    AssignChampionshipVenueRequest,
    BulkRecomputeColorsRequest,
    CreateHelmetDesignRequest,
    CreateLocationRequest,
    CreateSchoolLookRequest,
    CreateTeamLogoRequest,
    GameOverrideField,
    LocationOverrideField,
    PatchHelmetDesignRequest,
    PatchLocationRequest,
    PatchSchoolSeasonRequest,
    PatchTeamLogoRequest,
    SchoolLookOverrideField,
    SchoolOverrideField,
    SetChampionshipKickoffRequest,
    SetGameHelmetRequest,
    SetGameOverrideRequest,
    SetLocationOverrideRequest,
    SetSchoolLookOverrideRequest,
    SetSchoolOverrideRequest,
    UpsertSchoolSeasonRequest,
)
from backend.api.models.responses import (
    AdminSchoolModel,
    AssignChampionshipVenueResult,
    BulkColorRecomputeResult,
    ChampionshipGameRow,
    ChampionshipVenueAssignment,
    ColorVariantsRecomputeResult,
    HelmetDesignModel,
    LocationDetailModel,
    LocationModel,
    OverrideAuditRow,
    SchoolLookModel,
    TeamLogoModel,
    TeamModel,
)
from backend.api.routers.meta import (
    _RESOLVED_HELMET_JOIN,
    _SEASON_LOOK_COLORS,
    _SEASON_LOOK_COLUMNS,
    _SEASON_LOOK_JOIN,
    _row_to_team_model,
)
from backend.helpers import helmet_seasons
from backend.helpers.api_helpers import (
    HELMET_DESIGNS_SELECT,
    build_helmet_from_row,
    current_season,
    default_classes_for_season,
)
from backend.helpers.color_variants import _build_blob, recompute_color_variants
from backend.helpers.image_helpers import HelmetShell, delete_r2, image_base_url
from backend.helpers.logo_helpers import TEAM_LOGOS_SELECT, build_logo_from_row, sync_logo_cache
from backend.helpers.query_helpers import (
    build_set_clause,
    require_game_exists,
    require_helmet_design_exists,
    require_location_exists,
    require_nonempty_update,
    require_school_exists,
    resolve_location_by_name_or_team,
    validate_override_field,
    validate_submission_for_helmet_link,
    validate_submission_for_logo_asset,
)
from backend.helpers.query_helpers import upsert_school_season as upsert_school_season_row

_log = logging.getLogger(__name__)

# Valid field sets for DELETE path param validation
_SCHOOL_OVERRIDE_FIELDS = frozenset(SchoolOverrideField.__args__)  # type: ignore[attr-defined]
_GAME_OVERRIDE_FIELDS = frozenset(GameOverrideField.__args__)  # type: ignore[attr-defined]
_LOCATION_OVERRIDE_FIELDS = frozenset(LocationOverrideField.__args__)  # type: ignore[attr-defined]
_LOOK_OVERRIDE_FIELDS = frozenset(SchoolLookOverrideField.__args__)  # type: ignore[attr-defined]

# School override fields that feed color_variants — writing one of these must trigger a recompute.
_COLOR_HEX_OVERRIDE_FIELDS = frozenset({"primary_color_hex", "secondary_color_hex"})

_HELMET_SELECT = HELMET_DESIGNS_SELECT + " WHERE id = %s"
_TEAM_LOGO_SELECT = TEAM_LOGOS_SELECT + " WHERE id = %s"


router = APIRouter(prefix="/api/v1/admin", tags=["admin"], dependencies=[Depends(require_moderator)])

_404: dict[int | str, dict[str, Any]] = {404: {"description": "Not found"}}
_409: dict[int | str, dict[str, Any]] = {409: {"description": "Conflict"}}


# ---------------------------------------------------------------------------
# Locations (read-only helper for the championship venue picker)
# ---------------------------------------------------------------------------


@router.get("/locations")
async def list_locations() -> list[LocationModel]:
    """Return all venues in the locations table, ordered by name."""
    async with get_conn() as conn:
        rows = await conn.execute("SELECT id, name, city, home_team FROM locations ORDER BY name")
        return [LocationModel(id=r[0], name=r[1], city=r[2], home_team=r[3]) async for r in rows]


# ---------------------------------------------------------------------------
# Championship venue assignment
# ---------------------------------------------------------------------------


@router.get("/venues")
async def list_venues_for_editing() -> list[dict[str, Any]]:
    """Every venue, by name, with its stored values (``base``: name, city, home team, coordinates) and
    its ``overrides`` (home team and coordinates can be overridden), for /moderate's Venues tab."""
    async with get_conn() as conn:
        rows = await conn.execute(
            "SELECT id, name, city, home_team, latitude, longitude, overrides FROM locations ORDER BY lower(name), id"
        )
        return [
            {
                "id": r[0],
                "base": {"name": r[1], "city": r[2], "home_team": r[3], "latitude": r[4], "longitude": r[5]},
                "overrides": r[6] or {},
            }
            async for r in rows
        ]


@router.post("/championship-venue", responses={404: {"description": "Not found"}, 409: {"description": "Conflict"}})
async def assign_championship_venue(
    body: AssignChampionshipVenueRequest,
    dry_run: Annotated[bool, Query()] = False,
) -> AssignChampionshipVenueResult:
    """Assign a venue to a season's championship game(s), independent of whether
    that season's Championship Game rows exist in ``games`` yet.

    ``location`` is resolved case-insensitively against ``locations.name`` or
    ``locations.home_team`` (exact match); if it matches zero locations this
    returns 404, if it matches more than one it returns 409 listing the
    conflicting names.

    If ``class`` is omitted, the venue is assigned to every class in the
    season: classes are read from ``school_seasons`` if that season has been
    set up, otherwise from the historical MHSAA class count for that year.

    On a match, this upserts ``championship_venues`` for the resolved
    class(es) — the source of truth, usable even before that season's games
    have been scraped — and also mirrors ``location_id``/``location='neutral'``
    onto any Championship Game rows that already exist in ``games``. Safe to
    re-run to correct a mistake or reflect a venue change.

    Pass ``?dry_run=true`` to preview affected rows without writing.
    """
    async with get_conn() as conn:
        location_id, location_name = await resolve_location_by_name_or_team(conn, body.location)

        if body.class_ is not None:
            classes = [body.class_]
        else:
            class_rows = await conn.execute(
                "SELECT DISTINCT class FROM school_seasons WHERE season = %s AND class IS NOT NULL ORDER BY class",
                (body.season,),
            )
            classes = [r[0] async for r in class_rows]
            if not classes:
                classes = default_classes_for_season(body.season)

        find_sql = """
            SELECT g.school, g.date, g.opponent, ss.class
            FROM games g
            JOIN school_seasons ss ON ss.school = g.school AND ss.season = g.season
            WHERE g.season = %s
              AND g.round = 'Championship Game'
              AND ss.class = ANY(%s)
            ORDER BY ss.class, g.date, g.school
        """
        game_rows = await conn.execute(find_sql, (body.season, classes))
        games = [ChampionshipGameRow(school=r[0], date=r[1], opponent=r[2], class_=r[3]) async for r in game_rows]

        if not dry_run:
            _log.info(
                "admin: assigning championship venue location_id=%s location=%s season=%s classes=%s games=%s",
                location_id,
                body.location,
                body.season,
                classes,
                len(games),
            )
            for clazz in classes:
                await conn.execute(
                    """
                    INSERT INTO championship_venues (season, class, location_id)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (season, class) DO UPDATE SET location_id = EXCLUDED.location_id
                    """,
                    (body.season, clazz, location_id),
                )
            for game in games:
                await conn.execute(
                    "UPDATE games SET location_id = %s, location = 'neutral' WHERE school = %s AND date = %s",
                    (location_id, game.school, game.date),
                )

    return AssignChampionshipVenueResult(
        season=body.season,
        location_id=location_id,
        location_name=location_name,
        classes=classes,
        games_updated=len(games),
        games=games,
        dry_run=dry_run,
    )


@router.put("/championship-venue/{season}/{clazz}/kickoff", responses=_404)
async def set_championship_kickoff(
    season: int, clazz: int, body: SetChampionshipKickoffRequest
) -> ChampionshipVenueAssignment:
    """Set (or, with null, clear) when *season*'s *clazz* championship game starts: the bracket shows it
    under the venue. The class needs its championship venue first (POST /championship-venue)."""
    async with get_conn() as conn:
        row = await (
            await conn.execute(
                """
                UPDATE championship_venues cv
                SET kickoff = (%s::timestamp AT TIME ZONE 'America/Chicago')
                FROM locations l
                WHERE cv.season = %s AND cv.class = %s AND l.id = cv.location_id
                RETURNING cv.season, cv.class, cv.location_id, l.name, cv.kickoff
                """,
                (body.kickoff, season, clazz),
            )
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"{season} {clazz}A has no championship venue; set one first")
    _log.info("admin: championship kickoff season=%s class=%s kickoff=%s", season, clazz, body.kickoff)
    return ChampionshipVenueAssignment(
        season=row[0], class_=row[1], location_id=row[2], location_name=row[3], kickoff=row[4]
    )


@router.get("/championship-venue")
async def list_championship_venues(
    season: Annotated[int | None, Query()] = None,
) -> list[ChampionshipVenueAssignment]:
    """Return all currently assigned championship venues, optionally filtered by season."""
    async with get_conn() as conn:
        sql_str = """
            SELECT cv.season, cv.class, cv.location_id, l.name, cv.kickoff
            FROM championship_venues cv
            JOIN locations l ON l.id = cv.location_id
        """
        params: list = []
        if season is not None:
            sql_str += " WHERE cv.season = %s"
            params.append(season)
        sql_str += " ORDER BY cv.season DESC, cv.class"
        rows = await conn.execute(sql_str, params)
        return [
            ChampionshipVenueAssignment(season=r[0], class_=r[1], location_id=r[2], location_name=r[3], kickoff=r[4])
            async for r in rows
        ]


# ---------------------------------------------------------------------------
# Override audit
# ---------------------------------------------------------------------------


@router.get("/overrides")
async def list_all_overrides() -> list[OverrideAuditRow]:
    """Return all active manual overrides across schools, locations, and games."""
    async with get_conn() as conn:
        rows = await conn.execute("SELECT source, key, value FROM list_overrides()")
        return [OverrideAuditRow(source=r[0], key=r[1], value=r[2]) async for r in rows]


# ---------------------------------------------------------------------------
# School overrides
# ---------------------------------------------------------------------------


@router.put("/schools/{school}/overrides", responses=_404)
async def set_school_override(school: str, body: SetSchoolOverrideRequest) -> OverrideAuditRow:
    """Set a manual override on a school field. Wins over pipeline-written values via schools_effective."""
    async with get_conn() as conn:
        await require_school_exists(conn, school)
        await conn.execute("SELECT set_school_override(%s, %s, %s)", (school, body.field, body.value))
        if body.field in _COLOR_HEX_OVERRIDE_FIELDS:
            await recompute_color_variants(conn, school)
    _log.info("admin: set school override school=%s field=%s", school, body.field)
    return OverrideAuditRow(source=f"school:{school}", key=body.field, value=body.value)


@router.delete("/schools/{school}/overrides/{field}", status_code=204, responses=_404)
async def clear_school_override(school: str, field: str) -> None:
    """Remove a manual override from a school field, restoring the pipeline-written value."""
    validate_override_field(field, _SCHOOL_OVERRIDE_FIELDS)
    async with get_conn() as conn:
        await require_school_exists(conn, school)
        await conn.execute("SELECT clear_school_override(%s, %s)", (school, field))
        if field in _COLOR_HEX_OVERRIDE_FIELDS:
            await recompute_color_variants(conn, school)
    _log.info("admin: cleared school override school=%s field=%s", school, field)


_SCHOOL_COLUMNS = (
    "display_name",
    "city",
    "zip",
    "latitude",
    "longitude",
    "mascot",
    "primary_color",
    "secondary_color",
    "primary_color_hex",
    "secondary_color_hex",
    "logo_primary",
    "logo_secondary",
    "logo_tertiary",
)


@router.get("/schools")
async def list_schools() -> list[str]:
    """Every school the site has, by name, closed ones too (for /moderate's Schools tab to find one)."""
    async with get_conn() as conn:
        rows = await conn.execute("SELECT school FROM schools ORDER BY lower(school)")
        return [r[0] async for r in rows]


@router.get("/school-marks")
async def list_school_marks() -> list[TeamModel]:
    """Every school as of the last season it played: its class, region and look then (as GET /teams
    gives it for that season), closed schools too, for /moderate's search to show each one's helmet. A
    school with no season played isn't listed."""
    query = (
        """
        SELECT DISTINCT ON (s.school) s.school, s.display_name, ss.season, ss.class, ss.region,
               s.city, """
        + _SEASON_LOOK_COLUMNS
        + """,
               s.latitude, s.longitude, s.zip, """
        + _SEASON_LOOK_COLORS
        + """, h.helmet_image, h.helmet_left, h.helmet_right
        FROM schools_effective s
        JOIN school_seasons ss ON s.school = ss.school AND ss.is_active
        """
        + _RESOLVED_HELMET_JOIN
        + _SEASON_LOOK_JOIN
        + """
        ORDER BY s.school, ss.season DESC
        """
    )
    async with get_conn() as conn:
        rows = await conn.execute(query)
        return [_row_to_team_model(r) async for r in rows]


@router.get("/schools/{school}", responses=_404)
async def get_school_for_editing(school: str) -> AdminSchoolModel:
    """A school's stored values (the pipelines') and its overrides, for /moderate's Schools tab. The
    stored ``display_name`` is the school's name (it has none of its own)."""
    async with get_conn() as conn:
        row = await (
            await conn.execute(
                "SELECT school, city, zip, latitude, longitude, mascot, primary_color, secondary_color,"
                " primary_color_hex, secondary_color_hex, logo_primary, logo_secondary, logo_tertiary, overrides"
                " FROM schools WHERE school = %s",
                (school,),
            )
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"School '{school}' not found")
    base = dict(zip(_SCHOOL_COLUMNS, (row[0], *row[1:13]), strict=True))
    return AdminSchoolModel(school=row[0], base=base, overrides=row[13] or {}, image_base=image_base_url())


# ---------------------------------------------------------------------------
# A school's past looks (school_looks)
# ---------------------------------------------------------------------------

_LOOK_COLUMNS = (
    "first_season",
    "last_season",
    "mascot",
    "primary_color",
    "secondary_color",
    "primary_color_hex",
    "secondary_color_hex",
    "approximate",
)
_LOOK_SELECT = (
    "SELECT id, school, source, note, overrides, color_variants, " + ", ".join(_LOOK_COLUMNS) + " FROM school_looks"
)


def _look_model(row) -> SchoolLookModel:
    """A school_looks row (``_LOOK_SELECT``) as the API gives it."""
    return SchoolLookModel(
        id=row[0],
        school=row[1],
        source=row[2],
        note=row[3],
        overrides=row[4] or {},
        color_variants=row[5],
        base=dict(zip(_LOOK_COLUMNS, row[6:], strict=True)),
    )


async def _look_or_404(conn, look_id: int) -> SchoolLookModel:
    """The look *look_id*, or HTTP 404."""
    row = await (await conn.execute(_LOOK_SELECT + " WHERE id = %s", (look_id,))).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Look {look_id} not found")
    return _look_model(row)


async def _recompute_look_colors(conn, look_id: int) -> None:
    """Work out a look's color variants again from its colors with overrides."""
    row = await (
        await conn.execute(
            "SELECT school, primary_color_hex, secondary_color_hex FROM school_looks_effective WHERE id = %s",
            (look_id,),
        )
    ).fetchone()
    variants = _build_blob(row[1], row[2], row[0])
    await conn.execute("UPDATE school_looks SET color_variants = %s WHERE id = %s", (Json(variants), look_id))


def _check_look_override(field: str, value: str) -> None:
    """HTTP 422 unless *value* suits *field*: a year or blank for a season, true or false for
    approximate, #RRGGBB (comma-joined for a secondary) for a hex color."""
    if field in ("first_season", "last_season"):
        ok = value == "" or (value.isdigit() and 1900 <= int(value) <= 2100)
    elif field == "approximate":
        ok = value in ("true", "false")
    elif field in _COLOR_HEX_OVERRIDE_FIELDS:
        parts = [p.strip() for p in value.split(",")] if field == "secondary_color_hex" else [value]
        ok = all(re.fullmatch(r"#[0-9A-Fa-f]{6}", p) for p in parts)
    else:
        ok = bool(value.strip())
    if not ok:
        raise HTTPException(status_code=422, detail=f"{value!r} isn't a value for {field}")


@router.get("/schools/{school}/looks", responses=_404)
async def list_school_looks(school: str) -> list[SchoolLookModel]:
    """A school's past looks, oldest first, each with its stored values and overrides."""
    async with get_conn() as conn:
        await require_school_exists(conn, school)
        rows = await conn.execute(_LOOK_SELECT + " WHERE school = %s ORDER BY first_season NULLS FIRST", (school,))
        return [_look_model(r) async for r in rows]


@router.post("/schools/{school}/looks", status_code=201, responses=_404)
async def create_school_look(school: str, body: CreateSchoolLookRequest) -> SchoolLookModel:
    """Add a past look on /moderate (``source`` "moderator": the looks file's pipeline leaves it).
    409 if the school has a look starting the same season."""
    if body.first_season is not None and body.last_season is not None and body.first_season > body.last_season:
        raise HTTPException(status_code=422, detail="The look ends before it starts")
    variants = _build_blob(body.primary_color_hex, body.secondary_color_hex, school)
    async with get_conn() as conn:
        await require_school_exists(conn, school)
        try:
            row = await (
                await conn.execute(
                    """
                    INSERT INTO school_looks (school, first_season, last_season, mascot, primary_color,
                      secondary_color, primary_color_hex, secondary_color_hex, color_variants, approximate, note, source)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'moderator') RETURNING id
                    """,
                    (
                        school,
                        body.first_season,
                        body.last_season,
                        body.mascot,
                        body.primary_color,
                        body.secondary_color,
                        body.primary_color_hex,
                        body.secondary_color_hex,
                        Json(variants),
                        body.approximate,
                        body.note,
                    ),
                )
            ).fetchone()
        except UniqueViolation:
            raise HTTPException(status_code=409, detail=f"{school} already has a look starting then") from None
        look = await _look_or_404(conn, row[0])
    _log.info("admin: added a look school=%s id=%s", school, look.id)
    return look


@router.put("/looks/{look_id}/overrides", responses=_404)
async def set_school_look_override(look_id: int, body: SetSchoolLookOverrideRequest) -> SchoolLookModel:
    """Override one field of a past look (wins over the file's value until cleared)."""
    _check_look_override(body.field, body.value)
    async with get_conn() as conn:
        await _look_or_404(conn, look_id)
        await conn.execute(
            "UPDATE school_looks SET overrides = overrides || jsonb_build_object(%s::text, %s::text) WHERE id = %s",
            (body.field, body.value, look_id),
        )
        if body.field in _COLOR_HEX_OVERRIDE_FIELDS:
            await _recompute_look_colors(conn, look_id)
        look = await _look_or_404(conn, look_id)
    _log.info("admin: set look override id=%s field=%s", look_id, body.field)
    return look


@router.delete("/looks/{look_id}/overrides/{field}", responses=_404)
async def clear_school_look_override(look_id: int, field: str) -> SchoolLookModel:
    """Remove an override from a past look, restoring its stored value."""
    validate_override_field(field, _LOOK_OVERRIDE_FIELDS)
    async with get_conn() as conn:
        await _look_or_404(conn, look_id)
        await conn.execute("UPDATE school_looks SET overrides = overrides - %s WHERE id = %s", (field, look_id))
        if field in _COLOR_HEX_OVERRIDE_FIELDS:
            await _recompute_look_colors(conn, look_id)
        look = await _look_or_404(conn, look_id)
    _log.info("admin: cleared look override id=%s field=%s", look_id, field)
    return look


@router.delete("/looks/{look_id}", status_code=204, responses=_404)
async def delete_school_look(look_id: int) -> None:
    """Delete a look added on /moderate. A look from the file is removed from the file (409 here)."""
    async with get_conn() as conn:
        look = await _look_or_404(conn, look_id)
        if look.source != "moderator":
            raise HTTPException(status_code=409, detail="This look is from the looks file: remove it there")
        await conn.execute("DELETE FROM school_looks WHERE id = %s", (look_id,))
    _log.info("admin: deleted look id=%s", look_id)


@router.post("/schools/{school}/recompute-colors", responses=_404)
async def recompute_school_colors(school: str) -> ColorVariantsRecomputeResult:
    """Manually recompute color_variants for one school (e.g. after a data repair)."""
    async with get_conn() as conn:
        await require_school_exists(conn, school)
        variants = await recompute_color_variants(conn, school)
    _log.info("admin: recomputed color_variants school=%s", school)
    return ColorVariantsRecomputeResult(school=school, color_variants=variants)


@router.post("/schools/recompute-colors")
async def bulk_recompute_school_colors(body: BulkRecomputeColorsRequest) -> BulkColorRecomputeResult:
    """Recompute color_variants for a batch of schools, or every school if none are given.

    Intended for use after an algorithm_version bump — re-clamps every school's
    colors under the new algorithm in one pass.
    """
    async with get_conn() as conn:
        if body.schools is not None:
            target_schools = body.schools
        else:
            rows = await conn.execute("SELECT school FROM schools ORDER BY school")
            target_schools = [r[0] async for r in rows]

        clamp_failed_schools: list[str] = []
        for school in target_schools:
            variants = await recompute_color_variants(conn, school)
            if variants and _any_clamp_failed(variants):
                clamp_failed_schools.append(school)

    _log.info("admin: bulk recomputed color_variants for %d schools", len(target_schools))
    return BulkColorRecomputeResult(recomputed=len(target_schools), clamp_failed_schools=clamp_failed_schools)


def _any_clamp_failed(variants: dict) -> bool:
    """Return True if any surface in a color_variants blob has clamp_failed set."""
    blobs = ([variants["primary"]] if variants.get("primary") else []) + variants.get("secondary", [])
    return any(blob[mode]["clamp_failed"] for blob in blobs for mode in ("light", "dark"))


# ---------------------------------------------------------------------------
# Game overrides
# ---------------------------------------------------------------------------


@router.put("/games/{school}/{date}/overrides", responses=_404)
async def set_game_override(school: str, date: date_type, body: SetGameOverrideRequest) -> OverrideAuditRow:
    """Set a manual override on a game field (e.g. fix a miscategorized region game or wrong score)."""
    async with get_conn() as conn:
        await require_game_exists(conn, school, date)
        await conn.execute("SELECT set_game_override(%s, %s, %s, %s)", (school, date, body.field, body.value))
    _log.info("admin: set game override school=%s date=%s field=%s", school, date, body.field)
    return OverrideAuditRow(source=f"game:{school}:{date}", key=body.field, value=body.value)


@router.delete("/games/{school}/{date}/overrides/{field}", status_code=204, responses=_404)
async def clear_game_override(school: str, date: date_type, field: str) -> None:
    """Remove a manual override from a game field, restoring the pipeline-written value."""
    validate_override_field(field, _GAME_OVERRIDE_FIELDS)
    async with get_conn() as conn:
        await require_game_exists(conn, school, date)
        await conn.execute("SELECT clear_game_override(%s, %s, %s)", (school, date, field))
    _log.info("admin: cleared game override school=%s date=%s field=%s", school, date, field)


_GAME_COLUMNS = (
    "points_for",
    "points_against",
    "game_status",
    "round",
    "region_game",
    "overtime",
    "location",
    "location_id",
    "kickoff_time",
)


# A game's region-game flag without an override is the region alignment's (games_effective), not the
# column the schedule pipeline writes (no longer read): the same school class and region that season.
_GAME_BASE_SQL = {
    "region_game": """(COALESCE(g.overrides->>'round', g.round) IS NULL AND EXISTS (
        SELECT 1 FROM school_seasons a JOIN school_seasons b
          ON b.season = a.season AND b.class = a.class AND b.region = a.region
        WHERE a.school = g.school AND a.season = g.season AND b.school = g.opponent))""",
}


@router.get("/games", responses=_404)
async def list_games_for_editing(
    school: Annotated[str, Query()], season: Annotated[int, Query()]
) -> list[dict[str, Any]]:
    """*school*'s games in *season*, by date, from its own rows (where its overrides go): each game's
    date, opponent, stored values (``base``: its row's, but ``region_game`` the region alignment's),
    ``overrides``, venue name and the helmet it wore."""
    async with get_conn() as conn:
        await require_school_exists(conn, school)
        rows = await conn.execute(
            """
            SELECT g.date, g.opponent, g.overrides, g.helmet_design_id, l.name, """
            + ", ".join(_GAME_BASE_SQL.get(c, f"g.{c}") for c in _GAME_COLUMNS)
            + """
            FROM games g LEFT JOIN locations l ON l.id = g.location_id
            WHERE g.school = %s AND g.season = %s ORDER BY g.date
            """,
            (school, season),
        )
        out = []
        async for r in rows:
            base = dict(zip(_GAME_COLUMNS, r[5:], strict=True))
            base["kickoff_time"] = base["kickoff_time"].isoformat() if base["kickoff_time"] else None
            out.append(
                {
                    "date": r[0].isoformat(),
                    "opponent": r[1],
                    "overrides": r[2] or {},
                    "helmet_design_id": r[3],
                    "venue": r[4],
                    "base": base,
                }
            )
        return out


# ---------------------------------------------------------------------------
# Game helmet assignment
# ---------------------------------------------------------------------------


@router.put("/games/{school}/{date}/helmet", responses=_404)
async def set_game_helmet(school: str, date: date_type, body: SetGameHelmetRequest) -> dict:
    """Assign (or clear) the helmet design worn by *school* in a specific game."""
    async with get_conn() as conn:
        await require_game_exists(conn, school, date)
        if body.helmet_design_id is not None:
            await require_helmet_design_exists(conn, body.helmet_design_id)
        await conn.execute(
            "UPDATE games SET helmet_design_id = %s WHERE school = %s AND date = %s",
            (body.helmet_design_id, school, date),
        )
    _log.info("admin: set game helmet school=%s date=%s helmet_design_id=%s", school, date, body.helmet_design_id)
    return {"school": school, "date": str(date), "helmet_design_id": body.helmet_design_id}


# ---------------------------------------------------------------------------
# School season flags
# ---------------------------------------------------------------------------


@router.get("/school-seasons/{school}", responses=_404)
async def list_school_seasons(school: str) -> list[dict[str, Any]]:
    """*school*'s seasons, newest first: each one's class, region (null: an independent) and whether
    it's playing (``is_active``)."""
    async with get_conn() as conn:
        await require_school_exists(conn, school)
        rows = await conn.execute(
            "SELECT season, class, region, is_active FROM school_seasons WHERE school = %s ORDER BY season DESC",
            (school,),
        )
        return [{"season": r[0], "class": r[1], "region": r[2], "is_active": r[3]} async for r in rows]


@router.patch("/school-seasons/{school}/{season}", responses=_404)
async def patch_school_season(school: str, season: int, body: PatchSchoolSeasonRequest) -> dict:
    """Toggle is_active for a school in a given season (pipeline never writes this column)."""
    async with get_conn() as conn:
        row = await (
            await conn.execute("SELECT 1 FROM school_seasons WHERE school = %s AND season = %s", (school, season))
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail=f"School '{school}' season {season} not found")
        await conn.execute(
            "UPDATE school_seasons SET is_active = %s WHERE school = %s AND season = %s",
            (body.is_active, school, season),
        )
    _log.info("admin: set school_season is_active=%s school=%s season=%s", body.is_active, school, season)
    return {"school": school, "season": season, "is_active": body.is_active}


@router.put("/school-seasons/{school}/{season}", dependencies=[Depends(require_moderator)], responses=_404)
async def upsert_school_season(school: str, season: int, body: UpsertSchoolSeasonRequest) -> dict:
    """Create or overwrite a school_seasons row with explicit class, region, and is_active.

    Creates the parent schools row if it does not already exist. Overwrites class
    and region on conflict, so this is safe to re-run. A quick fix until the season's
    region file (backend/data/regions/) has the change: the next regions load writes
    the file's class and region over it.

    When ``copy_identity_from`` is supplied, copies mascot, colors, city, zip,
    latitude, and longitude from that school into the new school's base columns
    immediately, before the MHSAA identity and NCES pipelines have run. 404s if
    the source school does not exist.
    """
    async with get_conn() as conn:
        await upsert_school_season_row(
            conn, school, season, body.class_, body.region, body.is_active, body.copy_identity_from
        )
    if body.copy_identity_from:
        _log.info("admin: copied identity from '%s' to '%s'", body.copy_identity_from, school)
    _log.info(
        "admin: upsert school_season school=%s season=%s class=%s region=%s is_active=%s",
        school, season, body.class_, body.region, body.is_active,
    )
    return {
        "school": school,
        "season": season,
        "class": body.class_,
        "region": body.region,
        "is_active": body.is_active,
        "identity_copied_from": body.copy_identity_from,
    }


# ---------------------------------------------------------------------------
# Locations CRUD + overrides
# ---------------------------------------------------------------------------


@router.post("/locations", status_code=201, responses=_409)
async def create_location(body: CreateLocationRequest) -> LocationDetailModel:
    """Add a new venue to the locations table."""
    async with get_conn() as conn:
        try:
            row = await (
                await conn.execute(
                    """
                INSERT INTO locations (name, city, home_team, latitude, longitude)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id, name, city, home_team, latitude, longitude
                """,
                    (body.name, body.city, body.home_team, body.latitude, body.longitude),
                )
            ).fetchone()
        except UniqueViolation:
            raise HTTPException(status_code=409, detail=f"Location '{body.name}' in '{body.city}' already exists")
    assert row is not None
    _log.info("admin: created location id=%s name=%s city=%s", row[0], body.name, body.city)
    return LocationDetailModel(id=row[0], name=row[1], city=row[2], home_team=row[3], latitude=row[4], longitude=row[5])


@router.patch("/locations/{location_id}", responses=_404)
async def patch_location(location_id: int, body: PatchLocationRequest) -> LocationDetailModel:
    """Update fields on an existing venue."""
    update_data = body.model_dump(exclude_unset=True)
    require_nonempty_update(update_data)
    async with get_conn() as conn:
        await require_location_exists(conn, location_id)
        set_clause = build_set_clause(update_data)
        query = sql.SQL(
            "UPDATE locations SET {} WHERE id = %s RETURNING id, name, city, home_team, latitude, longitude"
        ).format(set_clause)
        row = await (await conn.execute(query, list(update_data.values()) + [location_id])).fetchone()
    assert row is not None
    return LocationDetailModel(id=row[0], name=row[1], city=row[2], home_team=row[3], latitude=row[4], longitude=row[5])


@router.put("/locations/{location_id}/overrides", responses=_404)
async def set_location_override(location_id: int, body: SetLocationOverrideRequest) -> OverrideAuditRow:
    """Set a manual override on a location field."""
    async with get_conn() as conn:
        await require_location_exists(conn, location_id)
        await conn.execute("SELECT set_location_override(%s, %s, %s)", (location_id, body.field, body.value))
    return OverrideAuditRow(source=f"location:{location_id}", key=body.field, value=body.value)


@router.delete("/locations/{location_id}/overrides/{field}", status_code=204, responses=_404)
async def clear_location_override(location_id: int, field: str) -> None:
    """Remove a manual override from a location field."""
    validate_override_field(field, _LOCATION_OVERRIDE_FIELDS)
    async with get_conn() as conn:
        await require_location_exists(conn, location_id)
        await conn.execute("SELECT clear_location_override(%s, %s)", (location_id, field))


# ---------------------------------------------------------------------------
# Helmet design CRUD
# ---------------------------------------------------------------------------

def checked_seasons(
    year_first_worn: int, year_last_worn: int | None, years_worn: list | None, primary_years: list | None
) -> tuple[int, int | None, list | None, list | None]:
    """A design's seasons as stored: ``(year_first_worn, year_last_worn, years_worn, primary_years)``. Spans set
    the first and last season; one span is stored as those alone. 422 when spans are out of order or overlap,
    the last season is before the first, or a default season isn't a season it's worn."""
    for spans, what in ((years_worn, "Seasons worn"), (primary_years, "Default in")):
        problem = helmet_seasons.span_problem(spans)
        if problem:
            raise HTTPException(status_code=422, detail=f"{what}: {problem}")
    if years_worn:
        year_first_worn, year_last_worn = helmet_seasons.bounds(years_worn)
    elif year_last_worn is not None and year_last_worn < year_first_worn:
        raise HTTPException(status_code=422, detail="The last season worn is before the first")
    worn = helmet_seasons.worn_spans(year_first_worn, year_last_worn, years_worn)
    if not helmet_seasons.within(primary_years, worn):
        raise HTTPException(status_code=422, detail="Default in has seasons it isn't worn")
    spans = worn if len(worn) > 1 else None
    default = helmet_seasons.subtract(primary_years, []) if primary_years else None
    return year_first_worn, year_last_worn, spans, default


async def take_default_seasons(conn, design_id: int) -> None:
    """One default per season: the seasons *design_id* is the default in stop being any of its school's other
    designs' default seasons. Their other default seasons stay."""
    row = await (
        await conn.execute("SELECT school, primary_years FROM helmet_designs WHERE id = %s", (design_id,))
    ).fetchone()
    if row is None or not row[1]:
        return
    others = await conn.execute(
        "SELECT id, primary_years FROM helmet_designs WHERE school = %s AND id != %s AND primary_years IS NOT NULL",
        (row[0], design_id),
    )
    for other_id, spans in [r async for r in others]:
        if helmet_seasons.overlaps(spans, row[1]):
            left = helmet_seasons.subtract(spans, row[1])
            await conn.execute(
                "UPDATE helmet_designs SET primary_years = %s WHERE id = %s",
                (Json(left) if left else None, other_id),
            )


@router.post(
    "/helmets",
    status_code=201,
    responses={
        404: {"description": "Not found"},
        409: {"description": "Submission already linked to a helmet design"},
        422: {"description": "Submission is not a helmet submission"},
    },
)
async def create_helmet_design(body: CreateHelmetDesignRequest) -> HelmetDesignModel:
    """Create a new helmet design record. Upload images separately via POST /api/v1/images/helmets/{id}/{type}.

    Pass ``from_submission_id`` to link this design back to the helmet submission it was
    created from (sets ``submissions.helmet_design_id`` in the same transaction) — 404 if the
    submission doesn't exist, 422 if it isn't a helmet-type submission, 409 if it's already
    linked to a different design.
    """
    async with get_conn() as conn:
        await require_school_exists(conn, body.school)

        if body.from_submission_id is not None:
            sub_row = await (
                await conn.execute(
                    "SELECT type, helmet_design_id FROM submissions WHERE id = %s", (body.from_submission_id,)
                )
            ).fetchone()
            validate_submission_for_helmet_link(sub_row, body.from_submission_id)

        first, last, years_worn, primary_years = checked_seasons(
            body.year_first_worn, body.year_last_worn, body.years_worn, body.primary_years
        )
        id_row = await (
            await conn.execute(
                """
            INSERT INTO helmet_designs
                (school, year_first_worn, year_last_worn, years_worn,
                 color, finish, facemask_color, logo, stripe, tags, notes, primary_years)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
                (
                    body.school,
                    first,
                    last,
                    Json(years_worn) if years_worn else None,
                    body.color,
                    body.finish,
                    body.facemask_color,
                    body.logo,
                    body.stripe,
                    body.tags,
                    body.notes,
                    Json(primary_years) if primary_years else None,
                ),
            )
        ).fetchone()
        assert id_row is not None
        await take_default_seasons(conn, id_row[0])
        if body.from_submission_id is not None:
            await conn.execute(
                "UPDATE submissions SET helmet_design_id = %s, updated_at = NOW() WHERE id = %s",
                (id_row[0], body.from_submission_id),
            )
        detail_row = await (await conn.execute(_HELMET_SELECT, (id_row[0],))).fetchone()
    assert detail_row is not None
    _log.info("admin: created helmet_design id=%s school=%s year=%s", id_row[0], body.school, body.year_first_worn)
    return build_helmet_from_row(detail_row)


@router.patch("/helmets/{design_id}", responses=_404)
async def patch_helmet_design(design_id: int, body: PatchHelmetDesignRequest) -> HelmetDesignModel:
    """Update metadata fields on a helmet design. Image columns are managed via /images/helmets/."""
    update_data = body.model_dump(exclude_unset=True)
    require_nonempty_update(update_data)

    # model_dump() recursively converts nested models to dicts, so years_worn is already list[dict]
    async with get_conn() as conn:
        await require_helmet_design_exists(conn, design_id)

        seasons = {"year_first_worn", "year_last_worn", "years_worn", "primary_years"}
        if update_data.keys() & seasons:
            # The seasons are checked as a whole: what's sent, over what's stored.
            current = await (
                await conn.execute(
                    "SELECT year_first_worn, year_last_worn, years_worn, primary_years FROM helmet_designs WHERE id = %s",
                    (design_id,),
                )
            ).fetchone()
            merged = dict(zip(("year_first_worn", "year_last_worn", "years_worn", "primary_years"), current))
            if "years_worn" not in update_data and update_data.keys() & {"year_first_worn", "year_last_worn"}:
                merged["years_worn"] = None  # a first or last season alone replaces the spans
            merged.update({k: v for k, v in update_data.items() if k in seasons})
            first, last, years_worn, primary_years = checked_seasons(
                merged["year_first_worn"], merged["year_last_worn"], merged["years_worn"], merged["primary_years"]
            )
            update_data.update(
                year_first_worn=first,
                year_last_worn=last,
                years_worn=Json(years_worn) if years_worn else None,
                primary_years=Json(primary_years) if primary_years else None,
            )

        set_clause = build_set_clause(update_data)
        update_query = sql.SQL("UPDATE helmet_designs SET {} WHERE id = %s").format(set_clause)
        await conn.execute(update_query, list(update_data.values()) + [design_id])
        if update_data.keys() & seasons:
            await take_default_seasons(conn, design_id)
        detail_row = await (await conn.execute(_HELMET_SELECT, (design_id,))).fetchone()
    assert detail_row is not None
    return build_helmet_from_row(detail_row)


@router.delete("/helmets/{design_id}", status_code=204, responses=_404)
async def delete_helmet_design(design_id: int) -> None:
    """Delete a helmet design and its images. Any games referencing it will have helmet_design_id set to NULL."""
    async with get_conn() as conn:
        await require_helmet_design_exists(conn, design_id)
        rows = await conn.execute(
            "SELECT image_left, image_right FROM helmet_design_shells WHERE design_id = %s"
            " UNION ALL SELECT photo, NULL FROM helmet_designs WHERE id = %s",
            (design_id, design_id),
        )
        paths = [p async for row in rows for p in row if p]
        await conn.execute("DELETE FROM helmet_designs WHERE id = %s", (design_id,))
    await _delete_engine_images(paths)
    _log.info("admin: deleted helmet_design id=%s", design_id)


async def _delete_engine_images(paths: list[str]) -> None:
    """Delete the engine's R2 images among *paths* (delete_r2 leaves anything else alone), off the event loop."""
    for path in paths:
        await asyncio.to_thread(delete_r2, path)


@router.delete("/helmets/{design_id}/shells/{shell}", status_code=204, responses=_404)
async def delete_helmet_design_shell(design_id: int, shell: HelmetShell) -> None:
    """Remove *design_id*'s drawings on *shell*. The design and its other shells stay; a season that
    showed this shell shows the nearest one the design still has. 404 when it has no such shell."""
    async with get_conn() as conn:
        await require_helmet_design_exists(conn, design_id)
        row = await (
            await conn.execute(
                "DELETE FROM helmet_design_shells WHERE design_id = %s AND shell = %s"
                " RETURNING image_left, image_right",
                (design_id, shell),
            )
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Helmet design {design_id} has no {shell} shell")
    await _delete_engine_images([p for p in row if p])
    _log.info("admin: removed shell %s from helmet_design id=%s", shell, design_id)


# ---------------------------------------------------------------------------
# Team logo asset CRUD
# ---------------------------------------------------------------------------


@router.post(
    "/logos",
    status_code=201,
    responses={
        404: {"description": "Not found"},
        422: {"description": "Submission is not an accepted-pending-asset logo submission"},
    },
)
async def create_team_logo(body: CreateTeamLogoRequest) -> TeamLogoModel:
    """Create a new team_logos record. Upload the asset separately via
    POST /api/v1/images/team-logos/{id}.

    Pass ``from_submission_id`` to close the loop back to the reference
    submission it was cut from — 404 if the submission doesn't exist, 422 if
    it isn't a logo submission or isn't in the accepted_pending_asset state.
    Unlike helmets (where the submission carries the FK to the design),
    team_logos carries the FK to the submission, so closing the loop here
    also flips the submission's status to approved in the same transaction.
    """
    async with get_conn() as conn:
        await require_school_exists(conn, body.school)

        if body.from_submission_id is not None:
            sub_row = await (
                await conn.execute("SELECT type, status FROM submissions WHERE id = %s", (body.from_submission_id,))
            ).fetchone()
            validate_submission_for_logo_asset(sub_row, body.from_submission_id)

        if body.is_primary:
            await conn.execute(
                "UPDATE team_logos SET is_primary = FALSE"
                " WHERE school = %s AND logo_type = %s AND program = %s AND treatment = %s AND is_primary",
                (body.school, body.logo_type, body.program, body.treatment),
            )
        id_row = await (
            await conn.execute(
                """
                INSERT INTO team_logos
                    (school, logo_type, program, treatment, year_start, year_end, is_primary, has_keyline, notes,
                     source_submission_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    body.school,
                    body.logo_type,
                    body.program,
                    body.treatment,
                    body.year_start,
                    body.year_end,
                    body.is_primary,
                    body.has_keyline,
                    body.notes,
                    body.from_submission_id,
                ),
            )
        ).fetchone()
        assert id_row is not None

        if body.from_submission_id is not None:
            await conn.execute(
                "UPDATE submissions SET status = 'approved', reviewed_at = NOW(), updated_at = NOW() WHERE id = %s",
                (body.from_submission_id,),
            )

        await sync_logo_cache(conn, body.school, body.logo_type, current_season())
        detail_row = await (await conn.execute(_TEAM_LOGO_SELECT, (id_row[0],))).fetchone()
    assert detail_row is not None
    _log.info("admin: created team_logo id=%s school=%s logo_type=%s", id_row[0], body.school, body.logo_type)
    return build_logo_from_row(detail_row)


@router.patch("/logos/{logo_id}", responses=_404)
async def patch_team_logo(logo_id: int, body: PatchTeamLogoRequest) -> TeamLogoModel:
    """Update program, treatment, years, primary flag, keyline flag, or notes on a
    team_logos row. Image column is managed via /images/team-logos/.

    A row that is primary once updated takes the primary flag from any other row in the
    line it ends up in (school, program, treatment, logo_type) — the line it moved into,
    when program or treatment changes.
    """
    update_data = body.model_dump(exclude_unset=True)
    # program and treatment can't be emptied (NOT NULL): leaving one out keeps it.
    for field in ("program", "treatment"):
        if field in update_data and update_data[field] is None:
            del update_data[field]
    require_nonempty_update(update_data)

    async with get_conn() as conn:
        current_row = await (await conn.execute(_TEAM_LOGO_SELECT, (logo_id,))).fetchone()
        if current_row is None:
            raise HTTPException(status_code=404, detail=f"Team logo {logo_id} not found")
        current = build_logo_from_row(current_row)

        if update_data.get("is_primary", current.is_primary):
            await conn.execute(
                """
                UPDATE team_logos SET is_primary = FALSE
                WHERE is_primary AND id != %s
                  AND school = %s AND logo_type = %s AND program = %s AND treatment = %s
                """,
                (
                    logo_id,
                    current.school,
                    current.logo_type,
                    update_data.get("program", current.program),
                    update_data.get("treatment", current.treatment),
                ),
            )

        set_clause = build_set_clause(update_data)
        update_query = sql.SQL("UPDATE team_logos SET {}, updated_at = NOW() WHERE id = %s").format(set_clause)
        await conn.execute(update_query, list(update_data.values()) + [logo_id])
        detail_row = await (await conn.execute(_TEAM_LOGO_SELECT, (logo_id,))).fetchone()
        assert detail_row is not None
        model = build_logo_from_row(detail_row)
        await sync_logo_cache(conn, model.school, model.logo_type, current_season())
    return model


@router.delete("/logos/{logo_id}", status_code=204, responses=_404)
async def delete_team_logo(logo_id: int) -> None:
    """Delete a team_logos row."""
    async with get_conn() as conn:
        detail_row = await (await conn.execute(_TEAM_LOGO_SELECT, (logo_id,))).fetchone()
        if detail_row is None:
            raise HTTPException(status_code=404, detail=f"Team logo {logo_id} not found")
        model = build_logo_from_row(detail_row)
        await conn.execute("DELETE FROM team_logos WHERE id = %s", (logo_id,))
        await sync_logo_cache(conn, model.school, model.logo_type, current_season())
    if model.image_url:
        await _delete_engine_images([model.image_url])
    _log.info("admin: deleted team_logo id=%s", logo_id)


@router.get("/logos/needs-recut")
async def list_logos_needing_recut() -> list[TeamLogoModel]:
    """Published standard logo assets with has_keyline = FALSE — the re-cut backlog. Inverse
    logos (for dark backgrounds) are left out: they often have no keyline on purpose."""
    async with get_conn() as conn:
        rows = await conn.execute(
            TEAM_LOGOS_SELECT + " WHERE has_keyline = FALSE AND image_url IS NOT NULL AND treatment = 'standard'"
            " ORDER BY school, program, logo_type"
        )
        return [build_logo_from_row(r) async for r in rows]
