"""The moderator's side of the uniform archive (``backend.helpers.uniform_archive``), on the API's async connection:
adding a design the archive added once a moderator gives it its details, keeping or removing one it dropped, and
putting a shell back on the archive's drawings after our own replaced them.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import HTTPException
from psycopg.types.json import Json

from backend.helpers import helmet_seasons
from backend.helpers.helmet_defaults import checked_seasons, take_default_seasons
from backend.helpers.image_helpers import copy_r2, delete_r2


def check_new_seasons(years_worn: list | None) -> None:
    """422 unless a moderator gave a new design the seasons it was worn."""
    if not years_worn:
        raise HTTPException(status_code=422, detail="Give the seasons it was worn")


async def add_new_design(
    conn: Any,
    school: str,
    payload: dict,
    years_worn: list,
    primary_years: list | None,
    finish: str | None,
) -> int:
    """Add the archive's design in an ``archive_helmet_new`` *payload* for *school*, with the moderator's seasons
    worn, default seasons and finish (checked as the admin API checks them). The school's previous design in the
    same color, if it's still worn, ends the season before this one's first; this one's default seasons are taken
    from the school's other designs. Returns the new design's id; 409 if the archive's key is already on a design."""
    key = payload["archive_key"]
    taken = await (await conn.execute("SELECT id FROM helmet_designs WHERE archive_key = %s", (key,))).fetchone()
    if taken is not None:
        raise HTTPException(status_code=409, detail=f"{key} is already helmet design {taken[0]}")
    first, last, spans, dflt = checked_seasons(0, None, years_worn, primary_years)
    row = await (
        await conn.execute(
            "INSERT INTO helmet_designs (school, year_first_worn, year_last_worn, years_worn, color, finish,"
            " primary_years, archive_key) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (school, first, last, Json(spans) if spans else None, payload.get("color"), finish or None,
             Json(dflt) if dflt else None, key),
        )
    ).fetchone()  # fmt: skip
    design_id = row[0]
    for s in payload.get("shells") or []:
        await conn.execute(
            "INSERT INTO helmet_design_shells (design_id, shell, image_left, image_right, archive_left, archive_right)"
            " VALUES (%s, %s, %s, %s, %s, %s)",
            (design_id, s["shell"], s["left"], s["right"], s["left"], s["right"]),
        )
    await end_previous_in_color(conn, school, design_id, payload.get("color") or "", first)
    await take_default_seasons(conn, design_id)
    return design_id


async def end_previous_in_color(conn: Any, school: str, design_id: int, color: str, first: int) -> None:
    """End *school*'s other designs in *color* that are still worn (an open last season) the season before
    *first*, their default seasons with them. A design first worn that season or later is left alone."""
    rows = await conn.execute(
        "SELECT id, year_first_worn, year_last_worn, years_worn, primary_years FROM helmet_designs"
        " WHERE school = %s AND id != %s AND lower(color) = lower(%s)",
        (school, design_id, color),
    )
    for other_id, o_first, o_last, o_spans, o_dflt in [r async for r in rows]:
        worn = helmet_seasons.worn_spans(o_first, o_last, o_spans)
        if worn[-1]["end"] is not None or worn[-1]["start"] >= first:
            continue
        worn = helmet_seasons.subtract(worn, [{"start": first, "end": None}]) or []
        dflt = helmet_seasons.subtract(o_dflt, [{"start": first, "end": None}]) if o_dflt else None
        await conn.execute(
            "UPDATE helmet_designs SET year_last_worn = %s, years_worn = %s, primary_years = %s WHERE id = %s",
            (first - 1, Json(worn) if len(worn) > 1 else None, Json(dflt) if dflt else None, other_id),
        )


async def _shells(conn: Any, design_id: int) -> list[tuple]:
    """*design_id*'s shells: ``(shell, image_left, image_right, archive_left, archive_right)``."""
    rows = await conn.execute(
        "SELECT shell, image_left, image_right, archive_left, archive_right FROM helmet_design_shells"
        " WHERE design_id = %s",
        (design_id,),
    )
    return [r async for r in rows]


async def keep_with_own_copy(conn: Any, design_id: int) -> None:
    """Keep a design the archive dropped: copy each drawing still the archive's to ``engine/`` and unlink it,
    so it no longer depends on the archive. A design already deleted is left alone."""
    for shell, left, right, archive_left, archive_right in await _shells(conn, design_id):
        new = {}
        for view, shown, archived in (("left", left, archive_left), ("right", right, archive_right)):
            if shown and shown == archived:
                new[view] = await asyncio.to_thread(copy_r2, shown, f"engine/helmets/{design_id}/{shell}/{view}")
        await conn.execute(
            "UPDATE helmet_design_shells SET image_left = %s, image_right = %s, archive_left = NULL, archive_right = NULL"
            " WHERE design_id = %s AND shell = %s",
            (new.get("left", left), new.get("right", right), design_id, shell),
        )
    await conn.execute("UPDATE helmet_designs SET archive_key = NULL WHERE id = %s", (design_id,))


async def remove_design(conn: Any, design_id: int) -> list[str]:
    """Delete a design the archive dropped; return its images, for the caller to delete once committed (only the
    engine's own are: delete_r2 leaves the archive's alone)."""
    rows = await conn.execute(
        "SELECT image_left, image_right FROM helmet_design_shells WHERE design_id = %s"
        " UNION ALL SELECT photo, NULL FROM helmet_designs WHERE id = %s",
        (design_id, design_id),
    )
    paths = [p async for row in rows for p in row if p]
    await conn.execute("DELETE FROM helmet_designs WHERE id = %s", (design_id,))
    return paths


async def use_archive_again(conn: Any, design_id: int, shell: str) -> list[str]:
    """Show the archive's drawings on *design_id*'s *shell* again, in place of our own; return our own, to delete
    once committed. 404 when the shell has no archive drawing."""
    row = await (
        await conn.execute(
            "SELECT image_left, image_right, archive_left, archive_right FROM helmet_design_shells"
            " WHERE design_id = %s AND shell = %s",
            (design_id, shell),
        )
    ).fetchone()
    if row is None or (row[2] is None and row[3] is None):
        raise HTTPException(
            status_code=404, detail=f"Helmet design {design_id} has no {shell} drawing from the archive"
        )
    left = row[2] or row[0]
    right = row[3] or row[1]
    await conn.execute(
        "UPDATE helmet_design_shells SET image_left = %s, image_right = %s WHERE design_id = %s AND shell = %s",
        (left, right, design_id, shell),
    )
    return [p for p, new in ((row[0], left), (row[1], right)) if p and p != new]


async def delete_engine_images(paths: list[str]) -> None:
    """Delete the engine's images among *paths*, off the event loop (delete_r2 leaves the archive's alone)."""
    for path in paths:
        await asyncio.to_thread(delete_r2, path)


def payload_json(payload: Any) -> dict:
    """A submission's payload as a dict (psycopg gives JSONB as one; a test row may give a string)."""
    return json.loads(payload) if isinstance(payload, str) else (payload or {})
