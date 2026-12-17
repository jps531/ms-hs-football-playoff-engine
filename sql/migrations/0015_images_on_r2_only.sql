-- Apply to an existing database (init.sql only runs when the database is first
-- created). Safe to run more than once. scripts/migrate.py applies it on deploy.
--
-- ---------------------------------------------------------------------------
-- Images on R2 only: submissions' image_path, and the columns' descriptions
-- ---------------------------------------------------------------------------
-- Cloudinary is gone: every image is on Cloudflare R2 (images moved by the
-- one-off move_images_to_r2 tool before this). A logo submission's payload
-- named its image cloudinary_path; it's image_path now. The image columns'
-- descriptions drop "or an older Cloudinary path".

UPDATE submissions
SET payload = (payload - 'cloudinary_path') || jsonb_build_object('image_path', payload->'cloudinary_path')
WHERE payload ? 'cloudinary_path';

COMMENT ON COLUMN schools.logo_primary IS
  'The primary school logo''s stored image path, cached from team_logos (sync_logo_cache): an R2 prefix '
  '(engine/... or archive/...), made a URL at read time by '
  'image_helpers.logo_url. Empty when not yet uploaded.';

COMMENT ON COLUMN helmet_designs.photo IS
  'A real-life photograph of the helmet: an R2 prefix (engine/helmets/{id}/photo/{hash}/).';

COMMENT ON COLUMN helmet_design_shells.image_left IS
  'The drawing facing left: an R2 prefix (engine/... or archive/...).';

COMMENT ON COLUMN helmet_design_shells.image_right IS
  'The drawing facing right: an R2 prefix (engine/... or archive/...).';

COMMENT ON COLUMN team_logos.image_url IS
  'The published asset''s stored image path: an R2 prefix (engine/logos/{id}/{hash}/, or archive/... from '
  'the uniform archive). NULL until a moderator uploads one via '
  'POST /api/v1/images/team-logos/{id}.';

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
  '                    in the game on date.';
