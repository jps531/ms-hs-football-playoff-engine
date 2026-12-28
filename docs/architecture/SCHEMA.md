# Schema

What each table holds, then the entity-relationship diagram. Column-level detail is in `sql/init.sql`, whose `COMMENT ON` statements describe the tables and columns.

## Tables

| Table | Description |
|-------|-------------|
| `schools` | Static school identity: location (city, zip, lat/lon), mascot, colors, and logo image paths (`logo_primary`, `logo_secondary`, `logo_tertiary`, cached from `team_logos`). Never duplicated across seasons. |
| `school_looks` | How a school looked before its present mascot and colors: one row per span of seasons (`first_season` empty: as far back as known; `last_season` empty: still), with its mascot, colors and their hex values. Loaded from `backend/data/school_looks.csv`; `source` says whether a row came from the file or a moderator, and `overrides` win over the file (`school_looks_effective`). |
| `helmet_designs` | Per-school helmet design history. One row per distinct design; `year_first_worn`/`year_last_worn` span multiple seasons, and `years_worn` lists its spans when it was worn in more than one (2009–2013, 2022–). `primary_years` lists the seasons it's the school's default, in the same form (a secondary in its other seasons); at most one design is the default in each of a school's seasons. Stores the image path of a real-life photo; its drawings are per shell, in `helmet_design_shells`. |
| `helmet_shells` | Helmet shells (models), oldest first: `leather`, `plastic`, `double_bar`, `classic`, `speed`, `speedflex`, the uniform archive's keys. |
| `helmet_shell_rules` | Which shell a season shows, per level. For `high_school`: Classic through 2008, Speed 2009–2018, Speedflex from 2019. `helmet_shell_for_season()` applies it: a design without a drawing in that shell shows the nearest shell it has, the earlier one on a tie. The uniform archive uses the same rule. |
| `helmet_design_shells` | A design's drawings on one shell, facing left and right (image paths). One row per design and shell. A design from the uniform archive (`helmet_designs.archive_key`) keeps the archive's drawings beside them (`archive_left`, `archive_right`, kept current by `archive-sync`); a drawing that differs from the archive's was uploaded here, and the sync leaves it alone. |
| `school_seasons` | Per-season class and region assignments (can change on MHSAA's two-year cycle). FK anchor for all season-scoped data. |
| `locations` | Physical venues. Referenced by `games` for geocoding and home-field logic. One the uniform archive also lists has its `archive_key`, and `archive_values`, what the daily sync last took from it: a column that differs was changed here and is left alone. |
| `location_names` | The names a stadium had before its name now, each with its first and last day, from the uniform archive. `location_name_on(id, date)` gives the name on a day. |
| `games` | School-perspective game rows — two rows per contest, so scores and results are always relative to the `school` column. Covers regular season and playoffs. |
| `region_standings` | Dated snapshots of seeding odds (1st–4th, raw and strength-weighted), playoff odds, playoff bracket advancement odds (2nd round through champion, raw and Elo-weighted), and [home-game odds per round](PLAYOFF_HOME_RULES.md) (raw and Elo-weighted). One snapshot per school per date: a rerun on the same day replaces that day's rows, and `region_standings_archive` keeps every version written. |
| `team_ratings` | Dated Elo and RPI snapshots. One row per school per season per `as_of_date`. |
| `region_scenarios` | Serialized tiebreaker scenario trees (complete outcomes + minimized per-team conditions) plus pre-computed key insights (simple, unconditionally-true conditional statements like "Taylorsville clinches 1st seed: Taylorsville beats Stringer"). Computed once per pipeline run, read at request time. |
| `region_computation_state` | Per region and snapshot date: how many region games remained, whether every winning margin was worked through (5 or fewer left), and when it was computed. |
| `region_seed_pairs` | Per region and snapshot date: the chance that two teams land on two given seeds together, which the bracket matchups need. |
| `region_standings_archive` | Append-only copy of every write to `region_standings`, for measuring published odds against results (see [docs/architecture/CALIBRATION_DATA.md](CALIBRATION_DATA.md)). |
| `team_logos` | Per-school logo asset history (primary, secondary, tertiary lines), mirroring `helmet_designs`. Each logo has a `program` (`athletics`, the school-wide mark, or one program: `football`, `baseball`, `softball`, `mens_basketball`, `womens_basketball`, `soccer`, `volleyball`) and a `treatment` (`standard`, for light backgrounds, or `inverse`, for dark ones), the uniform archive's lists as lowercase codes. The site and the `schools.logo_*` cache use athletics/standard logos only, and one logo per (school, program, treatment, type) can be marked primary. A logo from the uniform archive has its `archive_key` and the archive's image (`archive_image`). |
| `playoff_formats` | Bracket template per class/season: size, number of regions, rounds. |
| `playoff_format_slots` | First-round matchup slots. Adjacent pairs implicitly define the bracket tree for round-2 and beyond. |
| `championship_venues` | One row per season/class recording which location hosts (or hosted) that class's championship game, and when it starts (`kickoff`, when known). Independent of `games` — can be set before that season's Championship Game rows exist; an explicit `games.location_id` wins over this table when both are present. |
| `recompute_requests` | One row per season with approved score or date corrections not yet worked into the snapshots: the earliest date they change (`from_date`) and when the last one was approved (`requested_at`). Written on approval, read and cleared by the `recompute-after-corrections` flow. |
| `submissions` | User-submitted corrections and new assets (logos, helmet designs, colors, GPS coordinates, scores, feedback). Rows enter the queue with `status='pending'` and are approved or rejected by a moderator via the moderation API. Approved submissions are auto-applied to the live tables (except helmet submissions, which require manual mockup creation). The uniform archive's designs wait here too, with no user: `archive_helmet_new` (added when approved with its details) and `archive_helmet_gone` (kept with our own copy, or removed). Has an optional `user_id` FK for linking submissions to registered users. |
| `users` | Registered user accounts with role (`user`/`moderator`/`owner`), profile fields (display name, phone, hometown), and a favorite team FK. Identity is managed by Auth0; `auth0_id` stores the Auth0 `sub` claim. Rows are lazy-provisioned on first authenticated request. |
| `feature_flags` | Each feature flag's state (`off`/`owner`/`on`), set by the owner on `/moderate`, with when and by whom (`updated_by`). Only flags declared in `backend/helpers/feature_flags.py` count: a declared flag with no row is off, and a row for a flag no longer declared is ignored. |
| `user_followed_teams` | Many-to-many join between users and the schools they follow. |
| `user_attended_games` | Many-to-many join between users and games they marked as attended. References the composite PK `(school, date)` on `games`, and follows a game the schedule pipeline moves to a new date (`ON UPDATE CASCADE`). |

**Image paths** (helmet drawings and photos, logos, submissions' images): an R2 key prefix ending in `/` — `engine/…` for the engine's uploads, `archive/…` for the uniform archive's — under which `original.png` and WebP copies (96–512px) are stored, or a full R2 key for a submission's image. `image_helpers.logo_url` makes any of them a URL.

`schools`, `games`, and `locations` each have an `overrides` JSONB column and a matching
`*_effective` view (`schools_effective`, `games_effective`, `locations_effective`) that merges
the override over the raw column. All reads (API and pipeline) go through the `*_effective`
views; all writes go to the base tables, and `overrides` is never written by the pipeline —
only via the admin override endpoints. See [API_REFERENCE.md](../reference/API_REFERENCE.md#admin--admin).

`games` has a row per school per game, and both schools' rows of one game share a `game_id`. Two
rows are one game when each is the other's nearest match: the opponent's row against this school,
same season, within 3 days (rows further apart are different games, like a playoff rematch). The
schedule pipeline keeps the ids in line on every run (`backend/helpers/game_ids.py`). A game keeps
its `game_id` when its date changes, so score and helmet submissions record it, and approving one
finds the game by it. An approved date report moves both rows of the game to the reported date and records
the date AHSFHS had in `overrides.ahsfhs_date`; the schedule pipeline keeps the game on the corrected date.

`games_effective` also has `game_date`, the game's own date, the same in both schools' rows. The
source sometimes dates a game's two rows a day apart; `game_date` is the later of the two. Everything
that asks which games had been played by a date (`get_standings_for_region`'s cutoff, the past-week
snapshots, Elo and RPI, the playoff results as of a date) goes by `game_date`; a school's schedule
still shows its own row's `date`.

A game has one score in both schools' rows of `games_effective`. The two schools' AHSFHS pages don't
always update together, so when one row is final and the other isn't yet, the other row reads the
final one's score, mirrored (`score_from_opponent`). When both rows are final but their scores
disagree, neither is trusted: both read as not final, with no score (`scores_disagree`), until the
pages match or a correction is approved, and the daily update's email lists the game with both scores.
A correction (an override of `final`, `result` or the points) wins: on the row itself, and failing that
on the other school's row. A canceled game (`game_status` `canceled`, from AHSFHS or an override) is
never final and has no score.

`schema_migrations` records which `sql/migrations` files have been applied (`scripts/migrate.py`): its
`baseline` rows are the migrations applied by hand before it existed, recorded without being run.

A row whose opponent was corrected (`set_game_opponent`, `sql/override_helpers.sql`) has the corrected
opponent in `opponent` and the one AHSFHS listed in `overrides.ahsfhs_opponent`; the schedule pipeline
keeps the corrected opponent.

## Diagram

**Keep it current:** a change to the schema changes this diagram in the same PR. `schema_diagram_test.py`
compares it with `sql/init.sql` (every table, column, type, primary key and foreign key) and fails until
they match. The words on the lines are written by hand. The `*_effective` views aren't drawn.

```mermaid
erDiagram
    schools {
        text school PK
        text city
        text zip
        real latitude
        real longitude
        text mascot
        text primary_color
        text secondary_color
        text primary_color_hex
        text secondary_color_hex
        text logo_primary
        text logo_secondary
        text logo_tertiary
        jsonb overrides
        jsonb color_variants
    }
    school_looks {
        int id PK
        text school FK
        int first_season
        int last_season
        text mascot
        text primary_color
        text secondary_color
        text primary_color_hex
        text secondary_color_hex
        jsonb color_variants
        boolean approximate
        text note
        jsonb overrides
        text source
    }
    team_logos {
        int id PK
        text school FK
        text logo_type
        text program
        text treatment
        text image_url
        int year_start
        int year_end
        boolean is_primary
        boolean has_keyline
        text notes
        int source_submission_id FK
        timestamptz created_at
        timestamptz updated_at
        text archive_key
        text archive_image
    }
    helmet_designs {
        int id PK
        text school FK
        int year_first_worn
        int year_last_worn
        jsonb years_worn
        text photo
        text color
        text finish
        text facemask_color
        text logo
        text stripe
        text tags
        text notes
        timestamptz created_at
        jsonb primary_years
        text archive_key
    }
    helmet_shells {
        text shell PK
        text name
        int sort_order
    }
    helmet_shell_rules {
        text level PK
        text shell PK, FK
        int first_season
        int last_season
    }
    helmet_design_shells {
        int design_id PK, FK
        text shell PK, FK
        text image_left
        text image_right
        timestamptz created_at
        text archive_left
        text archive_right
    }
    school_seasons {
        text school PK,FK
        int season PK
        int class
        int region
        boolean is_active
    }
    locations {
        int id PK
        text name
        text city
        text home_team
        real latitude
        real longitude
        jsonb overrides
        text archive_key
        jsonb archive_values
    }
    location_names {
        int location_id PK,FK
        text name
        date first_date
        date last_date PK
    }
    games {
        text school PK,FK
        date date PK
        text location
        int location_id FK
        text opponent
        int points_for
        int points_against
        text result
        boolean final
        text game_status
        int game_quarter
        text game_clock
        text source
        boolean region_game
        int season FK
        text round
        timestamptz kickoff_time
        int overtime
        real pregame_prob
        timestamptz pregame_prob_computed_at
        int ot_period_start_score_for
        int ot_period_start_score_against
        text ot_next_possession
        jsonb overrides
        int helmet_design_id FK
        bigint game_id
    }
    region_standings {
        text school FK
        int season FK
        date as_of_date
        int class
        int region
        int wins
        int losses
        int ties
        int region_wins
        int region_losses
        int region_ties
        double odds_1st
        double odds_2nd
        double odds_3rd
        double odds_4th
        double odds_1st_weighted
        double odds_2nd_weighted
        double odds_3rd_weighted
        double odds_4th_weighted
        double odds_playoffs
        boolean clinched
        boolean eliminated
        boolean coin_flip_needed
        double odds_second_round "advancement odds; second_round unweighted/weighted pair repeats for quarterfinals, semifinals, finals, champion"
        double odds_quarterfinals
        double odds_semifinals
        double odds_finals
        double odds_champion
        double odds_playoffs_weighted
        double odds_second_round_weighted
        double odds_quarterfinals_weighted
        double odds_semifinals_weighted
        double odds_finals_weighted
        double odds_champion_weighted
        double odds_first_round_home "P(hosts round | reaches round); unweighted/weighted pair repeats for second_round, quarterfinals, semifinals"
        double odds_second_round_home
        double odds_quarterfinals_home
        double odds_semifinals_home
        double odds_first_round_home_weighted
        double odds_second_round_home_weighted
        double odds_quarterfinals_home_weighted
        double odds_semifinals_home_weighted
        timestamptz computed_at
        text model_version
    }
    region_standings_archive {
        bigint id PK
        text school
        int season
        date as_of_date
        int class
        int region
        timestamptz computed_at
        text model_version
        timestamptz archived_at
        jsonb snapshot "the whole region_standings row as written"
    }
    team_ratings {
        text school PK,FK
        int season PK
        date as_of_date PK
        real elo
        real rpi
        int games_played
        timestamptz computed_at
    }
    region_scenarios {
        int season PK
        varchar class PK
        int region PK
        date as_of_date PK
        timestamptz computed_at
        jsonb remaining_games
        jsonb scenario_atoms
        jsonb complete_scenarios
        jsonb key_insights
    }
    region_computation_state {
        int season PK
        int class PK
        int region PK
        date as_of_date PK
        int r_remaining
        boolean margin_sensitive
        text margin_compute_status
        timestamptz computed_at
        timestamptz margin_computed_at
    }
    region_seed_pairs {
        int season PK
        int class PK
        int region PK
        date as_of_date PK
        jsonb pairs
        jsonb pairs_weighted
        timestamptz computed_at
    }
    playoff_formats {
        int id PK
        int season
        int class
        int num_regions
        int seeds_per_region
        int num_rounds
        text notes
    }
    playoff_format_slots {
        int format_id PK,FK
        int slot PK
        int home_region
        int home_seed
        int away_region
        int away_seed
        text north_south
    }
    championship_venues {
        int season PK
        int class PK
        int location_id FK
        timestamptz kickoff
    }
    recompute_requests {
        int season PK
        date from_date
        timestamptz requested_at
    }
    schema_migrations {
        text name PK
        timestamptz applied_at
        boolean baseline
    }
    submissions {
        int id PK
        text type
        text status
        text school FK
        int user_id FK
        jsonb payload
        text moderator_notes
        timestamptz reviewed_at
        timestamptz submitted_at
        timestamptz updated_at
        int helmet_design_id FK
    }
    users {
        int id PK
        text auth0_id
        text email
        text display_name
        text phone
        text hometown
        text role
        text favorite_team FK
        bool is_active
        timestamptz created_at
        timestamptz updated_at
    }
    feature_flags {
        text name PK
        text state
        timestamptz updated_at
        int updated_by FK
    }
    user_followed_teams {
        int user_id PK,FK
        text school PK,FK
        timestamptz followed_at
    }
    user_attended_games {
        int user_id PK,FK
        text school PK,FK
        date date PK,FK
        timestamptz attended_at
    }

    schools ||--o{ school_seasons : "plays in"
    schools ||--o{ school_looks : "looked like"
    schools ||--o{ helmet_designs : "wears"
    schools ||--o{ team_logos : "uses"
    submissions ||--o{ team_logos : "cut from"
    region_standings ||--o{ region_standings_archive : "every write copied to"
    schools ||--o{ team_ratings : "rated in"
    schools ||--o{ submissions : "submitted for"
    schools |o--o{ users : "favorite of"
    schools ||--o{ user_followed_teams : "followed by"
    users ||--o{ submissions : "submitted by"
    users ||--o{ user_followed_teams : "follows"
    users ||--o{ user_attended_games : "attended"
    users ||--o{ feature_flags : "last set"
    games ||--o{ user_attended_games : "attended by"
    school_seasons ||--o{ games : "plays"
    school_seasons ||--o{ region_standings : "has odds in"
    locations ||--o{ games : "hosted at"
    locations ||--o{ location_names : "was named"
    helmet_designs ||--o{ games : "worn in"
    helmet_designs ||--o{ helmet_design_shells : "drawn on"
    helmet_shells ||--o{ helmet_design_shells : "shell of"
    helmet_shells ||--o{ helmet_shell_rules : "shown by"
    helmet_designs ||--o{ submissions : "linked from"
    playoff_formats ||--o{ playoff_format_slots : "has slots"
    locations ||--o{ championship_venues : "hosts"
```
