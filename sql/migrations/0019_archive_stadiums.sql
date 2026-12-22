-- Apply to an existing database (init.sql only runs when the database is first
-- created). Safe to run more than once. scripts/migrate.py applies it on deploy.
--
-- ---------------------------------------------------------------------------
-- Stadiums from the uniform archive, and the names they had before
-- ---------------------------------------------------------------------------
-- The uniform archive (jps531/uniform-database) publishes the stadiums the two
-- sites share at archive/export/v1/venues.json. backend.helpers.archive_stadiums
-- links our venues to its entries (locations.archive_key), keeps their names,
-- cities and coordinates current, and fills location_names with the names each
-- had before, so a 2018 championship game is at M. M. Roberts Stadium, not
-- Renasant Stadium. Nothing changes until the first sync.

BEGIN;

ALTER TABLE locations ADD COLUMN IF NOT EXISTS archive_key TEXT;
ALTER TABLE locations ADD COLUMN IF NOT EXISTS archive_values JSONB;

CREATE TABLE IF NOT EXISTS location_names (
  location_id INTEGER NOT NULL REFERENCES locations(id) ON DELETE CASCADE,
  name        TEXT    NOT NULL,
  first_date  DATE,              -- NULL: from its opening
  last_date   DATE NOT NULL,
  PRIMARY KEY (location_id, last_date),
  CHECK (first_date <= last_date)
);

-- The name a venue had on p_date: a former name whose dates cover it, else its name now (also with no date).
CREATE OR REPLACE FUNCTION location_name_on(p_location_id INT, p_date DATE) RETURNS TEXT AS $$
  SELECT COALESCE(
    (SELECT n.name FROM location_names n
     WHERE n.location_id = l.id AND p_date <= n.last_date AND (n.first_date IS NULL OR n.first_date <= p_date)
     LIMIT 1),
    l.name)
  FROM locations l WHERE l.id = p_location_id;
$$ LANGUAGE sql STABLE;

-- The day a season's championship game is taken to be played when only its season is known: its kickoff's
-- (Central time), else December 1. Used only to choose the stadium's name.
CREATE OR REPLACE FUNCTION championship_day(p_season INT, p_kickoff TIMESTAMPTZ) RETURNS DATE AS $$
  SELECT COALESCE((p_kickoff AT TIME ZONE 'America/Chicago')::date, make_date(p_season, 12, 1));
$$ LANGUAGE sql STABLE;

COMMENT ON COLUMN locations.archive_key IS
  'The uniform archive''s permanent key for this stadium (e.g. renasant_stadium), when it lists it; NULL for a '
  'venue only we have. backend.helpers.archive_stadiums keeps its name, city and coordinates current.';
COMMENT ON COLUMN locations.archive_values IS
  'The name, city, latitude and longitude last taken from the uniform archive. A column that differs was '
  'changed here, so the sync leaves it alone.';
COMMENT ON TABLE location_names IS
  'Names a stadium had before the one it has now (M. M. Roberts Stadium, now Renasant Stadium), from the uniform '
  'archive. location_name_on(id, date) gives the name on a day.';
COMMENT ON COLUMN location_names.first_date IS 'The first day it had the name; NULL: from its opening.';
COMMENT ON COLUMN location_names.last_date IS 'The last day it had the name.';

COMMIT;
