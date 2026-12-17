"""The moderator's side of the uniform archive (``backend.helpers.uniform_archive``), on the API's async connection:
adding a design the archive added once a moderator gives it its details, keeping or removing one it dropped, and
putting a shell back on the archive's drawings after our own replaced them.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import HTTPException

from backend.helpers.image_helpers import copy_r2, delete_r2

# "Primary" is per season (as admin.CLEAR_OVERLAPPING_PRIMARY_HELMETS): when design %s is primary, every other
# primary design of its school that covers any of the same seasons stops being primary.
CLEAR_OVERLAPPING_PRIMARY = """
UPDATE helmet_designs o SET is_primary = FALSE
FROM helmet_designs d
WHERE d.id = %s AND d.is_primary
  AND o.school = d.school AND o.id != d.id AND o.is_primary
  AND EXISTS (
    SELECT 1 FROM generate_series(1900, 2200) AS s(season)
    WHERE helmet_covers_season(o.years_worn, o.year_first_worn, o.year_last_worn, s.season)
      AND helmet_covers_season(d.years_worn, d.year_first_worn, d.year_last_worn, s.season)
  )
"""


def check_new_details(year_first_worn: int | None, year_last_worn: int | None) -> None:
    """422 unless the seasons a moderator gave a new design make sense."""
    if year_first_worn is None:
        raise HTTPException(status_code=422, detail="Give the design's first season worn")
    if year_last_worn is not None and year_last_worn < year_first_worn:
        raise HTTPException(status_code=422, detail="The last season worn is before the first")


async def add_new_design(
    conn: Any,
    school: str,
    payload: dict,
    year_first_worn: int,
    year_last_worn: int | None,
    finish: str | None,
    is_primary: bool,
) -> int:
    """Add the archive's design in an ``archive_helmet_new`` *payload* for *school*, with the moderator's details.
    The school's previous design in the same color, if it has no last season, ends the season before this one's
    first. Returns the new design's id; 409 if the archive's key is already on a design."""
    key = payload["archive_key"]
    taken = await (await conn.execute("SELECT id FROM helmet_designs WHERE archive_key = %s", (key,))).fetchone()
    if taken is not None:
        raise HTTPException(status_code=409, detail=f"{key} is already helmet design {taken[0]}")
    row = await (
        await conn.execute(
            "INSERT INTO helmet_designs (school, year_first_worn, year_last_worn, color, finish, is_primary, archive_key)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (school, year_first_worn, year_last_worn, payload.get("color"), finish or None, is_primary, key),
        )
    ).fetchone()
    design_id = row[0]
    for s in payload.get("shells") or []:
        await conn.execute(
            "INSERT INTO helmet_design_shells (design_id, shell, image_left, image_right, archive_left, archive_right)"
            " VALUES (%s, %s, %s, %s, %s, %s)",
            (design_id, s["shell"], s["left"], s["right"], s["left"], s["right"]),
        )
    await conn.execute(
        "UPDATE helmet_designs SET year_last_worn = %s"
        " WHERE school = %s AND id != %s AND lower(color) = lower(%s) AND year_last_worn IS NULL"
        " AND years_worn IS NULL AND year_first_worn < %s",
        (year_first_worn - 1, school, design_id, payload.get("color") or "", year_first_worn),
    )
    if is_primary:
        await conn.execute(CLEAR_OVERLAPPING_PRIMARY, (design_id,))
    return design_id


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
