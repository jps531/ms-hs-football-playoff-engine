-- Apply to an existing database (init.sql only runs when the database is first
-- created). Safe to run more than once. scripts/migrate.py applies it on deploy.
--
-- ---------------------------------------------------------------------------
-- Helmet shells: a design drawn on more than one helmet model
-- ---------------------------------------------------------------------------
-- One helmet design (a school's colors, logo and stripe for a span of seasons)
-- can be drawn on several shells: Leather, Plastic, Double Bar, Classic, Speed,
-- Speedflex, oldest first, the uniform archive's (jps531/uniform-database) list
-- and keys. A design's drawings, facing left and right, move from
-- helmet_designs.image_left/image_right to helmet_design_shells, one row per
-- design and shell.
--
-- Which shell a season shows follows a fixed rule per level, the same one the
-- uniform archive uses (helmet_shell_rules). For high school: Classic through
-- 2008, Speed 2009-2018, Speedflex from 2019. A design without a drawing in that
-- shell shows the nearest shell it has, the earlier one on a tie
-- (helmet_shell_for_season).
--
-- The drawings already stored are filed under the shell the uniform archive has
-- for each design (its assets/inventory.tsv, matched by school, first season and
-- color): Speedflex if it has one, else Speed, else Classic. A design not in
-- that list is filed under Speedflex, with a notice.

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
  PRIMARY KEY (design_id, shell)
);

