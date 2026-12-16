"""Helpers for the submissions/moderation queue, shared across routers.

Includes row-mapping helpers and the pure "what to override" logic for
applying an approved submission — kept separate from the DB I/O in
``moderation.py`` so each submission type's payload-to-override mapping can
be unit tested without a database connection. Also includes the mirror-image
"request -> payload dict" builders used by ``submissions.py`` when a
submission is first created, plus the shared insert/update DB calls every
submission type uses.
"""

import json
from datetime import date
from typing import Any

from fastapi import HTTPException

from backend.api.models.responses import SubmissionSummary
from backend.helpers.color_variants import recompute_color_variants
from backend.helpers.query_helpers import require_helmet_design_exists


def build_submission_summary(row: tuple) -> SubmissionSummary:
    """Map a (id, type, status, school, submitted_at, reviewed_at, helmet_design_id) row to SubmissionSummary."""
    return SubmissionSummary(
        id=row[0],
        type=row[1],
        status=row[2],
        school=row[3],
        submitted_at=row[4],
        reviewed_at=row[5],
        helmet_design_id=row[6],
    )


def build_color_overrides(payload: dict) -> list[tuple[str, str]]:
    """Return (field, value) school-override pairs for an approved 'colors' submission.

    Secondary colors are joined into comma-separated name/hex strings, matching
    how ``schools.secondary_color``/``secondary_color_hex`` store multiple colors.
    """
    overrides: list[tuple[str, str]] = []
    primary = payload.get("primary_color")
    if primary:
        overrides.append(("primary_color", primary["name"]))
        overrides.append(("primary_color_hex", primary["hex"]))
    secondary_list: list[dict] = payload.get("secondary_colors", [])
    if secondary_list:
        overrides.append(("secondary_color", ", ".join(c["name"] for c in secondary_list)))
        overrides.append(("secondary_color_hex", ", ".join(c["hex"] for c in secondary_list)))
    return overrides


def build_location_overrides(payload: dict) -> list[tuple[str, str]]:
    """Return (field, value) school-override pairs for an approved 'location' submission."""
    return [
        ("latitude", str(payload["latitude"])),
        ("longitude", str(payload["longitude"])),
    ]


def _result(points_for: int, points_against: int) -> str:
    """The W/L/T result for one side of a final score."""
    return "W" if points_for > points_against else "L" if points_for < points_against else "T"


def build_score_overrides(payload: dict) -> tuple[str, list[tuple[str, str]]]:
    """Return (game_date, [(field, value), ...]) game-override pairs for an approved 'score' submission.

    The stored result is overridden along with the score, so a correction that
    changes the winner doesn't leave a stale W or L behind, and the game is
    marked final, so a score reported for a game the source hasn't finished
    counts as played.
    """
    game_date: str = payload["date"]
    pf, pa = int(payload["points_for"]), int(payload["points_against"])
    overrides = [
        ("points_for", str(pf)),
        ("points_against", str(pa)),
        ("result", _result(pf, pa)),
        ("final", "true"),
    ]
    return game_date, overrides


def build_opponent_score_overrides(payload: dict) -> list[tuple[str, str]]:
    """The same correction from the opponent's side of the game: scores swapped, result mirrored.

    Each game has a row per school, so both are corrected to keep the two teams' records in agreement.
    """
    pf, pa = int(payload["points_for"]), int(payload["points_against"])
    return [("points_for", str(pa)), ("points_against", str(pf)), ("result", _result(pa, pf)), ("final", "true")]


def build_helmet_assignment_override(payload: dict) -> tuple[str, int]:
    """Return (game_date, helmet_design_id) for an approved 'helmet_assignment' submission."""
    return payload["date"], payload["helmet_design_id"]


def resolve_approval_status(stype: str) -> str:
    """Return the submission_status an 'approve' action should set for *stype*.

    'logo' submissions move to 'accepted_pending_asset' — approving a
    reference does not publish an asset, it queues moderator work (the
    moderator creates the real team_logos row and asset separately, mirroring
    how 'helmet' submissions already work). Every other type goes straight to
    'approved', preserving today's behavior.
    """
    return "accepted_pending_asset" if stype == "logo" else "approved"


