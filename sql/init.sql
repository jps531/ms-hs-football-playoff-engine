-- ---------------------------------------------------------------------------
-- Core school identity (static per school)
-- ---------------------------------------------------------------------------
-- One row per school — never duplicated across seasons. Stores metadata that
-- does not change year to year: location, mascot, colors.
-- Class and region assignments (which can change) live in school_seasons.

CREATE TABLE IF NOT EXISTS schools (
  school          TEXT PRIMARY KEY,
  city            TEXT,
  zip             TEXT,
  latitude        REAL,
  longitude       REAL,
  mascot              TEXT,
  primary_color       TEXT,
  secondary_color     TEXT,
  primary_color_hex   TEXT,
  secondary_color_hex TEXT,
  logo_primary        TEXT,
  logo_secondary      TEXT,
  logo_tertiary       TEXT,
  overrides           JSONB NOT NULL DEFAULT '{}'::jsonb,
  color_variants      JSONB
);


-- ---------------------------------------------------------------------------
-- Helmet design history (static per design, spans multiple seasons)
-- ---------------------------------------------------------------------------
-- One row per distinct helmet design worn by a school. Not season-keyed —
-- year_first_worn / year_last_worn span multiple seasons. years_worn is a
-- JSONB array of {start, end} range objects to represent non-contiguous spans.
-- Its drawings, one pair per shell (helmet model), are in helmet_design_shells.

CREATE TABLE IF NOT EXISTS helmet_designs (
  id              SERIAL PRIMARY KEY,
  school          TEXT    NOT NULL REFERENCES schools(school),
  year_first_worn INTEGER NOT NULL,
  year_last_worn  INTEGER,                   -- NULL = currently in use
  years_worn      JSONB,                     -- [{start: 2001, end: 2005}, {start: 2022, end: null}]
  photo           TEXT,                      -- URL to real-life photo
  color           TEXT,
  finish          TEXT,                      -- e.g. 'matte', 'gloss', 'chrome', 'satin'
  facemask_color  TEXT,
  logo            TEXT,                      -- description, e.g. 'outlined script W'
  stripe          TEXT,                      -- description, e.g. 'single center stripe'
  tags            TEXT[] DEFAULT '{}',       -- queryable metadata tags
  notes           TEXT,                      -- free-text catch-all
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  primary_years   JSONB,                     -- the seasons it's the school's default: [{start, end}]
  archive_key     TEXT                       -- the uniform archive's key, when it comes from there
);

CREATE INDEX IF NOT EXISTS idx_helmet_designs_school
  ON helmet_designs (school);

CREATE UNIQUE INDEX IF NOT EXISTS idx_helmet_designs_archive_key ON helmet_designs (archive_key);

-- A design is the school's default helmet in the seasons of its primary_years (spans, as years_worn), and a
-- secondary in the other seasons it's worn: at most one design is the default in each of a school's seasons,
-- which the admin API keeps so (making a design the default for some seasons takes them from the others).

-- Whether a design (by its years_worn/year_first_worn/year_last_worn columns)
-- was worn during p_season. Prefers the precise non-contiguous years_worn
-- spans when set (an end of null: still worn); falls back to the
-- year_first_worn-year_last_worn outer bound (open-ended when year_last_worn
-- is NULL) only when years_worn is NULL.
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

-- Whether a design is the school's default helmet in p_season (one of its primary_years spans).
CREATE OR REPLACE FUNCTION helmet_primary_in_season(p_primary_years JSONB, p_season INT) RETURNS BOOLEAN AS $$
  SELECT p_primary_years IS NOT NULL AND EXISTS (
    SELECT 1 FROM jsonb_array_elements(p_primary_years) elem
    WHERE (elem->>'start')::int <= p_season AND (elem->>'end' IS NULL OR (elem->>'end')::int >= p_season)
  );
$$ LANGUAGE sql IMMUTABLE;

-- ---------------------------------------------------------------------------
-- Helmet shells: a design drawn on more than one helmet model
-- ---------------------------------------------------------------------------
-- Shells oldest first, the uniform archive's (jps531/uniform-database) list and
-- keys; which one a season shows, per level (the uniform archive uses the same
-- rule); and each design's drawings on each shell. See
-- sql/migrations/0012_helmet_shells.sql.

CREATE TABLE IF NOT EXISTS helmet_shells (
  shell       TEXT    PRIMARY KEY,
  name        TEXT    NOT NULL,
  sort_order  INTEGER NOT NULL UNIQUE
);
INSERT INTO helmet_shells (shell, name, sort_order) VALUES
  ('leather', 'Leather', 1), ('plastic', 'Plastic', 2), ('double_bar', 'Double Bar', 3),
  ('classic', 'Classic', 4), ('speed', 'Speed', 5), ('speedflex', 'Speedflex', 6)
ON CONFLICT (shell) DO NOTHING;

CREATE TABLE IF NOT EXISTS helmet_shell_rules (
  level         TEXT    NOT NULL,
  shell         TEXT    NOT NULL REFERENCES helmet_shells(shell),
  first_season  INTEGER,
  last_season   INTEGER,
  PRIMARY KEY (level, shell),
  CONSTRAINT helmet_shell_rules_span CHECK (first_season IS NULL OR last_season IS NULL OR first_season <= last_season)
);
INSERT INTO helmet_shell_rules (level, shell, first_season, last_season) VALUES
  ('high_school', 'classic', NULL, 2008), ('high_school', 'speed', 2009, 2018), ('high_school', 'speedflex', 2019, NULL)
ON CONFLICT (level, shell) DO NOTHING;

CREATE TABLE IF NOT EXISTS helmet_design_shells (
  design_id    INTEGER NOT NULL REFERENCES helmet_designs(id) ON DELETE CASCADE,
  shell        TEXT    NOT NULL REFERENCES helmet_shells(shell),
  image_left   TEXT,
  image_right  TEXT,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  archive_left  TEXT,                       -- the uniform archive's drawings, kept current by its sync
  archive_right TEXT,
  PRIMARY KEY (design_id, shell)
);

-- The shell a design shows in p_season: the level's rule picks a shell; a design without a drawing
-- in it shows the nearest shell it has, the earlier one on a tie. NULL when the design has none.
CREATE OR REPLACE FUNCTION helmet_shell_for_season(
  p_design_id INT, p_season INT, p_level TEXT DEFAULT 'high_school'
) RETURNS TEXT AS $$
  SELECT ds.shell
  FROM helmet_design_shells ds
  JOIN helmet_shells hs ON hs.shell = ds.shell
  WHERE ds.design_id = p_design_id
  ORDER BY abs(hs.sort_order - (
             SELECT rs.sort_order FROM helmet_shell_rules r JOIN helmet_shells rs ON rs.shell = r.shell
             WHERE r.level = p_level
               AND (r.first_season IS NULL OR r.first_season <= p_season)
               AND (r.last_season IS NULL OR r.last_season >= p_season)
             ORDER BY rs.sort_order LIMIT 1)) NULLS LAST,
           hs.sort_order
  LIMIT 1;
$$ LANGUAGE sql STABLE;



-- ---------------------------------------------------------------------------
-- Team logo asset history (static per asset, spans multiple seasons)
-- ---------------------------------------------------------------------------
-- One row per published logo asset version per school. A school has three
-- independent, concurrently-versioned logo lines (primary/secondary/tertiary
-- — e.g. athletic mark vs. school seal vs. wordmark), each with its own
-- year-scoped history, for its school-wide mark (program 'athletics') and for
-- each program with its own (football, baseball, ...), in a standard version
-- (for light backgrounds) and an inverse one (for dark backgrounds) — history
-- is keyed by (school, program, treatment, logo_type), not just school. The
-- site uses the athletics/standard logos only. is_primary disambiguates
-- concurrent marks *within* one logo line (a second, independent dimension
-- from logo_type, not a restatement of it) — one per (school, program,
-- treatment, logo_type), where helmet_designs.is_primary is one per season.
--
-- Simpler than helmet_designs deliberately: no years_worn-equivalent for
-- non-contiguous spans in this pass — a single year_start/year_end range
-- per row is enough for logos today. year_end IS NULL uniqueness (at most
-- one "current" row per logo line) is service-layer only, not
-- DB-enforced — same caveat helmet_designs' own history makes for messy
-- backfilled data. is_primary uniqueness, unlike that, IS DB-enforced below.