-- The drawings stored on helmet_designs, filed under their shell, then those columns dropped.
DO $$
DECLARE
  defaulted TEXT;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                 WHERE table_schema = 'public' AND table_name = 'helmet_designs' AND column_name = 'image_left') THEN
    RETURN;
  END IF;
  CREATE TEMP TABLE helmet_shell_inventory (school TEXT, year_first_worn INT, color TEXT, shell TEXT) ON COMMIT DROP;
  INSERT INTO helmet_shell_inventory VALUES
    ('Brandon', 2025, 'Red', 'speedflex'),
    ('Brookhaven', 2000, 'Navy', 'speedflex'),
    ('Calhoun City', 1994, 'Black', 'classic'),
    ('Calhoun City', 2020, 'Black', 'speedflex'),
    ('Calhoun City', 2025, 'Black', 'speedflex'),
    ('Columbia', 2017, 'Blue', 'speed'),
    ('Columbia', 2018, 'Blue', 'speedflex'),
    ('East Webster', 2022, 'White', 'speedflex'),
    ('Gulfport', 2023, 'Orange', 'speedflex'),
    ('Hattiesburg', 2023, 'Purple', 'speedflex'),
    ('Hattiesburg', 2023, 'White', 'speedflex'),
    ('Heidelberg', 2013, 'Blue', 'speed'),
    ('Heidelberg', 2014, 'Blue', 'speed'),
    ('Heidelberg', 2017, 'Blue', 'speed'),
    ('Heidelberg', 2018, 'Blue', 'speedflex'),
    ('Heidelberg', 2023, 'Blue', 'speedflex'),
    ('Kosciusko', 2020, 'Maroon', 'speedflex'),
    ('Kosciusko', 2022, 'Maroon', 'speedflex'),
    ('Kosciusko', 2024, 'White', 'speedflex'),
    ('Louisville', 2019, 'Red', 'speedflex'),
    ('Noxubee County', 2012, 'Blue', 'speedflex'),
    ('Noxubee County', 2025, 'Blue', 'speedflex'),
    ('Picayune', 2021, 'Maroon', 'speedflex'),
    ('Pisgah', 2018, 'Green', 'speed'),
    ('Pisgah', 2023, 'Black', 'speedflex'),
    ('Poplarville', 2013, 'Gold', 'speed'),
    ('Poplarville', 2014, 'Gold', 'speedflex'),
    ('Poplarville', 2021, 'Gold', 'speedflex'),
    ('Poplarville', 2022, 'Gold', 'speedflex'),
    ('Poplarville', 2026, 'Gold', 'speedflex'),
    ('Presbyterian Christian', 2025, 'Black', 'speedflex'),
    ('Raleigh', 1995, 'Maroon', 'classic'),
    ('Raleigh', 2004, 'Maroon', 'speed'),
    ('Raleigh', 2012, 'Maroon', 'speed'),
    ('Raleigh', 2014, 'Maroon', 'speed'),
    ('Raleigh', 2017, 'Maroon', 'speedflex'),
    ('Raleigh', 2020, 'Maroon', 'speedflex'),
    ('Raleigh', 2022, 'Maroon', 'speedflex'),
    ('Raleigh', 2024, 'White', 'speedflex'),
    ('Raleigh', 2025, 'Maroon', 'speedflex'),
    ('Raleigh', 2025, 'White', 'speedflex'),
    ('Raleigh', 2026, 'White', 'speedflex'),
    ('Seminary', 2011, 'Red', 'speedflex'),
    ('Seminary', 2021, 'Red', 'speedflex'),
    ('Simmons', 2023, 'Blue', 'speedflex'),
    ('Simmons', 2025, 'Blue', 'speedflex'),
    ('South Panola', 2004, 'Navy', 'speedflex'),
    ('Tupelo', 2022, 'Blue', 'speedflex'),
    ('Union', 2014, 'Black', 'speedflex'),
    ('Union', 2025, 'Black', 'speedflex'),
    ('Warren Central', 1988, 'Red', 'speedflex'),
    ('West Point', 2016, 'Green', 'speedflex'),
    ('Winona', 2017, 'Red', 'speed'),
    ('Winona', 2020, 'Silver', 'speedflex');
  SELECT string_agg(hd.school || ' ' || hd.year_first_worn || ' ' || COALESCE(hd.color, ''), ', ' ORDER BY hd.school, hd.year_first_worn)
    INTO defaulted
  FROM helmet_designs hd
  WHERE COALESCE(hd.image_left, hd.image_right) IS NOT NULL
    AND NOT EXISTS (SELECT 1 FROM helmet_shell_inventory i
                    WHERE i.school = hd.school AND i.year_first_worn = hd.year_first_worn AND i.color IS NOT DISTINCT FROM hd.color);
  EXECUTE $q$
    INSERT INTO helmet_design_shells (design_id, shell, image_left, image_right)
    SELECT hd.id, COALESCE(i.shell, 'speedflex'), hd.image_left, hd.image_right
    FROM helmet_designs hd
    LEFT JOIN helmet_shell_inventory i
      ON i.school = hd.school AND i.year_first_worn = hd.year_first_worn AND i.color IS NOT DISTINCT FROM hd.color
    WHERE COALESCE(hd.image_left, hd.image_right) IS NOT NULL
    ON CONFLICT (design_id, shell) DO NOTHING
  $q$;
  IF defaulted IS NOT NULL THEN
    RAISE NOTICE 'Filed under Speedflex, not in the uniform archive''s list: %', defaulted;
  END IF;
  ALTER TABLE helmet_designs DROP COLUMN image_left, DROP COLUMN image_right;
END $$;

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

COMMENT ON TABLE helmet_shells IS
  'Helmet shells (models), oldest first by sort_order: the uniform archive''s list and keys.';
COMMENT ON TABLE helmet_shell_rules IS
  'Which shell a season shows, per level (high_school today): a shell is shown from first_season through '
  'last_season (NULL: open). helmet_shell_for_season() applies it. The uniform archive uses the same rule.';
COMMENT ON TABLE helmet_design_shells IS
  'A helmet design''s drawings on one shell: facing left and facing right (Cloudinary paths). One row per '
  'design and shell; which one a season shows is helmet_shell_for_season().';
COMMENT ON COLUMN helmet_design_shells.image_left IS 'Cloudinary path of the drawing facing left.';
COMMENT ON COLUMN helmet_design_shells.image_right IS 'Cloudinary path of the drawing facing right.';
