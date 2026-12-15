-- Apply to an existing database (init.sql only runs when the database is first
-- created). Safe to run more than once. scripts/migrate.py applies it on deploy.
--
-- ---------------------------------------------------------------------------
-- A logo's program and treatment
-- ---------------------------------------------------------------------------
-- A school can have more than one set of logos: its school-wide mark
-- (athletics) and marks for single programs (football, baseball, ...), each in
-- a standard version, for light backgrounds, and an inverse one, for dark
-- backgrounds. These are the programs and treatments the uniform archive
-- (jps531/uniform-database) files its logos under, stored here as lowercase
-- codes.
--
-- Every logo already stored is the school-wide mark for light backgrounds, so
-- it takes the defaults (athletics, standard). The site, the share cards and
-- the cached schools.logo_primary/secondary/tertiary show athletics/standard
-- logos only. is_primary now marks one logo per (school, program, treatment,
-- logo_type), and the re-cut list (GET /admin/logos/needs-recut) lists standard
-- logos only: an inverse logo often has no keyline on purpose.

ALTER TABLE team_logos ADD COLUMN IF NOT EXISTS program   TEXT NOT NULL DEFAULT 'athletics';
ALTER TABLE team_logos ADD COLUMN IF NOT EXISTS treatment TEXT NOT NULL DEFAULT 'standard';

DO $$ BEGIN
  ALTER TABLE team_logos ADD CONSTRAINT team_logos_program_check CHECK (program IN (
    'athletics', 'football', 'baseball', 'softball', 'mens-basketball', 'womens-basketball', 'soccer', 'volleyball'));
EXCEPTION
  WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
  ALTER TABLE team_logos ADD CONSTRAINT team_logos_treatment_check CHECK (treatment IN ('standard', 'inverse'));
EXCEPTION
  WHEN duplicate_object THEN NULL;
END $$;

DROP INDEX IF EXISTS idx_team_logos_school_type;
CREATE INDEX IF NOT EXISTS idx_team_logos_school_mark
  ON team_logos (school, program, treatment, logo_type, year_start, year_end);

DROP INDEX IF EXISTS idx_team_logos_primary_per_school_type;
CREATE UNIQUE INDEX IF NOT EXISTS idx_team_logos_primary_per_school_mark
  ON team_logos (school, program, treatment, logo_type) WHERE is_primary;

COMMENT ON COLUMN team_logos.program IS
  'Whose mark this is: athletics (the school-wide mark) or one program (football, baseball, softball, '
  'mens-basketball, womens-basketball, soccer, volleyball), the uniform archive''s list as lowercase codes. '
  'The site and the schools.logo_* cache use athletics logos only.';
COMMENT ON COLUMN team_logos.treatment IS
  'standard (for light backgrounds) or inverse (for dark backgrounds). An inverse logo often has no keyline '
  'on purpose, so only standard logos are on the re-cut list. The site and the schools.logo_* cache use '
  'standard logos only.';
COMMENT ON COLUMN team_logos.is_primary IS
  'Disambiguates concurrent marks within one (program, treatment, logo_type) when a team has more than one '
  'active row for it (e.g. mid-transition between two "primary" marks). At most one is_primary row per '
  '(school, program, treatment, logo_type) is DB-enforced via idx_team_logos_primary_per_school_mark.';
COMMENT ON COLUMN team_logos.has_keyline IS
  'Whether the published asset has the standard white keyline baked in. A standard logo without one '
  'is on the re-cut backlog (GET /admin/logos/needs-recut); an inverse logo often has none on purpose.';