async def apply_submission(conn: Any, row: tuple) -> None:
    """Apply an approved submission to the live database.

    Called inside the same connection as the status UPDATE so both succeed or
    fail together. Cloudinary operations that precede the DB write are
    idempotent (overwrite=True), so partial failures can be safely retried by
    re-approving the submission.
    """
    stype: str = row[1]
    school: str | None = row[3]
    payload: dict = row[6]

    if stype == "feedback":
        return  # Nothing to apply; approving just marks it reviewed. (Feedback has no school.)

    if school is None:
        raise HTTPException(status_code=422, detail="Submission is missing a school")

    if stype == "logo":
        pass  # Moderator creates the team_logos row and uploads the asset manually.

    elif stype == "helmet":
        pass  # Moderator creates the helmet_design record manually.

    elif stype == "colors":
        for field, value in build_color_overrides(payload):
            await conn.execute("SELECT set_school_override(%s, %s, %s)", (school, field, value))
        await recompute_color_variants(conn, school)

    elif stype == "location":
        for field, value in build_location_overrides(payload):
            await conn.execute("SELECT set_school_override(%s, %s, %s)", (school, field, value))

    elif stype == "score":
        game_date, overrides = build_score_overrides(payload)
        game_id = payload.get("game_id")
        if game_id is None and "playoff" in payload:  # a playoff game the schedule didn't have when reported
            game_id = await add_playoff_game(conn, school, date.fromisoformat(game_date), payload["playoff"])
        own_date, opponent_row = await find_score_rows(conn, school, game_date, game_id)
        for field, value in overrides:
            await conn.execute("SELECT set_game_override(%s, %s, %s, %s)", (school, own_date, field, value))
        # The opponent's row of the same game, so both teams' records agree. An
        # out-of-state opponent has no row; then only the school's row changes.
        if opponent_row is not None:
            opponent, opponent_date = opponent_row
            for field, value in build_opponent_score_overrides(payload):
                await conn.execute("SELECT set_game_override(%s, %s, %s, %s)", (opponent, opponent_date, field, value))
        dates = [own_date] + ([opponent_row[1]] if opponent_row is not None else [])
        await queue_recompute(conn, school, own_date, min(dates))

    elif stype == "date":
        new_date = date.fromisoformat(payload["new_date"])
        old_dates = await move_game(conn, payload["game_id"], new_date, payload["date"])
        await queue_recompute(conn, school, new_date, min([new_date, *old_dates]))

    elif stype == "helmet_assignment":
        game_date, helmet_design_id = build_helmet_assignment_override(payload)
        await require_helmet_design_exists(conn, helmet_design_id)
        if "game_id" in payload:  # submitted since games had ids: follows the game if its date changed
            await conn.execute(
                "UPDATE games SET helmet_design_id = %s WHERE school = %s AND game_id = %s",
                (helmet_design_id, school, payload["game_id"]),
            )
        else:
            await conn.execute(
                "UPDATE games SET helmet_design_id = %s WHERE school = %s AND date = %s",
                (helmet_design_id, school, game_date),
            )


# The school's row of a game, with the opponent's row of the same game (none
# for an out-of-state opponent): by the game's id, or, for a submission made
# before games had ids, the school's rows within three days of its date,
# nearest first.
_SCORE_ROWS_SQL = """
    SELECT g.date, o.school, o.date
    FROM games g
    LEFT JOIN games o ON o.game_id = g.game_id AND o.school <> g.school
    WHERE g.school = %s AND {where}
    ORDER BY abs(g.date - %s::date)
"""
_BY_ID = _SCORE_ROWS_SQL.format(where="g.game_id = %s")
_BY_DATE = _SCORE_ROWS_SQL.format(where="g.date BETWEEN %s::date - 3 AND %s::date + 3")


