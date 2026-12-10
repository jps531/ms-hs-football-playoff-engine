# Notes for Claude

The rules for working here are in [CONTRIBUTING.md](CONTRIBUTING.md): read it first. Everything in it
applies; this file adds what it doesn't say. Every doc is listed in [docs/README.md](docs/README.md).

## Priorities

1. **No lies.** Everything anyone reads must be true: the site, the share cards, docs, PR descriptions,
   and what you say in chat. Don't state what you haven't checked; check a figure before quoting it,
   and say so when something is an inference rather than a fact.
2. **Intuitive.** Plain words a reader understands at a glance.

## The site

- mshsfootball.com is in production: what merges to `main` deploys to readers.
- **Show a mockup in chat before changing anything readers see**, and wait for a yes. Show it at
  phone and desktop sizes, in light and dark.
- Reuse the site's components (buttons, dropdowns, segmented controls, the search box in
  `nginx/html/static/js/combobox.js`) rather than making new ones, and check the headings and
  subheadings around a change for anything that now reads oddly. Search boxes, dropdowns and the
  class picker follow [docs/design/CONTROLS.md](docs/design/CONTROLS.md), words included.
- Don't offer an option that can't apply: leave it out rather than greying it out. In the same way,
  don't show a number that can no longer change (odds once a seed is settled, a scenario with one
  outcome): say what happened instead.
- A new kind of page gets its own title and description, and joins the browser checks once it's
  live ([CONTRIBUTING.md](CONTRIBUTING.md#tools), "Adding to the browser checks").
- A control's accessible name starts with the words it shows. Anything decorative is `aria-hidden`
  and can't be reached with Tab.
- Every tap target is at least 24px each way, apart from links inside a sentence
  ([brief §7](docs/design/2026_INTERIM_UI_BRIEF.md#7-accessibility-floor)).
- The site says **"Regions"** for every season, including the mid-1980s ones that newspapers and AHSFHS
  call districts.

## Pull requests

- One topic per PR, on a fresh branch from `origin/main`, targeting `main`. Squash merges. Never
  force-push.
- In the description, flag the wording to check, and state nothing you haven't verified.
- Version bumps (see [Releases](CONTRIBUTING.md#releases)), beyond what CONTRIBUTING.md lists: after
  `uv lock`, keep line 2 of `uv.lock` at `revision = 5`, and the footers to change read
  `Version X.Y.Z<` in `nginx/html/{404,about,index,moderate}.html`.
- Run `ruff format` on the lines you add or change, not on whole files.
- After a merge: check that the footer on https://mshsfootball.com/about shows the new version, and
  say what the change still needs on the server (a `share-assets` run, a migration with
  `scripts/migrate.py`, a pipeline run).

## Secrets

On top of CONTRIBUTING.md's [Don't](CONTRIBUTING.md#dont):

- The PostHog project key lives only in the server's `.env.local`. A personal PostHog key (`phx_…`)
  never appears in the repository or in chat.
- The deploy SSH key lives only in GitHub's secrets.
- The Nippo font (`backend/assets/fonts/`) is never committed.

## Other sites

- **The live site:** GET requests only, with PostHog's requests blocked, so testing doesn't count as
  visits.
- **AHSFHS (ahsfhs.org):** at least 10 seconds between requests, and save every page you fetch so it's
  never fetched twice.
- Never use another site's private API or back end.

## AHSFHS's data

- On AHSFHS's region pages, a school's link (`gamesbyyear.asp?Team=…`) carries AHSFHS's fixed name for
  it, its later name, while the text shows the name it had that season (`Team=Brooks` reads "Nugent
  Center" in 1984–1985). Match on both.
- Its playoff pages use either name.
- Its region records and its playoff pages sometimes disagree; say which one a figure comes from.