CREATE TABLE IF NOT EXISTS team_logos (
  id                    SERIAL PRIMARY KEY,
  school                TEXT    NOT NULL REFERENCES schools(school),
  logo_type             TEXT    NOT NULL CHECK (logo_type IN ('primary', 'secondary', 'tertiary')),
  program               TEXT    NOT NULL DEFAULT 'athletics' -- whose mark: the school's (athletics) or one program's
                          CONSTRAINT team_logos_program_check CHECK (program IN ('athletics', 'football', 'baseball',
                            'softball', 'mens_basketball', 'womens_basketball', 'soccer', 'volleyball')),
  treatment             TEXT    NOT NULL DEFAULT 'standard'  -- standard: for light backgrounds; inverse: for dark
                          CONSTRAINT team_logos_treatment_check CHECK (treatment IN ('standard', 'inverse')),
  image_url             TEXT,                      -- R2 path of the published asset (see image_helpers.py)
  year_start            INTEGER,                   -- NULL = unknown / as far back as known
  year_end              INTEGER,                   -- NULL = current, still in use
  is_primary            BOOLEAN NOT NULL DEFAULT FALSE,
  has_keyline           BOOLEAN NOT NULL DEFAULT FALSE, -- whether the asset has the standard keyline baked in
  notes                 TEXT,                      -- e.g. "wordmark variant", "pre-consolidation"
  source_submission_id  INTEGER,                   -- provenance, nullable; FK added below submissions
                                                     -- (submissions is defined later in this file)
  created_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
  archive_key           TEXT,                      -- the uniform archive's key, when it comes from there
  archive_image         TEXT                       -- the archive's image, kept current by its sync
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_team_logos_archive_key ON team_logos (archive_key);

CREATE INDEX IF NOT EXISTS idx_team_logos_school_mark
  ON team_logos (school, program, treatment, logo_type, year_start, year_end);

CREATE UNIQUE INDEX IF NOT EXISTS idx_team_logos_primary_per_school_mark
  ON team_logos (school, program, treatment, logo_type) WHERE is_primary;

-- Whether year_start/year_end covers p_season. NULL start = unbounded past,
-- NULL end = unbounded future/current.
CREATE OR REPLACE FUNCTION logo_covers_season(
  p_year_start INT, p_year_end INT, p_season INT
) RETURNS BOOLEAN AS $$
  SELECT (p_year_start IS NULL OR p_year_start <= p_season)
     AND (p_year_end   IS NULL OR p_year_end   >= p_season);
$$ LANGUAGE sql IMMUTABLE;


-- ---------------------------------------------------------------------------
-- Per-season class and region assignments
-- ---------------------------------------------------------------------------
-- One row per school per season. Tracks the MHSAA classification and region
-- for each school in each season, since these can change on a two-year cycle.
-- Acts as the anchor for games and region_standings foreign keys.

CREATE TABLE IF NOT EXISTS school_seasons (
  school    TEXT    NOT NULL REFERENCES schools(school),
  season    INTEGER NOT NULL,
  class     INTEGER,
  region    INTEGER,
  is_active BOOLEAN NOT NULL DEFAULT TRUE,
  PRIMARY KEY (school, season),
  -- An independent (played without a region) has no region, and no class when it had none.
  CONSTRAINT school_seasons_region_needs_class CHECK (region IS NULL OR class IS NOT NULL)
);


-- ---------------------------------------------------------------------------
-- Physical game venues
-- ---------------------------------------------------------------------------
-- Shared lookup for stadiums and fields. Referenced by games.location_id.
-- home_team identifies which school uses this as their home field; NULL for
-- neutral sites (bowl games, playoff venues, etc.).

CREATE TABLE IF NOT EXISTS locations (
  id              SERIAL PRIMARY KEY,
  name            TEXT NOT NULL,
  city            TEXT,
  home_team       TEXT,
  latitude        REAL,
  longitude       REAL,
  overrides       JSONB NOT NULL DEFAULT '{}'::jsonb,
  archive_key     TEXT,          -- the uniform archive's key for it (archive_stadiums.py)
  archive_values  JSONB,         -- what the sync last took from the archive
  UNIQUE(name, city, home_team)
);

-- Names a stadium had before the one it has now, from the uniform archive.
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


-- ---------------------------------------------------------------------------
-- Game results (school-perspective rows)
-- ---------------------------------------------------------------------------
-- One row per school per game. Each contest produces two rows — one for each
-- participating team — so points_for/against and result are always from the
-- perspective of the school column. Covers regular season and playoffs;
-- round is NULL for regular-season games.

CREATE TABLE IF NOT EXISTS games (
  school          TEXT NOT NULL,
  date            DATE NOT NULL,
  location        TEXT NOT NULL CHECK (location IN ('home', 'away', 'neutral')),
  location_id     INTEGER,
  opponent        TEXT NOT NULL,
  points_for      INTEGER,
  points_against  INTEGER,
  result          TEXT CHECK (result IN ('W', 'L', 'T')),
  final           BOOLEAN NOT NULL DEFAULT FALSE,
  game_status     TEXT CHECK (game_status IS NULL OR game_status IN (
                    'final', 'final_forfeit',
                    'end_1q', 'halftime', 'end_3q', 'end_4q',
                    'in_progress', 'end_ot',
                    'postponed', 'canceled', 'suspended', 'not_started'
                  )),
  game_quarter    SMALLINT,
  game_clock      TEXT,
  source          TEXT,
  region_game     BOOLEAN NOT NULL DEFAULT FALSE,
  season          INTEGER NOT NULL,
  round           TEXT,
  kickoff_time    TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
  overtime        INTEGER DEFAULT 0,
  pregame_prob    REAL,
  pregame_prob_computed_at TIMESTAMPTZ,
  ot_period_start_score_for     INTEGER,
  ot_period_start_score_against INTEGER,
  ot_next_possession TEXT CHECK (ot_next_possession IS NULL OR ot_next_possession IN ('for', 'against')),
  overrides       JSONB NOT NULL DEFAULT '{}'::jsonb,
  helmet_design_id INTEGER REFERENCES helmet_designs(id) ON DELETE SET NULL,
  -- The game this row is one school's side of: both schools' rows share it
  -- (backend/helpers/game_ids.py pairs them). It stays the same when the game's
  -- date changes, so submissions refer to a game by (game_id, school).
  game_id         BIGINT GENERATED BY DEFAULT AS IDENTITY,
  CONSTRAINT games_game_id_school_key UNIQUE (game_id, school) DEFERRABLE INITIALLY DEFERRED,
  FOREIGN KEY (school, season) REFERENCES school_seasons(school, season),
  FOREIGN KEY (location_id) REFERENCES locations(id) ON DELETE SET NULL,
  PRIMARY KEY (school, date)
);


CREATE INDEX IF NOT EXISTS idx_games_helmet_design
  ON games (helmet_design_id)
  WHERE helmet_design_id IS NOT NULL;


-- ---------------------------------------------------------------------------
-- Effective views — merge overrides JSONB over raw column values.
-- All reads (API and pipeline) should use these views.
-- All writes go to the base tables only; the overrides column is never written
-- by any pipeline task.
-- ---------------------------------------------------------------------------

CREATE OR REPLACE VIEW schools_effective AS
SELECT
  school,
  COALESCE(overrides->>'city', city) AS city,
  COALESCE(overrides->>'zip',  zip)  AS zip,
  COALESCE((overrides->>'latitude')::float,    latitude)        AS latitude,
  COALESCE((overrides->>'longitude')::float,   longitude)       AS longitude,
  COALESCE(overrides->>'mascot',               mascot)              AS mascot,
  COALESCE(overrides->>'primary_color',        primary_color)       AS primary_color,
  COALESCE(overrides->>'secondary_color',      secondary_color)     AS secondary_color,
  COALESCE(overrides->>'display_name',         school)              AS display_name,
  COALESCE(overrides->>'logo_primary',   logo_primary,   '') AS logo_primary,
  COALESCE(overrides->>'logo_secondary', logo_secondary, '') AS logo_secondary,
  COALESCE(overrides->>'logo_tertiary',  logo_tertiary,  '') AS logo_tertiary,
  COALESCE(overrides->>'primary_color_hex',    primary_color_hex)   AS primary_color_hex,
  COALESCE(overrides->>'secondary_color_hex',  secondary_color_hex) AS secondary_color_hex,
  overrides,
  color_variants
FROM schools;

-- ---------------------------------------------------------------------------
-- A school's past looks: mascot and colors by season
-- ---------------------------------------------------------------------------
-- schools holds a school's look now; a row here holds the look it had for a span of seasons before
-- (first_season NULL: as far back as known; last_season NULL: still). /teams?season= gives a season's
-- look from here when a row covers it. Loaded from backend/data/school_looks.csv (school_looks_pipeline);
-- overrides (moderators') win over the file, as on schools. A season with a look here and no logo in
-- team_logos covering it has no logo (never a logo the school didn't use then).

CREATE TABLE IF NOT EXISTS school_looks (
  id                  SERIAL  PRIMARY KEY,
  school              TEXT    NOT NULL REFERENCES schools(school),
  first_season        INTEGER,
  last_season         INTEGER,
  mascot              TEXT,
  primary_color       TEXT,
  secondary_color     TEXT,
  primary_color_hex   TEXT,
  secondary_color_hex TEXT,
  color_variants      JSONB,
  approximate         BOOLEAN NOT NULL DEFAULT FALSE,
  note                TEXT,
  overrides           JSONB   NOT NULL DEFAULT '{}'::jsonb,
  source              TEXT    NOT NULL DEFAULT 'file' CHECK (source IN ('file', 'moderator')),
  CONSTRAINT school_looks_span CHECK (first_season IS NULL OR last_season IS NULL OR first_season <= last_season)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_school_looks_school_first
  ON school_looks (school, COALESCE(first_season, 0));

CREATE OR REPLACE VIEW school_looks_effective AS
SELECT
  id, school,
  -- (A season override may be blank: as far back as known, or still in use.)
  CASE WHEN overrides ? 'first_season' THEN NULLIF(overrides->>'first_season', '')::int ELSE first_season END AS first_season,
  CASE WHEN overrides ? 'last_season'  THEN NULLIF(overrides->>'last_season',  '')::int ELSE last_season  END AS last_season,
  COALESCE(overrides->>'mascot',              mascot)              AS mascot,
  COALESCE(overrides->>'primary_color',       primary_color)       AS primary_color,
  COALESCE(overrides->>'secondary_color',     secondary_color)     AS secondary_color,
  COALESCE(overrides->>'primary_color_hex',   primary_color_hex)   AS primary_color_hex,
  COALESCE(overrides->>'secondary_color_hex', secondary_color_hex) AS secondary_color_hex,
  color_variants,
  COALESCE((overrides->>'approximate')::boolean, approximate) AS approximate,
  note, overrides, source
FROM school_looks;

COMMENT ON TABLE school_looks IS
  'A school''s past looks (mascot and colors) for spans of seasons; schools holds its look now. '
  'Loaded from backend/data/school_looks.csv; overrides win, as on schools.';
COMMENT ON COLUMN school_looks.first_season IS 'The look''s first season; NULL: as far back as known.';
COMMENT ON COLUMN school_looks.last_season IS 'The look''s last season; NULL: still in use.';
COMMENT ON COLUMN school_looks.source IS
  'file: from backend/data/school_looks.csv (the pipeline keeps it the file''s); moderator: added on /moderate (the pipeline leaves it).';
COMMENT ON COLUMN school_looks.approximate IS 'TRUE when the hex colors are standard shades for the named colors, not the school''s exact ones.';

CREATE OR REPLACE VIEW locations_effective AS
SELECT
  id, name, city,
  COALESCE(overrides->>'home_team',           home_team)  AS home_team,
  COALESCE((overrides->>'latitude')::float,   latitude)   AS latitude,
  COALESCE((overrides->>'longitude')::float,  longitude)  AS longitude,
  overrides
FROM locations;

-- region_game is decided by the region alignment, not by the source site:
-- a regular-season game (no playoff round) is a region game exactly when both
-- teams are in the same class and region in school_seasons for that season.
-- AHSFHS marks region games per team page and can disagree between the two
-- teams' pages or lag a realignment (e.g. Leake Central's 2026 move to 5A-2),
-- so its flag in games.region_game is no longer used. An override
-- ('region_game' in overrides) still wins for a genuine exception.
--
-- One game, one score. Each game has a row per school, each from that school's
-- AHSFHS page, and the two pages don't always update together. When one row is
-- final and the other isn't yet (its page hasn't posted the score), the other
-- row takes the final one's score (score_from_opponent), so both schools'
-- records, the standings and the odds count the game. When both rows are final
-- but their scores disagree, neither is trusted: both read as not final, with
-- no score (scores_disagree), and the daily update's email lists the game. A
-- correction (an override of final, result or the points) wins: on the row
-- itself, and failing that on the other school's row. A canceled game
-- (game_status 'canceled', from AHSFHS or an override) is never final and has
-- no score, whatever its row says.
CREATE OR REPLACE VIEW games_effective AS
SELECT
  games.school, games.date, games.season, games.opponent,
  CASE pick.mode
    WHEN 'disagree' THEN NULL
    WHEN 'canceled' THEN NULL
    WHEN 'borrow' THEN CASE other.result WHEN 'W' THEN 'L' WHEN 'L' THEN 'W' ELSE other.result END
    ELSE own.result
  END AS result,
  CASE pick.mode WHEN 'disagree' THEN FALSE WHEN 'canceled' THEN FALSE WHEN 'borrow' THEN TRUE ELSE own.final END
    AS final,
  CASE pick.mode WHEN 'borrow' THEN other.overtime ELSE own.overtime END AS overtime,
  CASE pick.mode WHEN 'disagree' THEN NULL WHEN 'borrow' THEN other.game_status ELSE own.game_status END
    AS game_status,
  CASE pick.mode WHEN 'own' THEN COALESCE((games.overrides->>'game_quarter')::smallint, games.game_quarter) END
    AS game_quarter,
  CASE pick.mode WHEN 'own' THEN COALESCE(games.overrides->>'game_clock', games.game_clock) END AS game_clock,
  games.source,
  games.helmet_design_id,
  COALESCE(games.overrides->>'location',                games.location)       AS location,
  COALESCE((games.overrides->>'location_id')::int,      games.location_id)    AS location_id,
  CASE WHEN pick.mode IN ('disagree', 'canceled') THEN NULL
       WHEN pick.mode = 'borrow' THEN other.points_against ELSE own.points_for END AS points_for,
  CASE WHEN pick.mode IN ('disagree', 'canceled') THEN NULL
       WHEN pick.mode = 'borrow' THEN other.points_for ELSE own.points_against END AS points_against,
  COALESCE(
    (games.overrides->>'region_game')::boolean,
    COALESCE(games.overrides->>'round', games.round) IS NULL AND EXISTS (
      SELECT 1
      FROM school_seasons a
      JOIN school_seasons b
        ON b.season = a.season AND b.class = a.class AND b.region = a.region
      WHERE a.school = games.school AND a.season = games.season AND b.school = games.opponent
    )
  ) AS region_game,
  COALESCE(games.overrides->>'round',                   games.round)          AS round,
  COALESCE((games.overrides->>'kickoff_time')::timestamptz, games.kickoff_time) AS kickoff_time,
  games.overrides,
  games.pregame_prob, games.pregame_prob_computed_at,
  COALESCE((games.overrides->>'ot_period_start_score_for')::int,     games.ot_period_start_score_for)     AS ot_period_start_score_for,
  COALESCE((games.overrides->>'ot_period_start_score_against')::int, games.ot_period_start_score_against) AS ot_period_start_score_against,
  COALESCE(games.overrides->>'ot_next_possession',      games.ot_next_possession) AS ot_next_possession,
  -- The game's own date, the same in both schools' rows. The two rows of one
  -- game can carry dates a day apart (each school's page is scraped on its
  -- own), and anything cut off at a date must put both rows on the same side
  -- of it. The later of the two dates wins.
  (SELECT MAX(o.date) FROM games o WHERE o.game_id = games.game_id) AS game_date,
  games.game_id,
  pick.mode = 'borrow' AS score_from_opponent,
  pick.mode = 'disagree' AS scores_disagree
FROM games
-- This row as its school's page (and any correction) has it.
CROSS JOIN LATERAL (
  SELECT
    COALESCE((games.overrides->>'final')::boolean,      games.final)
      AND COALESCE(games.overrides->>'game_status', games.game_status, '') <> 'canceled' AS final,
    COALESCE(games.overrides->>'result',                games.result)         AS result,
    COALESCE((games.overrides->>'points_for')::int,     games.points_for)     AS points_for,
    COALESCE((games.overrides->>'points_against')::int, games.points_against) AS points_against,
    COALESCE(games.overrides->>'game_status',           games.game_status)    AS game_status,
    COALESCE((games.overrides->>'overtime')::int,       games.overtime)       AS overtime,
    games.overrides ?| ARRAY['final', 'result', 'points_for', 'points_against'] AS corrected
) own
-- The other school's row of the same game, the same way (none for an out-of-state opponent).
LEFT JOIN LATERAL (
  SELECT
    COALESCE((o.overrides->>'final')::boolean,      o.final)
      AND COALESCE(o.overrides->>'game_status', o.game_status, '') <> 'canceled' AS final,
    COALESCE(o.overrides->>'result',                o.result)         AS result,
    COALESCE((o.overrides->>'points_for')::int,     o.points_for)     AS points_for,
    COALESCE((o.overrides->>'points_against')::int, o.points_against) AS points_against,
    COALESCE(o.overrides->>'game_status',           o.game_status)    AS game_status,
    COALESCE((o.overrides->>'overtime')::int,       o.overtime)       AS overtime,
    o.overrides ?| ARRAY['final', 'result', 'points_for', 'points_against'] AS corrected
  FROM games o
  WHERE o.game_id = games.game_id AND o.school = games.opponent
) other ON TRUE
CROSS JOIN LATERAL (
  SELECT CASE
    WHEN own.game_status = 'canceled' THEN 'canceled'
    WHEN own.corrected THEN 'own'
    WHEN other.corrected AND other.final IS TRUE THEN 'borrow'
    WHEN own.final IS TRUE AND other.final IS TRUE AND (
      own.points_for IS DISTINCT FROM other.points_against
      OR own.points_against IS DISTINCT FROM other.points_for
      OR own.result IS DISTINCT FROM
         (CASE other.result WHEN 'W' THEN 'L' WHEN 'L' THEN 'W' ELSE other.result END)
    ) THEN 'disagree'
    WHEN own.final IS NOT TRUE AND other.final IS TRUE AND other.result IS NOT NULL THEN 'borrow'
    ELSE 'own'
  END AS mode
) pick;


-- ---------------------------------------------------------------------------
-- Region standings and playoff scenario odds
-- ---------------------------------------------------------------------------
-- One row per school per season per pipeline run date (as_of_date). Each
-- day's run writes a new snapshot, so the API can answer "what were the odds
-- as of date X?" by finding the most recent row with as_of_date <= X. A rerun
-- on the same day replaces that day's rows; region_standings_archive keeps
-- every version written.
--
-- Unweighted odds treat all remaining outcomes as equally likely.
-- Weighted odds apply per-game win probability derived from Elo ratings
-- (see region_scenarios_pipeline.py / bracket_home_odds.py). Both variants
-- are fully computed and written by the pipeline on every run.

CREATE TABLE IF NOT EXISTS region_standings (
  school          TEXT NOT NULL,
  season          INTEGER NOT NULL,
  as_of_date      DATE NOT NULL DEFAULT CURRENT_DATE,
  class           INTEGER NOT NULL,
  region          INTEGER NOT NULL,
  wins            INTEGER NOT NULL DEFAULT 0,
  losses          INTEGER NOT NULL DEFAULT 0,
  ties            INTEGER NOT NULL DEFAULT 0,
  region_wins     INTEGER NOT NULL DEFAULT 0,
  region_losses   INTEGER NOT NULL DEFAULT 0,
  region_ties     INTEGER NOT NULL DEFAULT 0,
  odds_1st        DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  odds_2nd        DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  odds_3rd        DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  odds_4th        DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  odds_1st_weighted DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  odds_2nd_weighted DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  odds_3rd_weighted DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  odds_4th_weighted DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  odds_playoffs   DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  clinched        BOOLEAN NOT NULL DEFAULT FALSE,
  eliminated      BOOLEAN NOT NULL DEFAULT FALSE,
  coin_flip_needed BOOLEAN NOT NULL DEFAULT FALSE,
  odds_second_round DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  odds_quarterfinals DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  odds_semifinals DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  odds_finals     DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  odds_champion   DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  odds_playoffs_weighted DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  odds_second_round_weighted DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  odds_quarterfinals_weighted DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  odds_semifinals_weighted DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  odds_finals_weighted DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  odds_champion_weighted DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  odds_first_round_home DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  odds_second_round_home DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  odds_quarterfinals_home DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  odds_semifinals_home DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  odds_first_round_home_weighted DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  odds_second_round_home_weighted DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  odds_quarterfinals_home_weighted DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  odds_semifinals_home_weighted DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  computed_at     TIMESTAMPTZ,  -- when the pipeline computed this row (archive below)
  model_version   TEXT,         -- MODEL_VERSION in region_scenarios_pipeline.py
  UNIQUE (school, season, as_of_date),
  FOREIGN KEY (school, season) REFERENCES school_seasons(school, season)
);

CREATE INDEX IF NOT EXISTS idx_region_standings_lookup
  ON region_standings (school, season, as_of_date DESC);

-- ---------------------------------------------------------------------------
-- Materialized Elo ratings and RPI per school per season
-- ---------------------------------------------------------------------------
-- One row per school per season per date (as_of_date). Each pipeline run
-- writes the current ratings for its run date, alongside the region_standings
-- snapshot it computes the Projected odds from, plus one row per earlier game
-- date (rpi NULL) for the rating timeline. A rerun on the same day replaces
-- that day's rows.

CREATE TABLE IF NOT EXISTS team_ratings (
  school        TEXT    NOT NULL REFERENCES schools(school),
  season        INTEGER NOT NULL,
  as_of_date    DATE    NOT NULL DEFAULT CURRENT_DATE,
  elo           REAL    NOT NULL,
  rpi           REAL,                   -- NULL if team has < 3 completed games
  games_played  INTEGER NOT NULL,
  computed_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (school, season, as_of_date)
);

CREATE INDEX IF NOT EXISTS idx_team_ratings_lookup
  ON team_ratings (school, season, as_of_date DESC);


-- ---------------------------------------------------------------------------
-- Pre-computed region scenario data
-- ---------------------------------------------------------------------------
-- One row per season/class/region per pipeline run date (as_of_date); a
-- rerun on the same day replaces that day's row. Stores the artefacts needed to render scenario text
-- at request time without re-running the tiebreaker engine or boolean minimizer:
--   remaining_games    — ordered list of {a, b} game pairs; required to
--                        deserialize MarginCondition.satisfied_by at render time.
--   scenario_atoms     — minimized_scenarios dict (team → seed → condition-atom
--                        lists); source of truth for per-team "seed X if…" views.
--   complete_scenarios — output of enumerate_division_scenarios() (scenario_num,
--                        sub_label, game_winners, conditions_atom, seeding);
--                        source of truth for "Scenario N: … → 1. Team …" views.

CREATE TABLE IF NOT EXISTS region_scenarios (
  season              INT          NOT NULL,
  class               VARCHAR(10)  NOT NULL,
  region              INT          NOT NULL,
  as_of_date          DATE         NOT NULL DEFAULT CURRENT_DATE,
  computed_at         TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
  remaining_games     JSONB        NOT NULL,
  scenario_atoms      JSONB        NOT NULL,
  complete_scenarios  JSONB        NOT NULL,
  key_insights        JSONB        NOT NULL DEFAULT '[]'::jsonb,
  PRIMARY KEY (season, class, region, as_of_date)
);

CREATE INDEX IF NOT EXISTS idx_region_scenarios_lookup
  ON region_scenarios (season, class, region, as_of_date DESC);


-- ---------------------------------------------------------------------------
-- Region seed pairs
-- ---------------------------------------------------------------------------
-- One row per season/class/region/as_of_date, written alongside the region's
-- region_standings snapshot. Holds the probability that two teams from the
-- region land on two given playoff seeds together, which per-team seed odds
-- can't give: "Stringer is the 1 seed AND Lumberton the 4 seed". The bracket
-- matchup odds need it whenever two positions from one region can meet.
--
-- pairs / pairs_weighted: JSON arrays of [team_a, seed_a, team_b, seed_b, p]
-- with team_a < team_b, Toss-up and Projected respectively. Pairs that can't
-- happen are omitted. Readers fall back to the standings when every seed is
-- already locked (the pairs are then certain).

CREATE TABLE IF NOT EXISTS region_seed_pairs (
  season          INTEGER     NOT NULL,
  class           INTEGER     NOT NULL,
  region          INTEGER     NOT NULL,
  as_of_date      DATE        NOT NULL,
  pairs           JSONB       NOT NULL,
  pairs_weighted  JSONB       NOT NULL,
  computed_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (season, class, region, as_of_date)
);


-- ---------------------------------------------------------------------------
-- Region computation state
-- ---------------------------------------------------------------------------
-- One row per season/class/region per pipeline run date (as_of_date), written
-- with the matching region_scenarios row. Records whether that run's scenarios
-- account for margins, by the number of region games left (R):
--   R ≤ 5  — margin-sensitive scenarios; margin_sensitive = TRUE, status = 'not_needed'
--   R ≥ 6  — win/loss-only scenarios (none at all past 15); margin_sensitive = FALSE,
--            status = 'skipped'
-- The odds follow the same split: past 5 games left they score every game at a
-- 7-point margin. 'pending', 'running' and 'complete' are allowed by the CHECK
-- but never written: they belong to a background margin upgrade that doesn't
-- exist. The frontend reads only computed_at, for the "updated" time.

CREATE TABLE IF NOT EXISTS region_computation_state (
  season                  INTEGER NOT NULL,
  class                   INTEGER NOT NULL,
  region                  INTEGER NOT NULL,
  as_of_date              DATE    NOT NULL DEFAULT CURRENT_DATE,
  r_remaining             INTEGER NOT NULL,
  margin_sensitive        BOOLEAN NOT NULL DEFAULT FALSE,
  margin_compute_status   TEXT    NOT NULL DEFAULT 'not_needed'
                          CHECK (margin_compute_status IN (
                            'not_needed',  -- R ≤ 5: scenarios account for margins
                            'pending',     -- never written (see above)
                            'running',     -- never written
                            'complete',    -- never written
                            'skipped'      -- R ≥ 6: win/loss-only scenarios
                          )),
  computed_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  margin_computed_at      TIMESTAMPTZ,        -- never written; always NULL
  PRIMARY KEY (season, class, region, as_of_date)
);

CREATE INDEX IF NOT EXISTS idx_region_computation_state_lookup
  ON region_computation_state (season, class, region, as_of_date DESC);


-- ---------------------------------------------------------------------------
-- Playoff bracket format template
-- ---------------------------------------------------------------------------
-- One row per season/class combination.  The bracket tree is implicit from
-- slot ordering: adjacent slot pairs (1,2), (3,4), … produce the same
-- round-2 matchup, pairs of round-2 winners produce round-3 matchups, etc.

CREATE TABLE IF NOT EXISTS playoff_formats (
  id               SERIAL PRIMARY KEY,
  season           INTEGER NOT NULL,
  class            INTEGER NOT NULL,  -- MHSAA classification (1-7)
  num_regions      INTEGER NOT NULL,  -- 4 for 5A-7A, 8 for 1A-4A
  seeds_per_region INTEGER NOT NULL DEFAULT 4,
  num_rounds       INTEGER NOT NULL,  -- 4 for 5A-7A (16-team), 5 for 1A-4A (32-team)
  notes            TEXT,
  UNIQUE (season, class)
);

-- ---------------------------------------------------------------------------
-- Playoff bracket format slots
-- ---------------------------------------------------------------------------
-- One row per first-round game slot.
-- home_region/home_seed is the designated home team (higher seed per rules).
-- north_south marks which half of the bracket the slot belongs to,
-- used to apply the state-championship home site rule (South hosts odd years).

CREATE TABLE IF NOT EXISTS playoff_format_slots (
  format_id    INTEGER NOT NULL REFERENCES playoff_formats(id) ON DELETE CASCADE,
  slot         INTEGER NOT NULL,  -- 1-based; adjacent pairs feed the same round-2 game
  home_region  INTEGER NOT NULL,
  home_seed    INTEGER NOT NULL,
  away_region  INTEGER NOT NULL,
  away_seed    INTEGER NOT NULL,
  north_south  TEXT NOT NULL CHECK (north_south IN ('N', 'S')),
  PRIMARY KEY (format_id, slot)
);


-- ---------------------------------------------------------------------------
-- Championship game venues
-- ---------------------------------------------------------------------------
-- One row per season/class combination recording which location hosted (or
-- will host) that class's championship game. Independent of `games` — can be
-- set before the season's Championship Game rows exist. Readers that display
-- a championship game's venue should treat an explicit games.location_id as
-- authoritative when present and fall back to this table otherwise (see
-- games.py and the bracket router).

CREATE TABLE IF NOT EXISTS championship_venues (
  season      INTEGER NOT NULL,
  class       INTEGER NOT NULL,  -- MHSAA classification
  location_id INTEGER NOT NULL REFERENCES locations(id),
  kickoff     TIMESTAMPTZ,       -- when the game starts (NULL: not known)
  PRIMARY KEY (season, class)
);


-- ---------------------------------------------------------------------------
-- User accounts and sessions
-- ---------------------------------------------------------------------------

CREATE TYPE user_role AS ENUM ('user', 'moderator', 'owner');

CREATE TABLE IF NOT EXISTS users (
    id              SERIAL          PRIMARY KEY,
    auth0_id        TEXT            NOT NULL UNIQUE,
    email           TEXT            NOT NULL DEFAULT '',
    display_name    TEXT            NOT NULL DEFAULT '',
    phone           TEXT,
    hometown        TEXT,
    role            user_role       NOT NULL DEFAULT 'user',
    favorite_team   TEXT            REFERENCES schools(school) ON DELETE SET NULL,
    is_active       BOOLEAN         NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ     NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ     NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_users_auth0_id
    ON users (auth0_id);

-- Feature flags (backend/helpers/feature_flags.py): each flag's state, set by the owner on /moderate.
CREATE TABLE IF NOT EXISTS feature_flags (
  name        TEXT        PRIMARY KEY,
  state       TEXT        NOT NULL DEFAULT 'off' CHECK (state IN ('off', 'owner', 'on')),
  updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_by  INTEGER     REFERENCES users(id) ON DELETE SET NULL
);
COMMENT ON TABLE feature_flags IS
  'The state of each feature flag declared in backend/helpers/feature_flags.py (a declared flag with no row is off; '
  'a row for a flag no longer declared is ignored). Set on /moderate by the owner.';
COMMENT ON COLUMN feature_flags.state IS
  'off: nobody sees it. owner: only the owner, in a browser signed in to /moderate in the last day. on: everyone.';
COMMENT ON COLUMN feature_flags.updated_by IS 'The user (the owner) who last set it.';
CREATE INDEX IF NOT EXISTS idx_users_role
    ON users (role) WHERE role IN ('moderator', 'owner');

-- Followed teams (M2M)
CREATE TABLE IF NOT EXISTS user_followed_teams (
    user_id     INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    school      TEXT        NOT NULL REFERENCES schools(school) ON DELETE CASCADE,
    followed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, school)
);

-- Games attended (M2M; references composite PK on games)
CREATE TABLE IF NOT EXISTS user_attended_games (
    user_id     INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    school      TEXT        NOT NULL,
    date        DATE        NOT NULL,
    attended_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, school, date),
    FOREIGN KEY (school, date) REFERENCES games(school, date) ON UPDATE CASCADE ON DELETE CASCADE
);


-- ---------------------------------------------------------------------------
-- Recompute requests: approved corrections waiting to be worked into the numbers
-- ---------------------------------------------------------------------------
-- Approving a score or date report records the season and the earliest date it
-- changes. The recompute-after-corrections flow runs once no approval has come
-- in for a while (backend/prefect/recompute_pipeline.py), recomputing the past
-- snapshots from that date and today's numbers, then deletes the row.
CREATE TABLE IF NOT EXISTS recompute_requests (
    season       INTEGER     PRIMARY KEY,
    from_date    DATE        NOT NULL,
    requested_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);


-- ---------------------------------------------------------------------------
-- Submission queue (user-submitted corrections and new assets)
-- ---------------------------------------------------------------------------

CREATE TYPE submission_type AS ENUM (
    'logo', 'helmet', 'colors', 'location', 'score', 'feedback', 'helmet_assignment', 'date',
    'archive_helmet_new', 'archive_helmet_gone'
);

-- 'accepted_pending_asset' is a terminal-ish state between pending and
-- approved: the moderator has accepted the reference (e.g. a submitted logo
-- image) but the published asset doesn't exist yet — see
-- resolve_approval_status() in backend/helpers/submission_helpers.py.
-- MANUAL STEP on any live DB that predates this: CREATE TYPE only runs on a
-- fresh install via this file; an existing DB needs, as its own statement
-- (Postgres forbids using a freshly-added enum value in the same
-- transaction that adds it):
--   ALTER TYPE submission_status ADD VALUE IF NOT EXISTS 'accepted_pending_asset';
CREATE TYPE submission_status AS ENUM ('pending', 'approved', 'rejected', 'accepted_pending_asset');

CREATE TABLE IF NOT EXISTS submissions (
    id              SERIAL              PRIMARY KEY,
    type            submission_type     NOT NULL,
    status          submission_status   NOT NULL DEFAULT 'pending',
    school          TEXT                REFERENCES schools(school) ON DELETE SET NULL,
    user_id         INTEGER             REFERENCES users(id) ON DELETE SET NULL,
    payload         JSONB               NOT NULL DEFAULT '{}'::jsonb,
    moderator_notes TEXT,
    reviewed_at     TIMESTAMPTZ,
    submitted_at    TIMESTAMPTZ         NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ         NOT NULL DEFAULT NOW(),
    helmet_design_id INTEGER            REFERENCES helmet_designs(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_submissions_type
    ON submissions (type);
CREATE INDEX IF NOT EXISTS idx_submissions_status
    ON submissions (status);
CREATE INDEX IF NOT EXISTS idx_submissions_school
    ON submissions (school) WHERE school IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_submissions_pending
    ON submissions (submitted_at DESC) WHERE status = 'pending';
CREATE INDEX IF NOT EXISTS idx_submissions_user_id
    ON submissions (user_id) WHERE user_id IS NOT NULL;

-- team_logos.source_submission_id -> submissions(id): added here (not inline on
-- team_logos' own CREATE TABLE, above) because team_logos is defined earlier in
-- this file, next to helmet_designs, and submissions doesn't exist yet at that
-- point. ADD CONSTRAINT has no IF NOT EXISTS form, so guard it the same way this
-- file keeps every other statement safely re-runnable.
DO $$ BEGIN
  ALTER TABLE team_logos
    ADD CONSTRAINT team_logos_source_submission_id_fkey
    FOREIGN KEY (source_submission_id) REFERENCES submissions(id) ON DELETE SET NULL;
EXCEPTION
  WHEN duplicate_object THEN NULL;
END $$;


-- ---------------------------------------------------------------------------
-- Table and column documentation
-- ---------------------------------------------------------------------------

-- schools

COMMENT ON TABLE schools IS
  'One row per school (ever). Stores static identity metadata '
  'location, mascot, colors identifiers. '
  'Season-varying data (class, region) lives in school_seasons.';

COMMENT ON COLUMN schools.school IS
  'Canonical school name — primary key and join key throughout the schema. '
  'Normalized via name_normalize() in data_helpers.py.';
COMMENT ON COLUMN schools.city IS
  'City where the school is located.';
COMMENT ON COLUMN schools.zip IS
  'ZIP code for the school''s address.';
COMMENT ON COLUMN schools.latitude IS
  'Latitude of the school in decimal degrees. Used for drive-time / distance calculations.';
COMMENT ON COLUMN schools.longitude IS
  'Longitude of the school in decimal degrees.';
COMMENT ON COLUMN schools.mascot IS
  'Team mascot name (e.g. "Bulldogs", "Tigers").';
COMMENT ON COLUMN schools.primary_color IS
  'Hex color string for the school''s primary team color.';
COMMENT ON COLUMN schools.secondary_color IS
  'Hex color string for the school''s secondary team color.';
COMMENT ON COLUMN schools.primary_color_hex IS
  'Hex code for the school''s primary team color (e.g. "#006400"). Derived from primary_color.';
COMMENT ON COLUMN schools.secondary_color_hex IS
  'Hex code for the school''s secondary team color (e.g. "#FFD700"). Derived from secondary_color.';
COMMENT ON COLUMN schools.color_variants IS
  'Precomputed WCAG-safe light/dark, text/ui variants of primary_color_hex/secondary_color_hex '
  '(the effective hex values, i.e. after overrides). Shape: {"primary": {...}|null, "secondary": [...], '
  '"computed_at": ISO8601, "algorithm_version": int}. primary is a single variant blob; secondary is a '
  'JSON ARRAY of variant blobs, one per comma-separated hex in secondary_color_hex (up to 5). Never '
  'computed on read — written only by backend.helpers.color_variants.recompute_color_variants(). This '
  'is derived/computed output, not a user override: it is never written through set_school_override() '
  'and is not merged by schools_effective (there is nothing to override — it already reflects the '
  'effective color by construction).';
COMMENT ON COLUMN schools.logo_primary IS
  'The primary school logo''s stored image path, cached from team_logos (sync_logo_cache): an R2 prefix '
  '(engine/... or archive/...), made a URL at read time by '
  'image_helpers.logo_url. Empty when not yet uploaded.';
COMMENT ON COLUMN schools.logo_secondary IS
  'The secondary/alternate school logo''s stored image path, as logo_primary. Empty when not yet uploaded.';
COMMENT ON COLUMN schools.logo_tertiary IS
  'The tertiary/alternate school logo''s stored image path, as logo_primary. Empty when not yet uploaded.';
COMMENT ON COLUMN schools.overrides IS
  'User-managed JSONB patch applied on read via the schools_effective view. Any key here shadows '
  'the corresponding raw column (city, zip, latitude, longitude, mascot, primary_color, secondary_color, '
  'primary_color_hex, secondary_color_hex). '
  'Known override keys: display_name (frontend-only label; falls back to school when absent), '
  'logo_primary, logo_secondary, logo_tertiary (stored image paths; empty string when absent), '
  'city, zip (e.g. a school whose NCES mailing city differs from its community/school name), '
  'latitude, longitude, mascot, primary_color, secondary_color, primary_color_hex, secondary_color_hex. '
  'Written only through set_school_override() / clear_school_override(); never by the pipeline — the '
  'NCES pipeline checks overrides ? ''city'' / ''zip'' before writing so an override is never clobbered.';


-- helmet_designs

COMMENT ON TABLE helmet_designs IS
  'One row per distinct helmet design variant worn by a school. Not season-keyed — '
  'a single design may span multiple seasons with gaps. year_first_worn / year_last_worn '
  'are the outer bounds; years_worn encodes non-contiguous spans in detail. '
  'id is the sole unique identifier; no composite uniqueness constraint is enforced '
  'because teams can wear multiple distinct helmets within the same year.';

COMMENT ON COLUMN helmet_designs.school IS
  'FK to schools(school). Canonical school name.';
COMMENT ON COLUMN helmet_designs.year_first_worn IS
  'First season this design was worn. The lower bound of the wear span.';
COMMENT ON COLUMN helmet_designs.year_last_worn IS
  'Last season this design was worn. NULL means the design is still in current use.';
COMMENT ON COLUMN helmet_designs.years_worn IS
  'JSONB array of {start, end} range objects encoding non-contiguous wear spans '
  '(e.g. [{"start": 2009, "end": 2013}, {"start": 2022, "end": null}]; an end of null: still worn). '
  'NULL if the school wore the design continuously from year_first_worn to year_last_worn.';
COMMENT ON COLUMN helmet_designs.primary_years IS
  'The seasons this design is the school''s default helmet: {start, end} spans as years_worn, within the '
  'seasons it''s worn; a secondary in the others. NULL when it''s never the default. At most one design is the '
  'default in each of a school''s seasons (the admin API takes a season from the others); helmet_primary_in_season().';
COMMENT ON COLUMN helmet_designs.photo IS
  'A real-life photograph of the helmet: an R2 prefix (engine/helmets/{id}/photo/{hash}/).';
COMMENT ON COLUMN helmet_designs.color IS
  'Primary helmet shell color (e.g. "matte black", "metallic gold").';
COMMENT ON COLUMN helmet_designs.finish IS
  'Surface finish of the helmet shell (e.g. "matte", "gloss", "chrome", "satin").';
COMMENT ON COLUMN helmet_designs.facemask_color IS
  'Color of the facemask (e.g. "white", "black", "gray").';
COMMENT ON COLUMN helmet_designs.logo IS
  'Free-text description of the helmet logo (e.g. "outlined script W", "block G with shadow").';
COMMENT ON COLUMN helmet_designs.stripe IS
  'Free-text description of any stripe pattern (e.g. "single center stripe", "dual side stripes").';
COMMENT ON COLUMN helmet_designs.tags IS
  'Array of metadata tags for filtering and discovery '
  '(e.g. ARRAY[''throwback'', ''alternate'', ''special edition'']). '
  'Queryable via: %s = ANY(tags).';
COMMENT ON COLUMN helmet_designs.notes IS
  'Free-text catch-all for details that do not fit a structured column '
  '(e.g. "worn only for rivalry games", "limited-edition homecoming helmet").';
COMMENT ON TABLE helmet_shells IS
  'Helmet shells (models), oldest first by sort_order: the uniform archive''s list and keys.';
COMMENT ON TABLE helmet_shell_rules IS
  'Which shell a season shows, per level (high_school today): a shell is shown from first_season through '
  'last_season (NULL: open). helmet_shell_for_season() applies it. The uniform archive uses the same rule.';
COMMENT ON TABLE helmet_design_shells IS
  'A helmet design''s drawings on one shell: facing left and facing right (stored image paths). One row per '
  'design and shell; which one a season shows is helmet_shell_for_season().';
COMMENT ON COLUMN helmet_design_shells.image_left IS
  'The drawing facing left: an R2 prefix (engine/... or archive/...).';
COMMENT ON COLUMN helmet_design_shells.image_right IS
  'The drawing facing right: an R2 prefix (engine/... or archive/...).';
COMMENT ON COLUMN helmet_designs.archive_key IS
  'The uniform archive''s key for this design (e.g. Raleigh/2017 Maroon), when it comes from the archive; '
  'NULL for the engine''s own. backend.helpers.uniform_archive keeps its shells'' archive paths current.';
COMMENT ON COLUMN helmet_design_shells.archive_left IS
  'The uniform archive''s drawing facing left (an archive/... prefix), kept current by the archive sync; '
  'NULL when the archive has none. image_left shows it unless a moderator uploaded our own.';
COMMENT ON COLUMN helmet_design_shells.archive_right IS
  'The uniform archive''s drawing facing right (an archive/... prefix), kept current by the archive sync; '
  'NULL when the archive has none. image_right shows it unless a moderator uploaded our own.';


-- team_logos

COMMENT ON TABLE team_logos IS
  'One row per published logo asset version per school. Mirrors helmet_designs: a '
  'submitted image is a reference only (see submissions.payload''s logo shape); the '
  'published asset here is always recreated by a moderator to a standard format. '
  'History is keyed by (school, program, treatment, logo_type) — each of a school''s '
  'primary/secondary/tertiary logo lines, for each program and treatment, gets independent '
  'year-scoped history. Never computed on read: resolution '
  '(GET /teams/{team}/logos/resolved) queries this table directly, and '
  'schools.logo_primary/secondary/tertiary are kept in sync as cached pointers by '
  'backend.helpers.logo_helpers.sync_logo_cache(), called after every write here, from '
  'the athletics/standard rows only.';

COMMENT ON COLUMN team_logos.school IS
  'FK to schools(school).';
COMMENT ON COLUMN team_logos.logo_type IS
  'Which of the school''s three logo slots this row versions: primary, secondary, or '
  'tertiary. Independent of is_primary — see table comment.';
COMMENT ON COLUMN team_logos.program IS
  'Whose mark this is: athletics (the school-wide mark) or one program (football, baseball, softball, '
  'mens_basketball, womens_basketball, soccer, volleyball), the uniform archive''s list as lowercase codes. '
  'The site and the schools.logo_* cache use athletics logos only.';
COMMENT ON COLUMN team_logos.treatment IS
  'standard (for light backgrounds) or inverse (for dark backgrounds). An inverse logo often has no keyline '
  'on purpose, so only standard logos are on the re-cut list. The site and the schools.logo_* cache use '
  'standard logos only.';
COMMENT ON COLUMN team_logos.image_url IS
  'The published asset''s stored image path: an R2 prefix (engine/logos/{id}/{hash}/, or archive/... from '
  'the uniform archive). NULL until a moderator uploads one via '
  'POST /api/v1/images/team-logos/{id}.';
COMMENT ON COLUMN team_logos.year_start IS
  'First season (inclusive) this asset was in use. NULL = unknown / as far back as known.';
COMMENT ON COLUMN team_logos.year_end IS
  'Last season (inclusive) this asset was in use. NULL = current, still in use. At most '
  'one row per (school, program, treatment, logo_type) should have year_end IS NULL — enforced in the '
  'service layer (sync_logo_cache / the admin CRUD endpoints), not a DB constraint, '
  'since historical data will be messy during backfill.';
COMMENT ON COLUMN team_logos.is_primary IS
  'Disambiguates concurrent marks within one (program, treatment, logo_type) when a team has more than one '
  'active row for it (e.g. mid-transition between two "primary" marks). At most one is_primary row per '
  '(school, program, treatment, logo_type) is DB-enforced via idx_team_logos_primary_per_school_mark.';
COMMENT ON COLUMN team_logos.has_keyline IS
  'Whether the published asset has the standard white keyline baked in. A standard logo without one '
  'is on the re-cut backlog (GET /admin/logos/needs-recut); an inverse logo often has none on purpose.';
COMMENT ON COLUMN team_logos.notes IS
  'Free-text catch-all (e.g. "wordmark variant", "pre-consolidation").';
COMMENT ON COLUMN team_logos.archive_key IS
  'The uniform archive''s key for this logo (e.g. Raleigh/Athletics Primary/standard), when it comes from '
  'the archive; NULL for the engine''s own.';
COMMENT ON COLUMN team_logos.archive_image IS
  'The uniform archive''s image for this logo (an archive/... prefix), kept current by the archive sync. '
  'image_url shows it unless a moderator uploaded our own.';
COMMENT ON COLUMN team_logos.source_submission_id IS
  'FK to submissions(id). Set when this row was created from an accepted logo '
  'submission via POST /admin/logos with from_submission_id — closes the loop from '
  'published asset back to the contributor''s reference. The direction is reversed '
  'from helmet_designs: submissions carries the FK to helmet_designs, but team_logos '
  'carries the FK to submissions, since there is no per-type link column on '
  'submissions (see submissions.status comment) — creating this row also flips the '
  'source submission''s status to approved in the same transaction.';


-- school_seasons

COMMENT ON TABLE school_seasons IS
  'One row per school per season. Tracks MHSAA classification and region '
  'assignments, which can change on a two-year reclassification cycle. '
  'FK anchor for games and region_standings.';

COMMENT ON COLUMN school_seasons.school IS
  'FK to schools(school). Canonical school name.';
COMMENT ON COLUMN school_seasons.season IS
  'Four-digit season year (e.g. 2025). Part of the primary key.';
COMMENT ON COLUMN school_seasons.class IS
  'MHSAA classification 1-7 (1A smallest enrollment, 7A largest). NULL for an independent '
  'that had no class that season.';
COMMENT ON COLUMN school_seasons.region IS
  'Region number within the classification for this season (1-indexed). NULL for an '
  'independent: a school that played that season without a region.';
COMMENT ON COLUMN school_seasons.is_active IS
  'FALSE for schools that withdrew, merged, or were otherwise removed mid-season. '
  'Inactive schools are excluded from standings and scenario calculations.';


-- locations

COMMENT ON TABLE locations IS
  'Physical venues where games are played. Referenced by games.location_id. '
  'Neutral-site games (e.g. playoff bowl games) may share a venue across many games.';

COMMENT ON COLUMN locations.name IS
  'Venue name (e.g. "Veterans Memorial Stadium").';
COMMENT ON COLUMN locations.city IS
  'City where the venue is located.';
COMMENT ON COLUMN locations.home_team IS
  'School that uses this venue as its home field, if applicable. NULL for neutral sites.';
COMMENT ON COLUMN locations.latitude IS
  'Latitude of the venue in decimal degrees. Used for drive-time / distance calculations.';
COMMENT ON COLUMN locations.longitude IS
  'Longitude of the venue in decimal degrees.';
COMMENT ON COLUMN locations.overrides IS
  'User-managed JSONB patch applied on read via the locations_effective view. Any key here shadows '
  'the corresponding raw column (home_team, latitude, longitude). '
  'Written only through set_location_override() / clear_location_override(); never by the pipeline.';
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


-- games

COMMENT ON TABLE games IS
  'One row per school per game. Each contest produces two rows — one for each team — '
  'so points_for/points_against are always from the perspective of the school column.';

COMMENT ON COLUMN games.school IS
  'The school this row describes. points_for/against and result are from this school''s perspective.';
COMMENT ON COLUMN games.date IS
  'Date the game was played. Part of the primary key with school.';
COMMENT ON COLUMN games.location IS
  'Whether this school was the home, away, or neutral-site team for this game.';
COMMENT ON COLUMN games.location_id IS
  'FK to locations. NULL if the venue is unknown or not yet geocoded.';
COMMENT ON COLUMN games.opponent IS
  'Name of the opposing school, normalized to match schools.school.';
COMMENT ON COLUMN games.points_for IS
  'Points scored by this school. NULL if the game has not yet been played.';
COMMENT ON COLUMN games.points_against IS
  'Points scored by the opponent. NULL if the game has not yet been played.';
COMMENT ON COLUMN games.result IS
  'W/L/T from this school''s perspective. NULL until the game is final.';
COMMENT ON COLUMN games.final IS
  'TRUE once the game result is confirmed. A game can have a game_status without being final '
  '(e.g. postponed games show a status before they are rescheduled).';
COMMENT ON COLUMN games.game_status IS
  'Normalized game status. One of: final, final_forfeit, end_1q, halftime, end_3q, end_4q, '
  'in_progress, end_ot, postponed, canceled, suspended, not_started. '
  'NULL for legacy rows inserted before normalization was enforced.';
COMMENT ON COLUMN games.game_quarter IS
  'Current quarter (1–4 for regulation; 5 = OT1, 6 = OT2, etc.). '
  'Only populated when game_status is in_progress or end_ot. NULL otherwise.';
COMMENT ON COLUMN games.game_clock IS
  'Clock remaining within the current regulation quarter in "MM:SS" format. '
  'Always NULL for OT (MHSAA overtime is untimed alternating possessions). '
  'Only populated when game_status is in_progress during regulation.';
COMMENT ON COLUMN games.source IS
  'Data source that provided this game record (e.g. "maxpreps", "mhsaa").';
COMMENT ON COLUMN games.region_game IS
  'The source site''s region-game mark (AHSFHS''s asterisk), kept for reference. '
  'games_effective ignores it: there a regular-season game is a region game when both '
  'schools share the same class and region in school_seasons for that season.';
COMMENT ON COLUMN games.season IS
  'Four-digit season year. Needed to join back to schools.';
COMMENT ON COLUMN games.round IS
  'Playoff round label (e.g. "first_round", "quarterfinals"). NULL for regular-season games.';
COMMENT ON COLUMN games.kickoff_time IS
  'Scheduled kickoff timestamp with timezone. Defaults to current time at insert; '
  'may not reflect the actual kickoff until the data source provides it.';
COMMENT ON COLUMN games.overtime IS
  'Number of overtime periods played. 0 for regulation finishes.';
COMMENT ON COLUMN games.overrides IS
  'User-managed JSONB patch applied on read via the games_effective view. Any key here shadows '
  'the corresponding raw column (result, overtime, game_status, game_quarter, game_clock, '
  'location, location_id, points_for, points_against, region_game, round, kickoff_time, '
  'ot_period_start_score_for, ot_period_start_score_against, ot_next_possession). '
  'Written only through set_game_override() / clear_game_override(); never by the pipeline. '
  'Note: this view coalesces a ''result'' override, but the admin API does not currently expose '
  '''result'' as a settable field (see GameOverrideField in backend/api/models/requests.py) — '
  'a result correction today goes through points_for/points_against instead.';
COMMENT ON COLUMN games.helmet_design_id IS
  'FK to helmet_designs(id). The helmet design this school wore in this game. '
  'NULL until manually designated. Not written by any pipeline — updated manually only.';


-- region_standings

COMMENT ON TABLE region_standings IS
  'Pre-computed seeding probabilities for each school, one snapshot per school per day '
  '(a same-day rerun replaces it; region_standings_archive keeps every version). '
  'Unweighted (Toss-up) odds treat every remaining winner as equally likely. '
  'Weighted (Projected) odds use each game''s win probability from Elo ratings.';

COMMENT ON COLUMN region_standings.school IS
  'School name; FK to schools(school, season).';
COMMENT ON COLUMN region_standings.season IS
  'Season year; FK to schools(school, season).';
COMMENT ON COLUMN region_standings.as_of_date IS
  'Pipeline run date this snapshot was written. A same-day rerun replaces the row; query with as_of_date <= X to get historical odds.';
COMMENT ON COLUMN region_standings.class IS
  'Denormalized from schools for query convenience.';
COMMENT ON COLUMN region_standings.region IS
  'Denormalized from schools for query convenience.';
COMMENT ON COLUMN region_standings.wins IS
  'Overall wins (all games, including non-region).';
COMMENT ON COLUMN region_standings.losses IS
  'Overall losses (all games, including non-region).';
COMMENT ON COLUMN region_standings.ties IS
  'Overall ties (all games, including non-region).';
COMMENT ON COLUMN region_standings.region_wins IS
  'Wins in region games only. Used as the primary sort key for seeding.';
COMMENT ON COLUMN region_standings.region_losses IS
  'Losses in region games only.';
COMMENT ON COLUMN region_standings.region_ties IS
  'Ties in region games only.';

COMMENT ON COLUMN region_standings.odds_1st IS
  'Fraction of equally-weighted remaining-game outcome scenarios where this school '
  'finishes 1st in the region.';
COMMENT ON COLUMN region_standings.odds_2nd IS
  'Fraction of equally-weighted scenarios where this school finishes 2nd.';
COMMENT ON COLUMN region_standings.odds_3rd IS
  'Fraction of equally-weighted scenarios where this school finishes 3rd.';
COMMENT ON COLUMN region_standings.odds_4th IS
  'Fraction of equally-weighted scenarios where this school finishes 4th.';

COMMENT ON COLUMN region_standings.odds_1st_weighted IS
  'Like odds_1st but each scenario is weighted by the product of per-game win probabilities '
  'derived from Elo ratings. Computed by determine_odds() in region_scenarios_pipeline.py.';
COMMENT ON COLUMN region_standings.odds_2nd_weighted IS
  'Elo-weighted version of odds_2nd.';
COMMENT ON COLUMN region_standings.odds_3rd_weighted IS
  'Elo-weighted version of odds_3rd.';
COMMENT ON COLUMN region_standings.odds_4th_weighted IS
  'Elo-weighted version of odds_4th.';

COMMENT ON COLUMN region_standings.odds_playoffs IS
  'Probability of finishing in the top 4 (making the playoffs). '
  'Equals odds_1st + odds_2nd + odds_3rd + odds_4th before tiebreaker edge cases.';
COMMENT ON COLUMN region_standings.clinched IS
  'TRUE if the school has locked in a top-4 finish regardless of remaining results.';
COMMENT ON COLUMN region_standings.eliminated IS
  'TRUE if the school cannot finish top-4 regardless of remaining results.';
COMMENT ON COLUMN region_standings.coin_flip_needed IS
  'TRUE if at least one scenario requires a coin flip to resolve a tiebreaker '
  '(all 7 MHSAA tiebreaker steps exhausted).';

COMMENT ON COLUMN region_standings.odds_second_round IS
  'Probability of advancing past the first round of the playoffs. '
  'Computed by compute_bracket_odds() in helpers/scenarios.py as p_playoffs * 0.5^rounds_needed.';
COMMENT ON COLUMN region_standings.odds_quarterfinals IS
  'Probability of reaching the quarterfinals.';
COMMENT ON COLUMN region_standings.odds_semifinals IS
  'Probability of reaching the semifinals.';
COMMENT ON COLUMN region_standings.odds_finals IS
  'Probability of reaching the state championship game.';
COMMENT ON COLUMN region_standings.odds_champion IS
  'Probability of winning the state championship.';

COMMENT ON COLUMN region_standings.odds_playoffs_weighted IS
  'Elo-weighted version of odds_playoffs.';
COMMENT ON COLUMN region_standings.odds_second_round_weighted IS
  'Elo-weighted version of odds_second_round.';
COMMENT ON COLUMN region_standings.odds_quarterfinals_weighted IS
  'Elo-weighted version of odds_quarterfinals.';
COMMENT ON COLUMN region_standings.odds_semifinals_weighted IS
  'Elo-weighted version of odds_semifinals.';
COMMENT ON COLUMN region_standings.odds_finals_weighted IS
  'Elo-weighted version of odds_finals.';
COMMENT ON COLUMN region_standings.odds_champion_weighted IS
  'Elo-weighted version of odds_champion.';

COMMENT ON COLUMN region_standings.odds_first_round_home IS
  'p_host_given_reach probability of hosting the first-round playoff game: P(hosts R1 | reaches R1). '
  'Computed by the pipeline as first_round_home_overall / p_playoffs.';
COMMENT ON COLUMN region_standings.odds_second_round_home IS
  'p_host_given_reach probability of hosting a second-round playoff game: P(hosts R2 | reaches R2).';
COMMENT ON COLUMN region_standings.odds_quarterfinals_home IS
  'p_host_given_reach probability of hosting a quarterfinal game: P(hosts QF | reaches QF).';
COMMENT ON COLUMN region_standings.odds_semifinals_home IS
  'p_host_given_reach probability of hosting a semifinal game: P(hosts SF | reaches SF).';

COMMENT ON COLUMN region_standings.odds_first_round_home_weighted IS
  'Elo-weighted version of odds_first_round_home. Computed by helpers/bracket_home_odds.py '
  'using Elo-derived matchup probabilities (e.g. compute_second_round_home_odds() for the '
  'analogous second-round column).';
COMMENT ON COLUMN region_standings.odds_second_round_home_weighted IS
  'Elo-weighted version of odds_second_round_home.';
COMMENT ON COLUMN region_standings.odds_quarterfinals_home_weighted IS
  'Elo-weighted version of odds_quarterfinals_home.';
COMMENT ON COLUMN region_standings.odds_semifinals_home_weighted IS
  'Elo-weighted version of odds_semifinals_home.';


-- team_ratings

COMMENT ON TABLE team_ratings IS
  'Elo ratings and RPI for each school, one row per school per season per date. '
  'Each pipeline run writes its run date''s ratings (with RPI) and one row per earlier '
  'game date (RPI NULL); a rerun on the same day replaces that day''s rows.';

COMMENT ON COLUMN team_ratings.school IS
  'FK to schools(school). Canonical school name.';
COMMENT ON COLUMN team_ratings.season IS
  'Four-digit season year. Part of the primary key.';
COMMENT ON COLUMN team_ratings.as_of_date IS
  'Pipeline run date these ratings were computed. Part of the primary key; '
  'query with as_of_date DESC to get the most recent ratings for a school.';
COMMENT ON COLUMN team_ratings.elo IS
  'Elo rating after processing all completed games for the season in chronological '
  'order. Starting rating blends the prior-season final Elo with the classification '
  'prior (1A=1000, 7A=1300, step 50) using EloConfig.carryover_factor (default 0.50). '
  'First-season teams (no prior row) start at the classification prior. '
  'Updates use a margin-of-victory multiplier loosely modelled on FiveThirtyEight''s.';
COMMENT ON COLUMN team_ratings.rpi IS
  'Rating Percentage Index: 0.25*WP + 0.50*OWP + 0.25*OOWP. '
  'Stored for display context only; does not affect win probability calculations. '
  'NULL when the team has fewer than 3 completed games, and on the per-game-date rows.';
COMMENT ON COLUMN team_ratings.games_played IS
  'Number of completed, scored games processed when computing these ratings.';
COMMENT ON COLUMN team_ratings.computed_at IS
  'When the pipeline wrote this row.';


-- region_scenarios

COMMENT ON TABLE region_scenarios IS
  'Pre-computed scenario data for each season/class/region, one row per pipeline run '
  'date (a same-day rerun replaces it). Avoids re-running the tiebreaker engine '
  'and boolean minimizer on every frontend request.';

COMMENT ON COLUMN region_scenarios.season IS
  'Four-digit season year. Part of the primary key.';
COMMENT ON COLUMN region_scenarios.class IS
  'MHSAA classification (1-7). Part of the primary key.';
COMMENT ON COLUMN region_scenarios.region IS
  'Region number within the classification. Part of the primary key.';
COMMENT ON COLUMN region_scenarios.as_of_date IS
  'Pipeline run date this scenario snapshot was written. Used with as_of_date DESC index to retrieve the latest or a historical snapshot for a given region.';
COMMENT ON COLUMN region_scenarios.computed_at IS
  'Timestamp when the pipeline wrote this snapshot. More precise than as_of_date for auditing run order.';

COMMENT ON COLUMN region_scenarios.remaining_games IS
  'Ordered JSON array of {a, b} game-pair objects for the remaining region games. '
  'Required to deserialize MarginCondition.satisfied_by correctly at render time.';

COMMENT ON COLUMN region_scenarios.scenario_atoms IS
  'Serialized minimized_scenarios dict: team → seed → list of condition-atom lists. '
  'Source of truth for the per-team "seed X if…" text view.';

COMMENT ON COLUMN region_scenarios.complete_scenarios IS
  'Serialized output of enumerate_division_scenarios(): list of scenario dicts '
  'with scenario_num, sub_label, game_winners, conditions_atom, and seeding. '
  'Source of truth for the "Scenario N: … → 1. Team …" complete-seedings view.';

COMMENT ON COLUMN region_scenarios.key_insights IS
  'Serialized list of KeyInsight objects extracted from scenario_atoms. '
  'Each insight is a simple, unconditionally-true conditional statement about a team''s '
  'seeding or playoff status (e.g. "Taylorsville clinches 1st seed: Taylorsville beats Stringer"). '
  'Each is checked against every winner, margin and score meeting its conditions. '
  'Shown as cards when 6 to 10 region games remain, and used in the region headline. '
  'Empty array when no actionable insights exist (always, past 10 games left).';


-- region_computation_state

COMMENT ON TABLE region_computation_state IS
  'Whether each region''s stored scenarios account for margins, one row per '
  'season/class/region per pipeline run date, written with the matching region_scenarios '
  'row. The frontend reads only computed_at, for the "updated" time.';


COMMENT ON COLUMN region_computation_state.season IS
  'Four-digit season year. Part of the primary key.';
COMMENT ON COLUMN region_computation_state.class IS
  'MHSAA classification (1-7). Part of the primary key.';
COMMENT ON COLUMN region_computation_state.region IS
  'Region number within the classification. Part of the primary key.';
COMMENT ON COLUMN region_computation_state.as_of_date IS
  'Pipeline run date this computation-state row was written. Part of the primary key so each pipeline run produces its own snapshot alongside the matching region_scenarios row.';
COMMENT ON COLUMN region_computation_state.r_remaining IS
  'Number of unplayed region games at the time of last computation. '
  'Determines which tier applies: ≤5 margin-sensitive scenarios, 6-15 win/loss-only, '
  '>15 no scenarios (Monte Carlo odds).';
COMMENT ON COLUMN region_computation_state.margin_sensitive IS
  'TRUE when the stored scenarios account for margins (R≤5). FALSE when they are '
  'win/loss-only (R≥6): every game is then scored at a 7-point margin, in the '
  'scenarios and the odds.';
COMMENT ON COLUMN region_computation_state.margin_compute_status IS
  'not_needed: R≤5, scenarios account for margins. skipped: R≥6, win/loss-only. '
  'pending/running/complete are allowed but never written.';
COMMENT ON COLUMN region_computation_state.computed_at IS
  'When the pipeline wrote this row.';
COMMENT ON COLUMN region_computation_state.margin_computed_at IS
  'Never written; always NULL.';

-- playoff_formats

COMMENT ON TABLE playoff_formats IS
  'Bracket format template for each season/class combination. '
  'Defines bracket size and round count; slot-level matchups live in playoff_format_slots.';

COMMENT ON COLUMN playoff_formats.season IS
  'Four-digit season year this format applies to. Part of the unique key with class.';
COMMENT ON COLUMN playoff_formats.class IS
  'MHSAA classification (1-7). 1A-4A use 8-region 32-team brackets; '
  '5A-7A use 4-region 16-team brackets.';
COMMENT ON COLUMN playoff_formats.num_regions IS
  '4 for classes 5A-7A, 8 for classes 1A-4A.';
COMMENT ON COLUMN playoff_formats.seeds_per_region IS
  'Number of playoff qualifiers per region. Always 4 under current MHSAA rules.';
COMMENT ON COLUMN playoff_formats.num_rounds IS
  '4 for 16-team brackets (5A-7A), 5 for 32-team brackets (1A-4A).';
COMMENT ON COLUMN playoff_formats.notes IS
  'Optional human-readable label for this format (e.g. "7A — 16-team bracket"). '
  'Informational only; not used by the engine.';


-- playoff_format_slots

COMMENT ON TABLE playoff_format_slots IS
  'First-round matchup slots for a given playoff format. '
  'Adjacent slot pairs (1,2), (3,4), … feed the same round-2 game, '
  'forming an implicit bracket tree.';

COMMENT ON COLUMN playoff_format_slots.format_id IS
  'FK to playoff_formats(id). Cascades on delete so removing a format removes all its slots.';
COMMENT ON COLUMN playoff_format_slots.slot IS
  '1-based slot index within the bracket. Adjacent pairs determine round-2 opponents.';
COMMENT ON COLUMN playoff_format_slots.home_region IS
  'Region of the designated home team per MHSAA seeding rules.';
COMMENT ON COLUMN playoff_format_slots.home_seed IS
  'Seed (1-4) of the designated home team within home_region.';
COMMENT ON COLUMN playoff_format_slots.away_region IS
  'Region of the designated away team.';
COMMENT ON COLUMN playoff_format_slots.away_seed IS
  'Seed (1-4) of the designated away team within away_region.';
COMMENT ON COLUMN playoff_format_slots.north_south IS
  'Which half of the bracket this slot belongs to (N=North, S=South). '
  'Used to apply the state-championship home-site rule: South hosts in odd years.';


-- championship_venues

COMMENT ON TABLE championship_venues IS
  'One row per season/class recording which location hosted (or will host) that class''s '
  'championship game. Independent of games — can be set before the season''s Championship '
  'Game rows exist. Read via GET /api/v1/championships and written via the admin '
  'championship-venue endpoints. Readers displaying a championship game''s venue should treat '
  'an explicit games.location_id as authoritative when present and fall back to this table '
  'otherwise (see games.py and the bracket router).';

COMMENT ON COLUMN championship_venues.season IS
  'Four-digit season year. Part of the primary key with class.';
COMMENT ON COLUMN championship_venues.class IS
  'MHSAA classification (1-7). Part of the primary key with season.';
COMMENT ON COLUMN championship_venues.kickoff IS
  'When the championship game starts (NULL: not known). Shown under its venue on the bracket. '
  'A moderator''s kickoff_time override on the Championship Game rows wins over it.';
COMMENT ON COLUMN championship_venues.location_id IS
  'FK to locations(id). The venue hosting this season/class''s championship game. '
  'Set via POST /api/v1/admin/championship-venue, which also stamps the venue onto '
  'the matching Championship Game rows in games.location_id.';


-- submissions

COMMENT ON TABLE submissions IS
  'Polymorphic user submission queue. One row per submission regardless of type. '
  'Type-specific fields live in the payload JSONB column. '
  'Approved submissions are auto-applied to live DB tables via the moderation endpoint; '
  'helmet and logo submissions are informational only — the moderator creates the real '
  'record manually (helmet_designs via POST /admin/helmets, team_logos via POST /admin/logos), '
  'each optionally linking back to the source submission.';

COMMENT ON COLUMN submissions.id IS
  'Auto-incrementing surrogate key.';
COMMENT ON COLUMN submissions.type IS
  'Discriminator. One of: logo, helmet, colors, location, score, feedback, helmet_assignment, date, '
  'archive_helmet_new, archive_helmet_gone. Determines the shape of the payload column and the '
  'apply-on-approve logic.';
COMMENT ON COLUMN submissions.status IS
  'Moderation state. Starts as pending; transitions via '
  'POST /api/v1/moderation/submissions/{id}/approve|reject. approve() sets status via '
  'resolve_approval_status(type): logo submissions move to accepted_pending_asset (the '
  'reference is accepted but no asset exists yet — see team_logos.source_submission_id for '
  'how the loop closes); every other type moves straight to approved. reject() is allowed '
  'from pending or accepted_pending_asset.';
COMMENT ON COLUMN submissions.school IS
  'FK to schools(school). NULL only for feedback-type submissions. '
  'SET NULL on school delete so feedback-linked rows are not lost.';
COMMENT ON COLUMN submissions.payload IS
  'JSONB object whose shape varies by type. '
  'logo: {logo_type, image_path} — image_path is the R2 key of the submission''s permanent reference '
  '      image, keyed by submission id; never promoted/renamed into production. '
  'helmet: {year_first_worn, description, year_last_worn?, currently_worn?, color?, '
  '         finish?, facemask_color?, logo_description?, stripe?, additional_notes?, '
  '         image_paths[], image_labels[]?, other_note?} — image_labels, when present, is '
  '         parallel to image_paths (one of left/right/front/logo/other per image). '
  'colors: {primary_color?: {name, hex}, secondary_colors?: [{name, hex}]}. '
  'location: {latitude, longitude}. '
  'score: {date, points_for, points_against}. '
  'feedback: {subject, message}. '
  'helmet_assignment: {date, helmet_design_id} — which design the school (school column) wore '
  '                    in the game on date. '
  'archive_helmet_new: {archive_key, design, year, color, shells: [{shell, left, right}]} — a design the '
  '                    uniform archive added (left/right are its archive/... prefixes). '
  'archive_helmet_gone: {archive_key, helmet_design_id, design, year_first_worn, year_last_worn, shells} — '
  '                     a linked design the archive no longer lists, as it was then.';
COMMENT ON COLUMN submissions.moderator_notes IS
  'Optional annotation written by the moderator at review time. '
  'Used for rejection reasons or internal notes on approved submissions.';
COMMENT ON COLUMN submissions.reviewed_at IS
  'Timestamp when the submission was approved or rejected. NULL while pending.';
COMMENT ON COLUMN submissions.submitted_at IS
  'Timestamp when the user submitted this row. Immutable after insert.';
COMMENT ON COLUMN submissions.updated_at IS
  'Timestamp of the last modification to this row (status change, notes edit).';
COMMENT ON COLUMN submissions.user_id IS
  'FK to users(id). NULL for anonymous submissions or if the user account is later deleted. '
  'SET NULL on user delete so submission history is not lost.';
COMMENT ON COLUMN submissions.helmet_design_id IS
  'FK to helmet_designs(id). Set when a moderator creates a helmet design record from this '
  '(type=''helmet'') submission via POST /admin/helmets with from_submission_id. NULL for all '
  'other types and for helmet submissions not yet linked to a design.';


-- users

COMMENT ON TABLE users IS
  'Application user accounts. One row per registered user. '
  'Roles: user (standard), moderator (can approve/reject submissions), '
  'owner (superadmin; exactly one; set during bootstrap, not via API).';

COMMENT ON COLUMN users.id IS
  'Auto-incrementing surrogate key used for FK relationships within this DB.';
COMMENT ON COLUMN users.auth0_id IS
  'Auth0 subject identifier (sub claim). Stable, unique across all Auth0 tenants. '
  'Used as the primary lookup key on every authenticated request.';
COMMENT ON COLUMN users.email IS
  'Email address synced from Auth0 at first login. May be empty string if Auth0 '
  'does not include the email claim (e.g. some social providers).';
COMMENT ON COLUMN users.display_name IS
  'Display name synced from Auth0 at first login. Editable by the user via PATCH /users/me.';
COMMENT ON COLUMN users.phone IS
  'Optional contact phone number. Not validated beyond max-length in the API.';
COMMENT ON COLUMN users.hometown IS
  'Optional free-text hometown field for user profile display.';
COMMENT ON COLUMN users.role IS
  'Role enum controlling API access. user: standard read/write of own data. '
  'moderator: can access moderation and admin endpoints. '
  'owner: can manage user roles; set directly in DB for the initial owner account.';
COMMENT ON COLUMN users.favorite_team IS
  'FK to schools(school). Optional; SET NULL if the school is removed.';
COMMENT ON COLUMN users.is_active IS
  'FALSE deactivates the account; requests return 401. Soft-delete alternative.';
COMMENT ON COLUMN users.created_at IS
  'Timestamp when the user first authenticated (row was lazy-provisioned).';
COMMENT ON COLUMN users.updated_at IS
  'Timestamp of the last modification to this row.';


-- user_followed_teams

COMMENT ON TABLE user_followed_teams IS
  'Many-to-many join between users and the schools they follow. '
  'Cascade-deletes when either the user or the school is removed.';

COMMENT ON COLUMN user_followed_teams.user_id IS
  'FK to users(id).';
COMMENT ON COLUMN user_followed_teams.school IS
  'FK to schools(school). Canonical school name.';
COMMENT ON COLUMN user_followed_teams.followed_at IS
  'Timestamp when the user followed this team.';


-- user_attended_games

COMMENT ON TABLE user_attended_games IS
  'Many-to-many join recording games a user has marked as attended. '
  'References the composite PK (school, date) on the games table. '
  'Cascade-deletes when the user or the underlying game row is removed.';

COMMENT ON COLUMN user_attended_games.user_id IS
  'FK to users(id).';
COMMENT ON COLUMN user_attended_games.school IS
  'Part of the FK to games(school, date). Canonical school name.';
COMMENT ON COLUMN user_attended_games.date IS
  'Part of the FK to games(school, date). Game date.';
COMMENT ON COLUMN user_attended_games.attended_at IS
  'Timestamp when the user marked this game as attended.';


-- ---------------------------------------------------------------------------
-- Odds snapshot archive (groundwork for publishing calibration)
-- ---------------------------------------------------------------------------
-- Every write to region_standings is appended here, whole, by a trigger, with
-- when it was computed and by which model version. region_standings is
-- rewritten (reruns, backfills, playoff cleanup); this never is. The first
-- archived version of a team's (season, as_of_date) is what was published that
-- day. See sql/migrations/2026_10_region_standings_archive.sql.

CREATE TABLE IF NOT EXISTS region_standings_archive (
  id             BIGSERIAL   PRIMARY KEY,
  school         TEXT        NOT NULL,
  season         INTEGER     NOT NULL,
  as_of_date     DATE        NOT NULL,
  class          INTEGER,
  region         INTEGER,
  computed_at    TIMESTAMPTZ,
  model_version  TEXT,
  archived_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  snapshot       JSONB       NOT NULL
);

COMMENT ON TABLE region_standings_archive IS
  'Append-only copy of every write to region_standings (see sql/migrations/2026_10_region_standings_archive.sql). '
  'The first row per (school, season, as_of_date) is what was published that day.';
COMMENT ON COLUMN region_standings_archive.snapshot IS
  'The full region_standings row as written (to_jsonb), so later schema changes never lose a field.';

CREATE INDEX IF NOT EXISTS idx_region_standings_archive_lookup
  ON region_standings_archive (season, school, as_of_date, archived_at);

CREATE OR REPLACE FUNCTION archive_region_standings() RETURNS trigger AS $$
BEGIN
  INSERT INTO region_standings_archive (school, season, as_of_date, class, region, computed_at, model_version, snapshot)
  VALUES (NEW.school, NEW.season, NEW.as_of_date, NEW.class, NEW.region, NEW.computed_at, NEW.model_version, to_jsonb(NEW));
  RETURN NULL;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS region_standings_archive_write ON region_standings;
CREATE TRIGGER region_standings_archive_write
  AFTER INSERT OR UPDATE ON region_standings
  FOR EACH ROW EXECUTE FUNCTION archive_region_standings();

-- The archive is append-only. To prune it on purpose, drop this trigger first.
CREATE OR REPLACE FUNCTION region_standings_archive_append_only() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'region_standings_archive is append-only (drop trigger region_standings_archive_guard to prune it)';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS region_standings_archive_guard ON region_standings_archive;
CREATE TRIGGER region_standings_archive_guard
  BEFORE UPDATE OR DELETE ON region_standings_archive
  FOR EACH ROW EXECUTE FUNCTION region_standings_archive_append_only();