async def find_score_rows(
    conn: Any, school: str, game_date: str, game_id: int | None = None
) -> tuple[date, tuple[str, date] | None]:
    """The rows an approved score correction goes on: the school's date and the opponent's (school, date).

    The school's row of game *game_id*, wherever its date has moved. A
    submission without one (made before games had ids) takes the school's row
    on the reported date, or its only row within three days of it. The
    opponent's row is None when the opponent has none (an out-of-state team).

    Raises:
        HTTPException 409: the game is no longer on the school's schedule, or
            (without an id) more than one game is near the date and none on
            it, so a moderator should check which was meant.
    """
    if game_id is not None:
        rows = await (await conn.execute(_BY_ID, (school, game_id, game_date))).fetchall()
        if not rows:
            raise HTTPException(
                status_code=409, detail=f"{school}'s game reported for {game_date} is no longer on its schedule"
            )
        row = rows[0]
    else:
        reported = date.fromisoformat(game_date)
        rows = await (await conn.execute(_BY_DATE, (school, game_date, game_date, game_date))).fetchall()
        exact = [r for r in rows if r[0] == reported]
        if exact:
            row = exact[0]
        elif len(rows) == 1:
            row = rows[0]
        else:
            raise HTTPException(
                status_code=409,
                detail=f"{school} has {'no game' if not rows else 'more than one game'} within 3 days of {game_date}",
            )
    return row[0], (row[1], row[2]) if row[1] is not None else None


# Moves one school's row of a game to its corrected date, keeping the date
# AHSFHS listed it on (the first time; a second correction keeps the original)
# so the schedule pipeline keeps the game where the correction put it.
_MOVE_ROW_SQL = """
    UPDATE games
    SET date = %s,
        overrides = CASE WHEN overrides ? 'ahsfhs_date' THEN overrides
                         ELSE overrides || jsonb_build_object('ahsfhs_date', date::text) END
    WHERE school = %s AND date = %s
"""


async def move_game(conn: Any, game_id: int, new_date: date, reported_date: str) -> list[date]:
    """Move both schools' rows of game *game_id* to *new_date* (an approved date report); return their old dates.

    Moving the rows keeps everything attached to them (score corrections, the
    helmet worn, attendance, which follows by ``ON UPDATE CASCADE``).

    Raises:
        HTTPException 409: the game is no longer on the schedule, or a school
            already has another game on *new_date*; nothing is changed.
    """
    rows = await (
        await conn.execute("SELECT school, date FROM games WHERE game_id = %s ORDER BY school FOR UPDATE", (game_id,))
    ).fetchall()
    if not rows:
        raise HTTPException(
            status_code=409, detail=f"The game reported for {reported_date} is no longer on the schedule"
        )
    for school, _ in rows:
        clash = await (
            await conn.execute(
                "SELECT 1 FROM games WHERE school = %s AND date = %s AND game_id <> %s", (school, new_date, game_id)
            )
        ).fetchone()
        if clash is not None:
            raise HTTPException(status_code=409, detail=f"{school} already has another game on {new_date.isoformat()}")
    for school, row_date in rows:
        if row_date != new_date:
            await conn.execute(_MOVE_ROW_SQL, (new_date, school, row_date))
    return [row_date for _, row_date in rows]


# Approved corrections waiting to be worked into the numbers: one row per
# season, from the earliest date any of them changes; each approval also
# restarts the quiet period the recompute waits for (recompute_pipeline).
_QUEUE_RECOMPUTE_SQL = """
    INSERT INTO recompute_requests (season, from_date, requested_at)
    SELECT season, %s, NOW() FROM games WHERE school = %s AND date = %s
    ON CONFLICT (season) DO UPDATE
    SET from_date = LEAST(recompute_requests.from_date, EXCLUDED.from_date), requested_at = NOW()
"""


async def queue_recompute(conn: Any, school: str, game_date: date, from_date: date) -> None:
    """Ask for the standings, odds and scenarios to be worked out again from *from_date*.

    *school*'s row on *game_date* names the season. Runs in the approval's transaction, so a
    refused approval queues nothing.
    """
    await conn.execute(_QUEUE_RECOMPUTE_SQL, (from_date, school, game_date))


# The schedule's rows of a playoff game, if it has the game by now: the
# reporting school's row against that opponent in that round, within three days
# of the reported date.
_PLAYOFF_GAME_SQL = """
    SELECT game_id FROM games
    WHERE season = %s AND school = %s AND opponent = %s AND round = %s
      AND date BETWEEN %s::date - 3 AND %s::date + 3
"""
_ADD_PLAYOFF_ROW_SQL = """
    INSERT INTO games (school, date, season, opponent, location, round, final, source, region_game, game_id)
    VALUES (%s, %s, %s, %s, %s, %s, FALSE, 'report', FALSE, COALESCE(%s, nextval(pg_get_serial_sequence('games', 'game_id'))))
    RETURNING game_id
"""
_SIDE_LOCATION = {"a": ("home", "away"), "b": ("away", "home"), "neutral": ("neutral", "neutral")}


