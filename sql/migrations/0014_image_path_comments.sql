-- Apply to an existing database (init.sql only runs when the database is first
-- created). Safe to run more than once. scripts/migrate.py applies it on deploy.
--
-- ---------------------------------------------------------------------------
-- Image paths: R2 as well as Cloudinary
-- ---------------------------------------------------------------------------
-- Images are now uploaded to Cloudflare R2 (the bucket shared with the uniform
-- archive): a stored image path is an R2 prefix (engine/... or archive/...) or,
-- until they're moved, an older Cloudinary path. No data changes; this only
-- brings the columns' descriptions up to date, as in init.sql.

COMMENT ON COLUMN schools.logo_primary IS
  'The primary school logo''s stored image path, cached from team_logos (sync_logo_cache): an R2 prefix '
  '(engine/... or archive/...) or an older Cloudinary path, made a URL at read time by '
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

COMMENT ON COLUMN helmet_design_shells.image_left IS
  'The drawing facing left: an R2 prefix (engine/... or archive/...) or an older Cloudinary path.';

COMMENT ON COLUMN helmet_design_shells.image_right IS
  'The drawing facing right: an R2 prefix (engine/... or archive/...) or an older Cloudinary path.';

COMMENT ON COLUMN team_logos.image_url IS
  'The published asset''s stored image path: an R2 prefix (engine/logos/{id}/{hash}/, or archive/... from '
  'the uniform archive) or an older Cloudinary path. NULL until a moderator uploads one via '
  'POST /api/v1/images/team-logos/{id}.';

COMMENT ON COLUMN submissions.payload IS
  'JSONB object whose shape varies by type. '
  'logo: {logo_type, cloudinary_path} — cloudinary_path (its old name, kept) points to the submission''s '
  '      permanent reference image, keyed by submission id (an R2 key, or a Cloudinary path for older '
  '      submissions); never promoted/renamed into production. '
  'helmet: {year_first_worn, description, year_last_worn?, currently_worn?, color?, '
  '         finish?, facemask_color?, logo_description?, stripe?, additional_notes?, '
  '         image_paths[], image_labels[]?, other_note?} — image_labels, when present, is '
  '         parallel to image_paths (one of left/right/front/logo/other per image). '
  'colors: {primary_color?: {name, hex}, secondary_colors?: [{name, hex}]}. '
  'location: {latitude, longitude}. '
  'score: {date, points_for, points_against}. '
  'feedback: {subject, message}. '
  'helmet_assignment: {date, helmet_design_id} — which design the school (school column) wore '
  '                    in the game on date.';

COMMENT ON TABLE helmet_design_shells IS
  'A helmet design''s drawings on one shell: facing left and facing right (stored image paths). One row per '
  'design and shell; which one a season shows is helmet_shell_for_season().';

COMMENT ON COLUMN helmet_designs.photo IS
  'A real-life photograph of the helmet: an R2 prefix (engine/helmets/{id}/photo/{hash}/) or an older '
  'Cloudinary path.';
