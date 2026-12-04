-- Apply to an existing database (init.sql only runs when the database is first
-- created). Safe to run more than once. scripts/migrate.py applies it on deploy.
--
-- ---------------------------------------------------------------------------
-- A helmet design is primary for the seasons it covers, not for the school
-- ---------------------------------------------------------------------------
-- A school wore different designs over the years, and each era has its own
-- default: its 1995 design is the one to show for 1995, its 2022 design for
-- 2022. The unique index allowed one primary design per school, so marking
-- one cleared every other. A school may now have a primary design per season:
-- the admin API (POST/PATCH /admin/helmets) clears is_primary only on the
-- school's other designs that cover one of the same seasons
-- (helmet_covers_season), so no season has two.

DROP INDEX IF EXISTS idx_helmet_designs_primary_per_school;