async def add_playoff_game(conn: Any, school: str, game_date: date, playoff: dict) -> int:
    """The ``game_id`` of the reported playoff game, adding both schools' rows when the schedule lacks it.

    *playoff* is the report's ``playoff`` part: season, class, round, opponent, and the host the
    bracket settled on ("a" for *school*, "b" for the opponent, "neutral"), or None if it couldn't.
    The rows are added unplayed on *game_date*; the score goes on them like any other report. The
    schedule pipeline later updates them, or moves them a few days, when AHSFHS lists the game.

    Raises:
        HTTPException 409: the host isn't known, so the rows can't be added; or either school
            already has another game that day.
    """
    season, opponent, rnd = playoff["season"], playoff["opponent"], playoff["round"]
    found = await (
        await conn.execute(_PLAYOFF_GAME_SQL, (season, school, opponent, rnd, game_date, game_date))
    ).fetchone()
    if found is not None:
        return found[0]
    if playoff.get("host") not in _SIDE_LOCATION:
        raise HTTPException(
            status_code=409, detail=f"The bracket doesn't say who hosted {school} vs {opponent}; add the game by hand"
        )
    for team in (school, opponent):
        clash = await (
            await conn.execute("SELECT 1 FROM games WHERE school = %s AND date = %s", (team, game_date))
        ).fetchone()
        if clash is not None:
            raise HTTPException(status_code=409, detail=f"{team} already has another game on {game_date.isoformat()}")
    own_location, opponent_location = _SIDE_LOCATION[playoff["host"]]
    row = await (
        await conn.execute(_ADD_PLAYOFF_ROW_SQL, (school, game_date, season, opponent, own_location, rnd, None))
    ).fetchone()
    await conn.execute(_ADD_PLAYOFF_ROW_SQL, (opponent, game_date, season, school, opponent_location, rnd, row[0]))
    return row[0]


