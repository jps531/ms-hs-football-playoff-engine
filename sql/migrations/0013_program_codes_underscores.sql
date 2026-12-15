-- Apply to an existing database (init.sql only runs when the database is first
-- created). Safe to run more than once. scripts/migrate.py applies it on deploy.
--
-- ---------------------------------------------------------------------------
-- team_logos.program: the uniform archive's codes, with underscores
-- ---------------------------------------------------------------------------
-- The uniform archive (jps531/uniform-database) slugs programs with
-- underscores (mens_basketball, womens_basketball). 0010 stored them with
-- hyphens, so a logo loaded from the archive would have needed translating.
-- This renames the two codes, in the rows and in the CHECK, so both sides use
-- the same keys.

BEGIN;

ALTER TABLE team_logos DROP CONSTRAINT IF EXISTS team_logos_program_check;

UPDATE team_logos SET program = replace(program, '-', '_'), updated_at = now()
WHERE program IN ('mens-basketball', 'womens-basketball');

ALTER TABLE team_logos ADD CONSTRAINT team_logos_program_check CHECK (program IN (
  'athletics', 'football', 'baseball', 'softball', 'mens_basketball', 'womens_basketball', 'soccer', 'volleyball'));

COMMENT ON COLUMN team_logos.program IS
  'Whose mark this is: athletics (the school-wide mark) or one program (football, baseball, softball, '
  'mens_basketball, womens_basketball, soccer, volleyball), the uniform archive''s list and codes. '
  'The site and the schools.logo_* cache use athletics logos only.';

COMMIT;
