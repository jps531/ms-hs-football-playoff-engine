"""The season the site treats as current: the one its pages open on.

Standings, Brackets, the front page and the header search open on it, and Maps on the regions that
cover it; a later season stays out of ``/seasons`` (and so off readers' pages) even once its schedule or
regions are loaded, until this changes. ``/moderate`` still sees every season. New logos are filed under it.
The pipelines work on it unless given another season, past New Year too (the calendar year isn't the season).
Change it at the switch-over to a new season, once its regions and playoff format are loaded, then run the ``share-assets`` pipeline
(docs/operations/SEASON_SETUP.md).
"""

CURRENT_SEASON = 2026
