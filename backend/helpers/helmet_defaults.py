"""A helmet design's seasons as the admin API and the moderation queue store them: checked, and with one default
per season (backend.helpers.helmet_seasons does the arithmetic)."""

from __future__ import annotations

from fastapi import HTTPException
from psycopg.types.json import Json

from backend.helpers import helmet_seasons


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