def assemble_optional_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Return ``{key: val}`` for each ``(key, val)`` pair where *val* is not ``None``.

    Dedupes the "only include a payload key if the caller actually supplied a
    value" idiom repeated across the submission-payload builders below.
    """
    return {key: val for key, val in pairs if val is not None}


def build_colors_payload(body: Any) -> dict[str, Any]:
    """Build a 'colors' submission payload from a ``SubmitColorsRequest`` body."""
    payload: dict[str, Any] = {}
    if body.primary_color is not None:
        payload["primary_color"] = body.primary_color.model_dump()
    if body.secondary_colors:
        payload["secondary_colors"] = [c.model_dump() for c in body.secondary_colors]
    return payload


def build_location_payload(body: Any) -> dict[str, Any]:
    """Build a 'location' submission payload from a ``SubmitLocationRequest`` body."""
    return {"latitude": body.latitude, "longitude": body.longitude}


def _optional_context(body: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    """The optional fields a public form sent (note, page, email…), trimmed, leaving out empty ones."""
    out: dict[str, Any] = {}
    for field in fields:
        value = getattr(body, field, None)
        if isinstance(value, str):
            value = value.strip()
        if value:
            out[field] = value
    return out


def build_score_payload(body: Any, game_id: int) -> dict[str, Any]:
    """Build a 'score' submission payload from a ``SubmitScoreRequest`` body and the game's ``game_id``.

    The date is what the reporter saw; ``game_id`` finds the game even if its date changes before review.
    """
    return {
        "date": body.date.isoformat(),
        "game_id": game_id,
        "points_for": body.points_for,
        "points_against": body.points_against,
        **_optional_context(body, ("note", "page")),
    }


def build_date_payload(body: Any, game_id: int) -> dict[str, Any]:
    """Build a 'date' submission payload from a ``SubmitDateRequest`` body and the game's ``game_id``.

    ``date`` is the date the reporter saw the game on; ``new_date`` the one they say is right.
    """
    return {
        "date": body.date.isoformat(),
        "game_id": game_id,
        "new_date": body.new_date.isoformat(),
        **_optional_context(body, ("note", "page")),
    }


def build_helmet_assignment_payload(body: Any, game_id: int) -> dict[str, Any]:
    """Build a 'helmet_assignment' submission payload from a ``SubmitHelmetAssignmentRequest`` body and ``game_id``."""
    return {"date": body.date.isoformat(), "game_id": game_id, "helmet_design_id": body.helmet_design_id}


def build_feedback_payload(body: Any) -> dict[str, Any]:
    """Build a 'feedback' submission payload from a ``SubmitFeedbackRequest`` body.

    ``category`` is always recorded (it defaults to "other"); page and email only when given.
    """
    return {
        "subject": body.subject.strip(),
        "message": body.message.strip(),
        "category": getattr(body, "category", "other"),
        **_optional_context(body, ("page", "email")),
    }


def build_logo_initial_payload(logo_type: str) -> dict[str, Any]:
    """Build a 'logo' submission's initial payload, before the reference image is uploaded.

    Mirrors build_helmet_initial_payload's two-phase split: the submission row
    is inserted first (to get an id the staged image path can be keyed on),
    then build_logo_image_fields merges in the resulting path.
    """
    return {"logo_type": logo_type}


def build_logo_image_fields(image_path: str) -> dict[str, Any]:
    """Build the payload field to merge into a 'logo' submission after its reference image is uploaded.
    The field keeps its old name, ``cloudinary_path``, which submissions already stored use; it holds an R2
    key for new ones (image_helpers.upload_submission_image)."""
    return {"cloudinary_path": image_path}


def build_helmet_initial_payload(
    year_first_worn: int,
    description: str,
    year_last_worn: int | None = None,
    currently_worn: bool = False,
    color: str | None = None,
    finish: str | None = None,
    facemask_color: str | None = None,
    logo_description: str | None = None,
    stripe: str | None = None,
    additional_notes: str | None = None,
    other_note: str | None = None,
) -> dict[str, Any]:
    """Build a 'helmet' submission's initial payload from form fields, before image upload."""
    payload: dict[str, Any] = {"year_first_worn": year_first_worn, "description": description}
    if year_last_worn is not None:
        payload["year_last_worn"] = year_last_worn
    if currently_worn:
        payload["currently_worn"] = currently_worn
    payload.update(
        assemble_optional_fields(
            [
                ("color", color),
                ("finish", finish),
                ("facemask_color", facemask_color),
                ("logo_description", logo_description),
                ("stripe", stripe),
                ("additional_notes", additional_notes),
                ("other_note", other_note),
            ]
        )
    )
    return payload


def submission_image_paths(stype: str, payload: dict | None) -> list[str]:
    """The stored image paths a logo or helmet submission uploaded (none for other types): R2 keys, or
    Cloudinary public ids for older submissions."""
    payload = payload or {}
    if stype == "logo":
        return [payload["cloudinary_path"]] if payload.get("cloudinary_path") else []
    if stype == "helmet":
        paths = list(payload.get("image_paths") or [])
        if payload.get("logo_image_path"):
            paths.append(payload["logo_image_path"])
        return paths
    return []


def build_helmet_image_fields(
    image_paths: list[str], image_labels: list[str], logo_image_path: str | None
) -> dict[str, Any]:
    """Build the payload fields to merge into a 'helmet' submission after its images are uploaded."""
    fields: dict[str, Any] = {"image_paths": image_paths}
    if image_labels:
        fields["image_labels"] = image_labels
    if logo_image_path is not None:
        fields["logo_image_path"] = logo_image_path
    return fields


async def insert_submission(  # pragma: no cover
    conn, stype: str, school: str | None, user_id: int | None, payload: dict
) -> tuple[int, Any]:
    """Insert a new pending submission row. Returns ``(id, submitted_at)``."""
    row = await (
        await conn.execute(
            "INSERT INTO submissions (type, school, user_id, payload) VALUES (%s, %s, %s, %s) "
            "RETURNING id, submitted_at",
            (stype, school, user_id, json.dumps(payload)),
        )
    ).fetchone()
    assert row is not None
    return row[0], row[1]


async def update_submission_payload(conn, submission_id: int, payload: dict) -> None:  # pragma: no cover
    """Overwrite a submission's payload (used by the helmet flow's second phase, after image upload)."""
    await conn.execute(
        "UPDATE submissions SET payload = %s, updated_at = NOW() WHERE id = %s",
        (json.dumps(payload), submission_id),
    )
