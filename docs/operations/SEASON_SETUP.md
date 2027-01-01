# New Season Setup

## Playoff bracket format

When MHSAA reclassifies schools (every two years) or the bracket structure changes, add the new season's playoff format:

1. Copy `sql/seeds/playoff_format_template.yaml` to `sql/seeds/playoff_formats_YYYY.yaml` and fill in `season`, `classes`, and `slots` to match the MHSAA bracket.
2. Generate the matching SQL seed file by hand (follow the pattern in `sql/seeds/playoff_formats_2026.sql`) and save it as `sql/seeds/playoff_formats_YYYY.sql`.
3. Mount the SQL file in `docker-compose.yml` under the `db` service volumes so fresh deployments seed it automatically:
   ```yaml
   - ./sql/seeds/playoff_formats_YYYY.sql:/docker-entrypoint-initdb.d/NN_playoff_formats_YYYY.sql:ro
   ```
4. To seed an **already-running** database, run the script in the worker container, which has the code, `sql/seeds/` and the database settings. Pull and rebuild the worker first (`docker compose … up --build -d prefect-worker`) so the image has the new YAML, then check it with `--dry-run` and run it for real:
   ```
   docker compose --env-file .env.local --profile local-db exec prefect-worker \
     python backend/scripts/add_playoff_season.py --config sql/seeds/playoff_formats_YYYY.yaml --dry-run
   docker compose --env-file .env.local --profile local-db exec prefect-worker \
     python backend/scripts/add_playoff_season.py --config sql/seeds/playoff_formats_YYYY.yaml
   ```
   It checks the config first (classes 1–7, every slot complete, `north_south` of `N` or `S`), skips rows already there, and prints how many it added. Locally, add `-f docker-compose.yml -f docker-compose.local.yml` to the commands.

After the championship games are ingested by the AHSFHS pipeline, assign the venue:

1. `GET /api/v1/admin/locations` if you need to double-check the venue's name/`home_team` as it's stored.
2. `POST /api/v1/admin/championship-venue` with `{ "season": YYYY, "location": "Venue Name or School Name" }` — `location` is matched case-insensitively against `locations.name` or `locations.home_team` and must resolve to exactly one venue (404 if it matches none, 409 if it matches more than one). Add `"class": N` to target a single class; omit it to assign the venue to every class in the season.
3. Use `?dry_run=true` first to confirm which game rows will be updated.

This upserts `championship_venues` (the source of truth, usable even before that season's Championship Game rows exist) and mirrors the venue onto any existing Championship Game rows in `games`. Use `GET /api/v1/admin/championship-venue?season=YYYY` to review current assignments.

Once MHSAA posts the championship schedule, set each class's kickoff on /moderate (Venues: Change on the class) or with `PUT /api/v1/admin/championship-venue/{season}/{class}/kickoff` and `{ "kickoff": "YYYY-MM-DDTHH:MM" }` in Central time. The bracket shows it under the venue, and a score report for the game starts on its day.

## Regions (every two years)

MHSAA assigns classes and regions on a two-year cycle and publishes the next cycle's regions in the
fall, about a year ahead. The site's regions come from one checked-in file per cycle,
`backend/data/regions/{first}-{last}.csv` (`2027-29.csv` for 2027 and 2028), one school a line:

```
school,class,region,seasons
North Tippah,3,2,
Leake Central,4,5,2025
```

`school` is the site's name for the school, with a straight apostrophe (`St. Andrew's`, `O'Bannon`,
`D'Iberville`), never a curly one: the names are keys shared with the uniform archive
(jps531/uniform-database). `seasons` is blank for both seasons of the cycle, or
names the one season a line holds for (a mid-cycle move, a season without a team, or a rename).

A school that played without a region (an independent) has a blank `region`, and a blank `class` too
when it had none that season: `Hickory Flat,1,,2017`. It's stored for the season (its games and
ratings count) but stays off region standings, brackets and, for now, the region maps.

A season's classes are its own: 1A-6A through 2022, 1A-7A from 2023 (`classes_for_season` in
`backend/helpers/engine_settings.py`).

**For a new cycle:**

