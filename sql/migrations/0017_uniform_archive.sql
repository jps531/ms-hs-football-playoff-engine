-- Apply to an existing database (init.sql only runs when the database is first
-- created). Safe to run more than once. scripts/migrate.py applies it on deploy.
-- psql runs this outside a transaction block (no BEGIN), which ADD VALUE needs.
--
-- ---------------------------------------------------------------------------
-- Helmets and logos from the uniform archive
-- ---------------------------------------------------------------------------
-- The uniform archive (jps531/uniform-database) publishes its designs and logos
-- at archive/export/v1/football.json in the shared R2 bucket.
-- backend.helpers.uniform_archive links our rows to its entries (archive_key, its
-- key, e.g. "Raleigh/2017 Maroon") and keeps the archive's image paths beside the
-- ones shown (archive_left/archive_right, archive_image). A row shows the
-- archive's drawing unless a moderator uploaded our own: the path shown differs
-- from the archive's, and the sync leaves it alone.
--
-- A design the archive adds, or drops, waits in the moderation queue as a
-- submission: archive_helmet_new (added to the site once a moderator gives it its
-- seasons, finish and default) or archive_helmet_gone (kept with our own copy of
-- its drawings, or removed).

ALTER TYPE submission_type ADD VALUE IF NOT EXISTS 'archive_helmet_new';
ALTER TYPE submission_type ADD VALUE IF NOT EXISTS 'archive_helmet_gone';

ALTER TABLE helmet_designs ADD COLUMN IF NOT EXISTS archive_key TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS idx_helmet_designs_archive_key ON helmet_designs (archive_key);

ALTER TABLE helmet_design_shells ADD COLUMN IF NOT EXISTS archive_left TEXT;
ALTER TABLE helmet_design_shells ADD COLUMN IF NOT EXISTS archive_right TEXT;

ALTER TABLE team_logos ADD COLUMN IF NOT EXISTS archive_key TEXT;
ALTER TABLE team_logos ADD COLUMN IF NOT EXISTS archive_image TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS idx_team_logos_archive_key ON team_logos (archive_key);

COMMENT ON COLUMN helmet_designs.archive_key IS
  'The uniform archive''s key for this design (e.g. Raleigh/2017 Maroon), when it comes from the archive; '
  'NULL for the engine''s own. backend.helpers.uniform_archive keeps its shells'' archive paths current.';
COMMENT ON COLUMN helmet_design_shells.archive_left IS
  'The uniform archive''s drawing facing left (an archive/... prefix), kept current by the archive sync; '
  'NULL when the archive has none. image_left shows it unless a moderator uploaded our own.';
COMMENT ON COLUMN helmet_design_shells.archive_right IS
  'The uniform archive''s drawing facing right (an archive/... prefix), kept current by the archive sync; '
  'NULL when the archive has none. image_right shows it unless a moderator uploaded our own.';
COMMENT ON COLUMN team_logos.archive_key IS
  'The uniform archive''s key for this logo (e.g. Raleigh/Athletics Primary/standard), when it comes from '
  'the archive; NULL for the engine''s own.';
COMMENT ON COLUMN team_logos.archive_image IS
  'The uniform archive''s image for this logo (an archive/... prefix), kept current by the archive sync. '
  'image_url shows it unless a moderator uploaded our own.';
COMMENT ON COLUMN submissions.type IS
  'Discriminator. One of: logo, helmet, colors, location, score, feedback, helmet_assignment, date, '
  'archive_helmet_new, archive_helmet_gone. Determines the shape of the payload column and the '
  'apply-on-approve logic.';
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
