-- Apply to an existing database (init.sql only runs when the database is first
-- created). Safe to run more than once: a second run finds nothing to rename.
-- scripts/migrate.py applies it on deploy.
--
-- ---------------------------------------------------------------------------
-- St. Andrew’s and O’Bannon, with straight apostrophes
-- ---------------------------------------------------------------------------
-- Two schools were stored with a curly apostrophe (U+2019): St. Andrew’s and
-- O’Bannon. School names are keys shared with the uniform archive
-- (jps531/uniform-database), which uses straight ones, so they become
-- St. Andrew's and O'Bannon. The region files (backend/data/regions/) say so
-- from now on; this moves the rows already stored.
--
-- Renamed the way 2026_10_leake_central_to_leake.sql renamed Leake Central:
-- no foreign key onto schools(school) or school_seasons(school, season) is
-- ON UPDATE CASCADE, so the new school row and its seasons are added first,
-- every row is moved onto them, and the old ones are deleted.
-- user_attended_games follows games itself (ON UPDATE CASCADE).
--
-- Unlike that rename, region_standings_archive is renamed too: the name is
-- the same, only its apostrophe changes, and an archive under the old
-- spelling would no longer match the school. Its append-only guard is off
-- only for that UPDATE, and region_standings' archive trigger is off while
-- region_standings is renamed, so the rename adds no archive rows.
--
-- Left as they are: image paths (schools.logo_*, team_logos.image_url,
-- helmet_designs' images, overrides), which are the names of files stored
-- on Cloudinary, and free text people wrote (notes, users' names). A notice
-- at the end lists every column still holding a curly name.
--
-- Afterwards, run share-assets so the share images and pages carry the new
-- names.

BEGIN;

DO $$
DECLARE
  pair     TEXT[];
  old_name TEXT;
  new_name TEXT;
BEGIN
  FOREACH pair SLICE 1 IN ARRAY ARRAY[
    ARRAY['St. Andrew' || chr(8217) || 's', 'St. Andrew''s'],
    ARRAY['O' || chr(8217) || 'Bannon',     'O''Bannon']
  ] LOOP
    old_name := pair[1];
    new_name := pair[2];

    CONTINUE WHEN NOT EXISTS (SELECT 1 FROM schools WHERE school = old_name);
    IF EXISTS (SELECT 1 FROM schools WHERE school = new_name) THEN
      RAISE EXCEPTION 'Both % and % are in schools; resolve that by hand first', old_name, new_name;
    END IF;

    -- The school and its seasons under the new name (every column copied).
    INSERT INTO schools
    SELECT (jsonb_populate_record(NULL::schools, to_jsonb(s) || jsonb_build_object('school', new_name))).*
    FROM schools s WHERE s.school = old_name;
    INSERT INTO school_seasons
    SELECT (jsonb_populate_record(NULL::school_seasons, to_jsonb(ss) || jsonb_build_object('school', new_name))).*
    FROM school_seasons ss WHERE ss.school = old_name;

    -- Rows keyed by the school.
    UPDATE helmet_designs      SET school = new_name        WHERE school = old_name;
    UPDATE team_logos          SET school = new_name        WHERE school = old_name;
    UPDATE school_looks        SET school = new_name        WHERE school = old_name;
    UPDATE team_ratings        SET school = new_name        WHERE school = old_name;
    UPDATE user_followed_teams SET school = new_name        WHERE school = old_name;
    UPDATE users               SET favorite_team = new_name WHERE favorite_team = old_name;
    UPDATE submissions         SET school = new_name        WHERE school = old_name;
    UPDATE locations           SET home_team = new_name     WHERE home_team = old_name;

    -- Its games (user_attended_games follows), and every other school's games against it.
    UPDATE games SET school = new_name   WHERE school = old_name;
    UPDATE games SET opponent = new_name WHERE opponent = old_name;

    -- Standings, without adding archive rows; then the archive itself.
    ALTER TABLE region_standings DISABLE TRIGGER region_standings_archive_write;
    UPDATE region_standings SET school = new_name WHERE school = old_name;
    ALTER TABLE region_standings ENABLE TRIGGER region_standings_archive_write;
    ALTER TABLE region_standings_archive DISABLE TRIGGER region_standings_archive_guard;
    UPDATE region_standings_archive SET
        school   = CASE WHEN school = old_name THEN new_name ELSE school END,
        snapshot = replace(snapshot::text, old_name, new_name)::jsonb
    WHERE school = old_name OR snapshot::text LIKE '%' || old_name || '%';
    ALTER TABLE region_standings_archive ENABLE TRIGGER region_standings_archive_guard;

    -- The name inside stored scenarios, insights, seed pairs and submissions. Neither
    -- old name is part of another school's name.
    UPDATE region_scenarios SET
        remaining_games    = replace(remaining_games::text,    old_name, new_name)::jsonb,
        scenario_atoms     = replace(scenario_atoms::text,     old_name, new_name)::jsonb,
        complete_scenarios = replace(complete_scenarios::text, old_name, new_name)::jsonb,
        key_insights       = replace(key_insights::text,       old_name, new_name)::jsonb
    WHERE remaining_games::text LIKE '%' || old_name || '%' OR scenario_atoms::text LIKE '%' || old_name || '%'
       OR complete_scenarios::text LIKE '%' || old_name || '%' OR key_insights::text LIKE '%' || old_name || '%';
    UPDATE region_seed_pairs SET
        pairs          = replace(pairs::text,          old_name, new_name)::jsonb,
        pairs_weighted = replace(pairs_weighted::text, old_name, new_name)::jsonb
    WHERE pairs::text LIKE '%' || old_name || '%' OR pairs_weighted::text LIKE '%' || old_name || '%';
    UPDATE submissions SET payload = replace(payload::text, old_name, new_name)::jsonb
    WHERE payload::text LIKE '%' || old_name || '%';

    -- Nothing refers to the old name now.
    DELETE FROM school_seasons WHERE school = old_name;
    DELETE FROM schools WHERE school = old_name;
    RAISE NOTICE 'Renamed % to %', old_name, new_name;
  END LOOP;
END $$;

-- What still holds a curly name (image paths and free text, left on purpose), for the record.
DO $$
DECLARE
  col RECORD;
  n   BIGINT;
BEGIN
  FOR col IN
    SELECT c.table_name, c.column_name
    FROM information_schema.columns c
    JOIN information_schema.tables t USING (table_schema, table_name)
    WHERE c.table_schema = 'public' AND t.table_type = 'BASE TABLE' AND c.data_type IN ('text', 'jsonb')
  LOOP
    EXECUTE format('SELECT count(*) FROM %I WHERE %I::text LIKE $1 OR %I::text LIKE $2',
                   col.table_name, col.column_name, col.column_name)
      INTO n USING '%Andrew' || chr(8217) || 's%', '%O' || chr(8217) || 'Bannon%';
    IF n > 0 THEN
      RAISE NOTICE '%.% still has % row(s) with a curly St. Andrew’s or O’Bannon', col.table_name, col.column_name, n;
    END IF;
  END LOOP;
END $$;

COMMIT;
