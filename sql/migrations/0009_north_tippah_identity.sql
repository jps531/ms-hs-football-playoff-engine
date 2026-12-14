-- North Tippah's mascot and colors: the Titans, in dark green, powder blue and navy blue, as the
-- school announced them. North Tippah (Falkner and Walnut, on Walnut's campus) starts play in 2027.
-- The hex colors are read from the color swatches in the school's announcement graphic, not
-- official codes; dark green as the primary color, powder blue as the first secondary (the generic
-- helmet's stripe), are the site owner's choice. The same values are in
-- sql/seeds/seed_mhsaa_identity.sql, so a later MHSAA directory scrape doesn't replace them.
--
-- Adds the school's row if the 2027 regions haven't loaded yet; that load fills in its location from
-- Walnut's (it only fills a school with no location). Also writes its color_variants (the colors
-- the generic helmet and team text are drawn in, per theme), as backend/helpers/color_variants.py
-- computes them from these hex colors, so no "Recompute all" is needed. Safe to run more than once.

BEGIN;

INSERT INTO schools (school) VALUES ('North Tippah') ON CONFLICT (school) DO NOTHING;

UPDATE schools SET
    mascot              = 'Titans',
    primary_color       = 'Dark green',
    secondary_color     = 'Powder blue, Navy blue',
    primary_color_hex   = '#0A4E17',
    secondary_color_hex = '#84C8E5, #091D3F'
WHERE school = 'North Tippah';

-- Only while those are its effective colors (an admin override on its colors would win over them).
UPDATE schools s SET color_variants = '{"primary": {"raw": "#0A4E17", "light": {"text": "#0A4E17", "ui": "#0A4E17", "clamp_failed": false}, "dark": {"text": "#5D9B61", "ui": "#3F7D44", "clamp_failed": false}}, "secondary": [{"raw": "#84C8E5", "light": {"text": "#3A7E99", "ui": "#5A9DB9", "clamp_failed": false}, "dark": {"text": "#84C8E5", "ui": "#84C8E5", "clamp_failed": false}}, {"raw": "#091D3F", "light": {"text": "#091D3F", "ui": "#091D3F", "clamp_failed": false}, "dark": {"text": "#758EB9", "ui": "#587199", "clamp_failed": false}}], "computed_at": "2026-12-14T00:00:00+00:00", "algorithm_version": 1}'::jsonb
FROM schools_effective e
WHERE s.school = 'North Tippah' AND e.school = 'North Tippah'
  AND e.primary_color_hex = '#0A4E17' AND e.secondary_color_hex = '#84C8E5, #091D3F';

COMMIT;
