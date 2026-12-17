-- Apply to an existing database (init.sql only runs when the database is first
-- created). Safe to run more than once. scripts/migrate.py applies it on deploy.
--
-- ---------------------------------------------------------------------------
-- A helmet design is the default in some seasons, a secondary in others
-- ---------------------------------------------------------------------------
-- is_primary made a design the school's default in every season it covers. A
-- design can be the default in some of its seasons and a secondary in the rest
-- (Raleigh's 2025 Maroon: the default in 2025, a secondary in 2026 behind 2026
-- White), so the default is now a list of seasons: primary_years, spans like
-- years_worn ([{start, end}], an end of null: still worn). A design that was
-- primary becomes the default in every season it's worn; one that wasn't, in
-- none. Nothing the site shows changes.
--
-- years_worn's last span can now be open (an end of null), as year_last_worn
-- can: helmet_covers_season() reads it so, and helmet_primary_in_season() says
-- whether a design is the default in a season.

ALTER TABLE helmet_designs ADD COLUMN IF NOT EXISTS primary_years JSONB;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_name = 'helmet_designs' AND column_name = 'is_primary') THEN
    UPDATE helmet_designs
       SET primary_years = COALESCE(years_worn, jsonb_build_array(
             jsonb_build_object('start', year_first_worn, 'end', year_last_worn)))
     WHERE is_primary AND primary_years IS NULL;
    ALTER TABLE helmet_designs DROP COLUMN is_primary;
  END IF;
END $$;

CREATE OR REPLACE FUNCTION helmet_covers_season(
  p_years_worn JSONB, p_year_first_worn INT, p_year_last_worn INT, p_season INT
) RETURNS BOOLEAN AS $$
  SELECT CASE
    WHEN p_years_worn IS NOT NULL THEN EXISTS (
      SELECT 1 FROM jsonb_array_elements(p_years_worn) elem
      WHERE (elem->>'start')::int <= p_season AND (elem->>'end' IS NULL OR (elem->>'end')::int >= p_season)
    )
    ELSE p_year_first_worn <= p_season AND (p_year_last_worn IS NULL OR p_year_last_worn >= p_season)
  END;
$$ LANGUAGE sql IMMUTABLE;

CREATE OR REPLACE FUNCTION helmet_primary_in_season(p_primary_years JSONB, p_season INT) RETURNS BOOLEAN AS $$
  SELECT p_primary_years IS NOT NULL AND EXISTS (
    SELECT 1 FROM jsonb_array_elements(p_primary_years) elem
    WHERE (elem->>'start')::int <= p_season AND (elem->>'end' IS NULL OR (elem->>'end')::int >= p_season)
  );
$$ LANGUAGE sql IMMUTABLE;

COMMENT ON COLUMN helmet_designs.years_worn IS
  'JSONB array of {start, end} range objects encoding non-contiguous wear spans '
  '(e.g. [{"start": 2009, "end": 2013}, {"start": 2022, "end": null}]; an end of null: still worn). '
  'NULL if the school wore the design continuously from year_first_worn to year_last_worn.';
COMMENT ON COLUMN helmet_designs.primary_years IS
  'The seasons this design is the school''s default helmet: {start, end} spans as years_worn, within the '
  'seasons it''s worn; a secondary in the others. NULL when it''s never the default. At most one design is the '
  'default in each of a school''s seasons (the admin API takes a season from the others); helmet_primary_in_season().';