1. Draft the file from MHSAA's article, in the worker container (it has the browser):
   ```
   docker compose --env-file .env.local --profile local-db exec prefect-worker \
     python -m backend.tools.draft_regions --season 2029 --url https://www.misshsaa.com/… > 2029-31.csv
   ```
   (Locally: `uv run python -m backend.tools.draft_regions --season 2029 --url … > backend/data/regions/2029-31.csv`.)
   It reads the article's tables, and those of a page embedded in it, in either layout MHSAA has
   used. Add the article to `ARTICLES` in `backend/tools/draft_regions.py` to skip `--url`. What it
   can't place it prints as `CHECK:` lines: a name the site doesn't know (fix the spelling to the
   site's name, or add MHSAA's spelling to `MHSAA_NAMES`), or a school from last season that isn't
   there (it stopped playing, was renamed or consolidated; see below).
2. Check the file, commit it, deploy.
3. Run `regions-data-pipeline` (Custom Run) for each season of the cycle. It checks the season
   against the database before writing anything and stops, listing every problem, if a name isn't a
   school the site knows, a class of the season has no regions (or a school has a class the season
   didn't have), a region has fewer than three schools, a class's regions aren't numbered from 1, or a
   school from the season before has no place.
4. Run `share-assets` (or wait for the next daily update). The new cycle joins the Regions page's
   (`/maps/regions/{class}a`) season picker, with its maps and images to share; the page opens on it
   once the site's current season (below) is one of its seasons. A school with no coordinates, or coordinates outside Mississippi, is listed but
   gets no dot (the run's log names it); fix its location with the admin overrides.

Loading a cycle early is safe: it shows only in the Regions page's season picker until the site's current
season reaches it.

## The site's current season (the switch-over)

`CURRENT_SEASON` in `backend/season.py` is the season the site treats as current. Standings, Brackets,
the front page and the header search open on it; the Maps and Counties pages open on the regions that
cover it; new logos are filed under it; and the daily update and the other pipelines work on it unless
given another season. `/seasons` lists no later season, so loading a new season's
regions or schedule early changes nothing readers see; `/seasons?all=true` (the moderation page) lists
them all. Until the new season has a game, the site keeps showing the season before.

Before switching over, load the new season's regions and playoff format (above): without the format the daily
update fails ("No playoff_formats entry") and keeps nothing.

To switch over: change the number, merge and deploy, then run `share-assets` so the Maps pages, their
link previews, the front page and the sitemap follow.

## A school's past looks

A school's look now (mascot, colors, logos) is in `schools`. A look it had before (Shaw was the Hawks,
green and gold, through 2019) goes in `backend/data/school_looks.csv`, one line per look:

```
school,first_season,last_season,mascot,primary_color,secondary_color,primary_color_hex,secondary_color_hex,approximate,note
Shaw,,2019,Hawks,Green,Gold,#00843D,#FFC72C,yes,The Shaw Hawks through 2019; ...
```

`school` is the school's name now. `first_season` blank is as far back as known, `last_season` blank
still in use. `approximate` is `yes` when the hex colors are standard shades for the named colors
rather than the school's own. Commit the file, deploy, and run `school-looks-pipeline`, then
`share-assets`.

To correct a look without a PR, or add one, use **/moderate › Schools**: find the school, then edit
its look now (overrides), its past looks (overrides of the file's values, or looks added there, which
the pipeline leaves alone), its logos and its helmets (seasons, images). Its last section shows how
the site draws the school each season. Run `share-assets` afterwards to redraw the images.

`/teams?season=` then gives each school its look that season, so every page and image of a past
season shows it. Logos follow `team_logos`' seasons (`year_start`, `year_end`, set on /moderate): a
season with a past look, or covered by none of the school's logos, has no logo, never one the school
didn't use then. Only the school-wide logos for light backgrounds (program Athletics, treatment
Standard) count here; a school's football or inverse logos never show on the site.

## Consolidations, schools that stop playing, and renames

Record these in `backend/helpers/data_helpers.py`, next to the region file:

- **A school stopped playing** (closed, or fielded no team): `SCHOOL_STOPPED_PLAYING`, with its last
  season played and why. A school that comes back just gets a line in its season's region file again.
