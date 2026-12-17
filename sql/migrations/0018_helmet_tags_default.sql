-- Apply to an existing database (init.sql only runs when the database is first
-- created). Safe to run more than once. scripts/migrate.py applies it on deploy.
--
-- ---------------------------------------------------------------------------
-- A helmet design's tags default to none, not NULL
-- ---------------------------------------------------------------------------
-- The uniform archive's sync (1.61.0) added its designs without tags, so they
-- were NULL, and the API's helmet records (GET /helmets, /teams/{team}/helmets,
-- /moderate's helmet list) failed on them: they expect a list. Every design
-- without tags gets an empty list, and new ones get one by default.

UPDATE helmet_designs SET tags = '{}' WHERE tags IS NULL;
ALTER TABLE helmet_designs ALTER COLUMN tags SET DEFAULT '{}';
