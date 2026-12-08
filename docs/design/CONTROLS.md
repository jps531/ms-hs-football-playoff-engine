# Controls: search boxes, dropdowns and the class picker

> **Status (December 2026):** decided on 8 December 2026. The rules below are how these controls work
> from now on; [Not yet following these](#not-yet-following-these) lists what still has to change.
> This adds to §5 of [2026_INTERIM_UI_BRIEF.md](2026_INTERIM_UI_BRIEF.md), including what's been added
> to §5.6's class picker since.

Use these controls as they are, rather than making new ones. A change that adds a search box, a
dropdown or a class picker follows the rule for it here; one that can't says so in its PR.

## Search boxes

There's one search box: the field and list in `nginx/html/static/js/combobox.js` (`combobox`,
`comboboxForm`). Its words say what picking a result does:

- **"Find … on the map"** (or **"on the maps"**) when picking keeps you on the page and marks what you
  picked.
- **"Go to …"** when picking opens another page.
- **"Find a team"**, the header's box, is the one exception: picking opens the team's region page.
  It's the site's main search, so it keeps the words people expect.

| Where | Words | What picking does |
|---|---|---|
| Header, every page | Find a team | Opens the team's region standings, with the team opened |
| Header, while a region map is full screen | Find a team on the map | Marks the team on that map |
| Header, while a county map is full screen | Go to a county | Opens that county's page |
| Maps → a class → Season | Find a team on the map | Marks the team and its region on the map |
| Maps → a class → Compare | Find a team on the maps | Marks the team on both maps |
| Maps → a class → Timeline | Find a team on the maps | Marks the team in every season's map |
| Maps → Counties (statewide) | Go to a county | Opens that county's page |
| Maps → one county | Go to a county | Opens that county's page |

The line under a map's box says the same in full ("Pick a team on the map or in the lists to see
where it is and highlight its region.").

## Dropdowns

There are two, and which one to use depends on where the choice sits:

- **In a sentence: words** (`.inline-select`). Bold words with a dotted underline and a small caret, no
  box: the provenance line under a page's title ("2026 season ▾ · Through Championship Game ▾ ·
  Projected odds ▾"). `select()` in `app.js` draws it.
- **On its own: a box** (`.select-box`, and the share sheet's and forms' selects, styled together in
  `app.css`). A bordered box, 44 px tall, with its caret at the right: Maps → Compare's season and class
  for each map, the Season and county maps' season, the share sheet, the feedback form and
  `/moderate`'s forms. On a phone, a box that doesn't fit beside the field next to it takes a line of its own.

Both are the browser's own `<select>`, so a phone shows its own picker and the keys work.

## The class picker

Choosing the class a page shows:

| Where | Form |
|---|---|
| Standings, Brackets and Maps, top of the page | The tab row, 1A–7A: a segmented control, not a dropdown, because the classes are an ordered scale |
| Maps, computer | The tab row, a divider, then Counties |
| Maps, phone | A Regions \| Counties switch above the tab row (the seven classes fill the bar, so Counties gets its own row); on a Counties page, only the switch |
| Phone, after scrolling | The tab row folds into a "3A ▾" button in the sticky bar; it opens the same row |

Two other things choose a class without being the class picker:

- **Maps → Compare**, each map's class: a box (see [Dropdowns](#dropdowns)), because it's one map's
  setting, not the page's.
- **The front page and the 404 page**: rows of 1A–7A links, a list of places to go.

## Not yet following these

- Maps → a class → Timeline's box says "Follow a team"; it should say "Find a team on the maps".
- Maps → Counties (statewide) box says "Find a county on the map"; it should say "Go to a county".
- The Season and county maps' season is in words (`.inline-select`) beside the search box; it should be
  a box (`.select-box`).

Take each line out in the PR that fixes it.