- **A new school carries on an old one** (a consolidation on one school's campus): `SCHOOL_SUCCESSORS`,
  (old school, new school, first season). The new school starts from the old one's Elo rating, and
  the regions load gives it the old school's campus (city, ZIP, coordinates) and home field when it
  has none of its own. Add the old team link to `FORMER_SLUGS` in `nginx/html/static/js/routes.js`.
  The schedule sources are asked for the new name.
- **A school goes by a new name while the sources still use the old one**: `SCHOOL_RENAMES`. The
  pipelines file everything under the new name and still ask the sources for the old one; see
  Leake below. Add it to `FORMER_SLUGS` too.
- **A school went by a new name the sources use too** (a past rename): `SCHOOL_NAME_CHANGES`, (old
  name, new name, first season). Each name stays a school of its own, as the sources have it, and the
  Elo rating, team links and the Maps' Timeline carry across. A school can be renamed more than once
  (Shaw was McEvans for 2020-22). Add it to `FORMER_SLUGS` when the old name is no longer used.
- **Schools merged into one** (on top of the rename or successor above, and the others' lines in
  `SCHOOL_STOPPED_PLAYING`): `SCHOOL_CONSOLIDATIONS`, (new school, first season, [the schools merged,
  the one whose campus it carries first]), and the same line in `SCHOOL_CONSOLIDATIONS` in
  `nginx/html/static/js/regions.js`. The Maps' Timeline follows the new school back through them.
  `school_renames_test.py` checks the lists agree.

Then list the school under its new name in the region file. A school MHSAA moved mid-cycle gets a
line for each season (`seasons` 2025 on one, 2026 on the other).

**Identity data for a new school.** The MHSAA directory and NCES pipelines won't have a brand-new
school until those sources do. Set what's known with admin overrides (a successor already has its
old school's location):

```
PUT /api/v1/admin/schools/{school}/overrides   {"field": "mascot",           "value": "..."}
PUT /api/v1/admin/schools/{school}/overrides   {"field": "primary_color",    "value": "..."}
PUT /api/v1/admin/schools/{school}/overrides   {"field": "secondary_color",  "value": "..."}
```

Valid override fields: `display_name`, `mascot`, `primary_color`, `secondary_color`, `primary_color_hex`, `secondary_color_hex`, `latitude`, `longitude`. Overrides always win over pipeline values; clear one with `DELETE /api/v1/admin/schools/{school}/overrides/{field}`.

## 2015-2024: the earlier cycles

The region files go back to 2015 (`2015-17.csv` to `2023-25.csv`), from MHSAA's alignments, checked
season by season against the region games on AHSFHS. The schools of those seasons that the site
didn't have (closed, consolidated, or under a former name) come from migration
`0006_historical_schools.sql`, with the towns, campuses, mascots and colors the site owner gave; the
hex colors are standard shades of the named colors, not the schools' own. Their consolidations,
renames and last seasons are in `data_helpers.py` with the rest.

To load them, run `regions-data-pipeline` for each season from 2015 to 2024, in order (each season
checks the one before), then "Recompute all" colors on /moderate (Overrides) and `share-assets`.

## 2027: North Tippah (Region 2-3A)

Falkner (Region 2-1A) and Walnut (Region 1-2A) consolidate into North Tippah (Region 2-3A) for 2027,
on Walnut's campus. `SCHOOL_SUCCESSORS` has Walnut → North Tippah from 2027: North Tippah starts from
Walnut's final 2026 Elo rating and takes Walnut's location and home field when the 2027 regions load.
`SCHOOL_STOPPED_PLAYING` has Falkner's last season, 2026. Old `?team=walnut` links open North Tippah on
2027 pages. Its mascot and colors, the Titans in dark green, powder blue and navy blue, come from
migration `0009_north_tippah_identity.sql` and `seed_mhsaa_identity.sql`.

## Thrasher (suspended)

Thrasher (Region 1-1A in 2025) suspended its program indefinitely after 2025 for lack of players.
`2025-27.csv` lists it for 2025 only, `SCHOOL_STOPPED_PLAYING` has its last season as 2025, and
MHSAA's 2027-29 list doesn't include it. If it comes back, add its line to that cycle's region file
(with `seasons` set if it's only one season of the cycle) and load the season again.

---

## Known data corrections (`sql/corrections/`)

Some scraped game results require manual correction because MHSAA overruled an outcome
after the initial scrape. These corrections are stored as overrides (not direct `games`
table updates) so they survive pipeline re-runs and leave the original scraped data intact.

**Applying corrections after a fresh deployment:**
After the season's games are scraped, run any relevant correction scripts before triggering
the standings or playoff pipelines:
```
docker compose --env-file .env.local --profile local-db exec -T db \
  psql -U postgres -d mshsfootball < sql/corrections/<script>.sql
```

Scripts are idempotent — re-running a script after pipelines have already processed is safe
(overrides are already in place; just re-run the standings and playoff pipelines afterward).

To inspect all active overrides:
```sql
SELECT * FROM list_overrides();
```

### Salem 2025 (`sql/corrections/salem_forfeit_2025.sql`)

AHSFHS recorded 6 Salem regular-season games as `final_forfeit` (opponents W, Salem L).
MHSAA later overruled the forfeits; actual game scores stand (Salem wins each game).

Games affected: Salem vs McLaurin (8/29), Wilkinson County (9/5), Richton (9/12),
Discovery Christian (10/3), West Lincoln (10/10), Mount Olive (10/24).

After applying the correction, re-run both pipelines:
1. `region-scenarios-data-pipeline` (Custom Run, season 2025)
2. `playoff-bracket-update` (Custom Run, season 2025)

Or run `backfill-historical-snapshots` for 2025, which does both and also redoes the past weeks.

### Wrong opponents and canceled games

A school's AHSFHS page sometimes names the wrong opponent, or lists a game that wasn't played. The
daily update's email lists each past game only one school's page has ("Games only one school's AHSFHS
page lists"), with what the opponent's page has that week. To fix one, in a script under
`sql/corrections/`:

- **Wrong opponent:** `SELECT set_game_opponent('Amanda Elzy', '2026-08-28', 'Charleston');` The row gets
  the corrected opponent and joins the opponent's row of the game; `overrides.ahsfhs_opponent` keeps
  the one AHSFHS listed, and the schedule pipeline keeps the corrected opponent on every later pull.
  `clear_game_opponent(school, date)` undoes it.
- **Not played:** `SELECT set_game_override('West Tallahatchie', '2026-09-25', 'game_status', 'canceled');`
  A canceled game is never final and has no score.

Then queue a recompute of the season from the game's date (`recompute_requests`, as
`sql/corrections/schedule_conflicts_2026_11.sql` does), so the ratings and odds drop the game that
didn't happen.

### November 2026 (`sql/corrections/schedule_conflicts_2026_11.sql`)

Amanda Elzy's Aug 28, 2026 game was against Charleston (its page says Leflore County); Bay Springs'
Sep 12, 2025 game was against Forest Hill (its page says Jim Hill); West Tallahatchie vs Ashland on
Sep 25, 2026 wasn't played (marked canceled). Needs `sql/migrations/2026_11_opponent_corrections.sql`
first.

---

## 2026: Leake (Region 2-5A)

Leake County (Region 5-1A) and Leake Central (Region 5-4A) merged to form Leake (Region 2-5A),
on Leake Central's campus and under its identity. AHSFHS and the MHSAA 2025–27 region page still
call it "Leake Central", so the site records the new name itself:

- `SCHOOL_RENAMES` in `backend/helpers/data_helpers.py` says "Leake Central" is "Leake" from 2026
  on. The regions, schedule and score pipelines file everything from 2026 under "Leake" (its own
  games and every opponent's), and still fetch AHSFHS's "Leake Central" page for it. 2025 and
  earlier keep Leake Central and Leake County as they were.
- Leake's first season carries Leake Central's final 2025 Elo rating (`with_predecessor_ratings`),
  as any school's does from one season to the next.
- Old team links (`?team=leake-central`) still open Leake on 2026 pages (`FORMER_SLUGS` in
  `nginx/html/static/js/routes.js`).

To move 2026 data stored before the rename, run
`sql/migrations/2026_10_leake_central_to_leake.sql`, then the daily update (or
`region-scenarios-data-pipeline` then `share-assets`) for 2026 so today's numbers pick up the Elo
carryover. Earlier 2026 snapshots keep the Projected odds they were published with; run
`backfill-historical-snapshots` for 2026 if past weeks should use the carried-over rating too.

For a future rename, add a line to `SCHOOL_RENAMES` and `FORMER_SLUGS`, and adapt the migration.
