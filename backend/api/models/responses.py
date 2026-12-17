"""Pydantic response models for the playoff engine REST API."""

from datetime import date, datetime
from datetime import date as date_type
from typing import Any, Literal

from pydantic import BaseModel, field_validator, model_validator

from backend.helpers.certainty import settle_pair

# Alias used where a field is literally named `date` and also needs a default
# value (e.g. `date: date | None = None`): in a class body, an annotated
# assignment binds the value to the target name *before* evaluating the
# annotation, so a same-named bare `date` annotation resolves to the
# just-assigned `None` instead of the `datetime.date` class. Fields that omit
# the default (`date: date | None`, no `= None`) aren't affected and don't
# need this alias.
_Date = date

# ---------------------------------------------------------------------------
# Shared primitives
# ---------------------------------------------------------------------------


class RecordModel(BaseModel):
    """Overall and region W/L record."""

    wins: int
    losses: int
    ties: int
    region_wins: int
    region_losses: int
    region_ties: int


class SeedingOddsModel(BaseModel):
    """Seed odds for a single team — unweighted (50/50 scenarios) and margin-weighted."""

    p1: float
    p2: float
    p3: float
    p4: float
    p_playoffs: float
    p1_weighted: float = 0.0
    p2_weighted: float = 0.0
    p3_weighted: float = 0.0
    p4_weighted: float = 0.0
    p_playoffs_weighted: float = 0.0


class VenueModel(BaseModel):
    """Physical venue for a game (populated only when location_id is set)."""

    name: str
    city: str | None = None
    latitude: float | None = None
    longitude: float | None = None


class RemainingGameModel(BaseModel):
    """An unplayed region game."""

    team_a: str
    team_b: str
    location_a: str | None = None


# ---------------------------------------------------------------------------
# Meta / navigation
# ---------------------------------------------------------------------------


class SeasonModel(BaseModel):
    """A single available season."""

    season: int


class RegionSummary(BaseModel):
    """One region within a class, with team count."""

    region: int
    team_count: int


class ClassStructure(BaseModel):
    """One classification with its regions."""

    class_: int
    regions: list[RegionSummary]


class SeasonStructureResponse(BaseModel):
    """All classifications and regions for a season."""

    season: int
    classes: list[ClassStructure]


class SeasonDateEntry(BaseModel):
    """One notable date for a season's timeline scrubber.

    ``kind`` is ``"games"`` (at least one game was played) or
    ``"season_start"`` (one day before the season's first game, always
    ``week: 0``). ``week`` is a derived, 1-indexed, Monday-Sunday-bucketed
    week number that counts continuously through the whole season —
    regular season *and* playoffs — so it's always populated for
    ``"games"`` dates; it is **not** a signal for "is this a playoff date"
    (use ``round is not None`` for that). ``round`` is set only for
    unambiguous playoff game dates. ``num_games`` is set only for
    ``"games"`` dates (deduplicated contest count, statewide unless the
    optional ``class`` param scopes the request).

    1A-4A and 5A-7A run offset playoff schedules, so a single date can be a
    playoff date for one group of classes and still regular season (or a
    different round) for another. When that happens (and no ``class`` param
    was given to resolve it), ``round`` is ``null`` for that date rather
    than guessing — ``week`` is still populated — but ``description`` still
    gives a human label, e.g. ``"Week 11 (5A-7A) / First Round (1A-4A)"``.
    On an unambiguous date, ``description`` is just the single label
    (``"Week 13"``, ``"First Round"``) — except the championship, where an
    unscoped ``description`` reads ``"Championship Games"`` (plural; a
    statewide date usually covers several classes' separate games) while
    scoped to one ``class`` it stays ``"Championship Game"`` (singular).
    ``round`` is ``"championship_game"`` either way. Scoped to one
    ``class``, every date is unambiguous.
    """

    date: date
    kind: str  # "games" | "season_start"
    week: int | None = None
    round: str | None = None
    num_games: int | None = None
    description: str | None = None


class SeasonDatesResponse(BaseModel):
    """The set of notable dates for a season, for a timeline scrubber."""

    season: int
    dates: list[SeasonDateEntry]


class ImageUploadResponse(BaseModel):
    """Result of an image upload: the stored path and its URL."""

    path: str
    url: str


class TeamModel(BaseModel):
    """Single team with identity metadata."""

    school: str
    display_name: str
    logo_primary: str
    logo_secondary: str
    logo_tertiary: str
    season: int
    class_: int | None
    region: int | None
    city: str
    mascot: str
    primary_color: str
    secondary_color: str
    secondary_color_hex: str | None = None
    color_variants: dict | None = None
    helmet_url: str | None = None
    helmet_left_url: str | None = None
    helmet_right_url: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    zip: str | None = None


class RoadmapGame(BaseModel):
    """One game on a team's roadmap, with the straight-line distance traveled. ``round`` is
    ``None`` for regular-season games."""

    round: str | None
    date: date
    opponent: str
    location: VenueModel | None
    is_home: bool
    distance_miles: float | None


class RoadmapResponse(BaseModel):
    """A team's full-season roadmap: each game plus cumulative and championship mileage."""

    school: str
    season: int
    games: list[RoadmapGame]
    total_miles: float
    championship_distance_miles: float | None


class YearsWornRange(BaseModel):
    """A contiguous span of seasons: ``end`` None means still worn (only the last span)."""

    start: int
    end: int | None = None


class HelmetShellImagesModel(BaseModel):
    """A helmet design's drawings on one shell (helmet model): its stored image paths facing left
    and right (either may be missing)."""

    shell: str
    image_left: str | None = None
    image_right: str | None = None
    # The uniform archive's drawings, for a design from it: the image is ours where it differs.
    archive_left: str | None = None
    archive_right: str | None = None


class HelmetShellModel(BaseModel):
    """A helmet shell and the seasons the site shows it in for high schools (both open-ended when
    null; ``null`` for both when the year rule never picks it: it's shown only when it's the
    nearest shell a design has)."""

    shell: str
    name: str
    first_season: int | None = None
    last_season: int | None = None


class HelmetDesignModel(BaseModel):
    """A single helmet design variant for a school. Its drawings are per shell, oldest shell first."""

    id: int | None = None
    school: str
    year_first_worn: int
    year_last_worn: int | None = None
    years_worn: list[YearsWornRange] | None = None
    shells: list[HelmetShellImagesModel] = []
    photo: str | None = None
    color: str | None = None
    finish: str | None = None
    facemask_color: str | None = None
    logo: str | None = None
    stripe: str | None = None
    tags: list[str] = []
    notes: str | None = None
    # The seasons it's the school's default helmet (spans, as years_worn); a secondary in its other seasons.
    primary_years: list[YearsWornRange] | None = None
    created_at: datetime
    archive_key: str | None = None  # the uniform archive's key, for a design from it

    @field_validator("tags", mode="before")
    @classmethod
    def _no_tags_is_empty(cls, v):
        """A design stored without tags (NULL) has none."""
        return [] if v is None else v


class HelmetStatsModel(BaseModel):
    """Win/loss record for a helmet design, counted only from games with an
    explicit ``helmet_design_id`` assignment (never inferred)."""

    appearances: int
    games_tracked: int
    wins: int
    losses: int
    ties: int
    games_played: int


class HelmetGameWorn(BaseModel):
    """One game a helmet design was explicitly worn in."""

    school: str
    date: _Date
    opponent: str
    points_for: int | None
    points_against: int | None
    result: str | None
    round: str | None


class HelmetListItemModel(HelmetDesignModel):
    """A helmet design list entry, badged with its win/loss record."""

    stats: HelmetStatsModel


class HelmetDetailModel(HelmetDesignModel):
    """A single helmet design with full stats and the games it was worn in."""

    stats: HelmetStatsModel
    games_worn: list[HelmetGameWorn]


class TeamLogoModel(BaseModel):
    """A single published logo asset version for a school. Mirrors HelmetDesignModel —
    history is keyed by (school, program, treatment, logo_type), is_primary disambiguates
    concurrent marks within one of those lines. *program* is ``athletics`` (the school-wide
    mark) or one program's code; *treatment* is ``standard`` (for light backgrounds) or
    ``inverse`` (for dark backgrounds)."""

    id: int | None = None
    school: str
    logo_type: str
    program: str = "athletics"
    treatment: str = "standard"
    image_url: str | None = None
    year_start: int | None = None
    year_end: int | None = None
    is_primary: bool = False
    has_keyline: bool = False
    notes: str | None = None
    source_submission_id: int | None = None
    created_at: datetime
    updated_at: datetime
    # The uniform archive's key and image, for a logo from it: the image is ours where image_url differs.
    archive_key: str | None = None
    archive_image: str | None = None


# ---------------------------------------------------------------------------
# Standings / scenarios
# ---------------------------------------------------------------------------


class BracketAdvancementOdds(BaseModel):
    """Odds of advancing to each playoff round (unweighted and margin-weighted)."""

    second_round: float
    quarterfinals: float
    semifinals: float
    finals: float
    champion: float
    second_round_weighted: float
    quarterfinals_weighted: float
    semifinals_weighted: float
    finals_weighted: float
    champion_weighted: float

    @model_validator(mode="after")
    def _settle(self) -> "BracketAdvancementOdds":
        """0% and 100% only for certainties, the two modes together (``backend.helpers.certainty``)."""
        return _settle_pairs(self, ("second_round", "quarterfinals", "semifinals", "finals", "champion"))


class HomeGameOdds(BaseModel):
    """P(hosts round | reaches round) for each playoff round (unweighted and margin-weighted)."""

    first_round: float
    second_round: float
    quarterfinals: float
    semifinals: float
    first_round_weighted: float
    second_round_weighted: float
    quarterfinals_weighted: float
    semifinals_weighted: float

    @model_validator(mode="after")
    def _settle(self) -> "HomeGameOdds":
        """0% and 100% only for certainties, the two modes together (``backend.helpers.certainty``)."""
        return _settle_pairs(self, ("first_round", "second_round", "quarterfinals", "semifinals"))


def _settle_pairs(model, fields: tuple[str, ...]):
    """Settle each ``field`` / ``field_weighted`` pair on *model* in place and return it.

    Odds stored since the pipeline settled them pass through unchanged; this catches the ones
    computed on demand (simulations, regions without a snapshot).
    """
    for name in fields:
        t, w = settle_pair(getattr(model, name), getattr(model, f"{name}_weighted"))
        setattr(model, name, t)
        setattr(model, f"{name}_weighted", w)
    return model


class ComputationStateModel(BaseModel):
    """Tiebreaker computation state for a region snapshot."""

    margin_sensitive: bool
    margin_compute_status: str
    computed_at: datetime | None
    margin_computed_at: datetime | None


class PathGameRefModel(BaseModel):
    """A game reference (school/date/opponent) used inside a ``margin_sum`` condition."""

    school: str
    date: date | None
    opponent: str


class PathConditionModel(BaseModel):
    """One atomic condition within a scenario path's AND-group.

    ``type`` discriminates the condition kind (mirrors
    ``scenario_serializers.serialize_condition``'s tagged shape): ``"game_result"``
    is the common single-game case with ``school``/``date``/``opponent``/
    ``required_result`` populated; ``"margin_sum"`` carries a linear margin
    constraint across multiple games via ``games``/``op``/``threshold`` instead of
    a single school/opponent; ``"coin_flip"`` and ``"pd_rank"`` cover
    tiebreaker-only conditions with no associated remaining game (``description``
    carries the fallback text since there's nothing to map to a schedule row).
    ``"bracket_advances"``/``"seed_required"``/``"bracket_win"`` mirror
    ``HomeGameCondition`` (used for bracket-slot ``host_conditions`` and
    ``reach_conditions``): ``school`` carries the team name
    (``HomeGameCondition.team_name``), ``region``/``seed`` identify the
    bracket position the condition is about, ``round_name`` is set for
    ``"bracket_advances"``/``"bracket_win"``, and ``description`` carries a
    rendered sentence (e.g. "Taylorsville advances to Quarterfinals" for
    ``bracket_advances``, used in ``host_conditions``; "Beats Richton in the
    First Round" for ``bracket_win``, used in ``reach_conditions`` — the
    conditions under which a team *reaches* a round at all, as opposed to
    ``host_conditions``' "conditions under which they'd host, given they
    reached").
    """

    type: str = "game_result"  # "game_result" | "margin_sum" | "coin_flip" | "pd_rank" | "bracket_advances" | "seed_required" | "bracket_win"
    school: str | None = None
    date: _Date | None = None
    opponent: str | None = None
    required_result: str | None = None  # "win" | "loss"
    margin_class: str | None = None
    min_margin: int | None = None  # populated for "game_result": winning margin lower bound (inclusive)
    max_margin: int | None = None  # populated for "game_result": upper bound (exclusive); None = unbounded
    games: list[PathGameRefModel] | None = None  # populated for "margin_sum"
    op: str | None = None  # populated for "margin_sum"
    threshold: int | None = None  # populated for "margin_sum"
    description: str | None = None  # human-readable text for margin_sum / coin_flip / pd_rank / bracket_advances / seed_required / bracket_win
    region: int | None = None  # populated for "bracket_advances" / "seed_required" / "bracket_win"
    seed: int | None = None  # populated for "bracket_advances" / "seed_required" / "bracket_win"
    round_name: str | None = None  # populated for "bracket_advances" / "bracket_win"


class PathOutcomeModel(BaseModel):
    """The seeding/playoff outcome a scenario path leads to."""

    type: str  # "seed" | "playoffs" | "eliminated"
    value: int | None = None  # seed number when type == "seed"


class ScenarioPathModel(BaseModel):
    """One minimized path (OR-of-AND conditions) to a specific outcome for a team.

    ``p`` is the outcome's existing unweighted seeding probability (``p1``-``p4``
    for a seed outcome, ``p_playoffs`` for playoffs, ``1 - p_playoffs`` for
    eliminated) — not a per-branch probability. ``conditions`` OR-groups are
    already ordered broadest/most-likely-first by the underlying boolean
    minimizer (``_sort_atom_list``).
    """

    outcome: PathOutcomeModel
    p: float
    conditions: list[list[PathConditionModel]]
    human_text: str


class TeamStandingsEntry(BaseModel):
    """Per-team odds row in a region standings response."""

    school: str
    record: RecordModel
    odds: SeedingOddsModel
    bracket_odds: BracketAdvancementOdds | None = None
    home_game_odds: HomeGameOdds | None = None
    clinched: bool
    eliminated: bool
    coin_flip_needed: bool
    paths: list[ScenarioPathModel] | None = None
    elo: float | None = None  # the team's Elo rating as of the snapshot (what Projected odds use); None if unrated


class TeamStatusModel(BaseModel):
    """One team's current status within a region, for the summary status strip."""

    school: str
    status: str  # "clinched" | "alive" | "eliminated"
    clinched_seed: int | None = None
    record: RecordModel


class RegionLeaderModel(BaseModel):
    """The current #1 team in a region, by actual current standing."""

    school: str
    region_wins: int
    region_losses: int


class RegionSummaryCard(BaseModel):
    """One region's compact summary card for the statewide grand view."""

    region: int
    leader: RegionLeaderModel
    num_teams: int
    num_clinched: int
    num_eliminated: int
    teams_alive: int
    volatility: float
    statuses: list[TeamStatusModel]


class ClassSummary(BaseModel):
    """One classification's regions within the statewide standings summary."""

    class_: int
    regions: list[RegionSummaryCard]


class StandingsSummaryResponse(BaseModel):
    """Statewide standings summary: one card per region across every class."""

    season: int
    as_of_date: date
    classes: list[ClassSummary]


class InsightModel(BaseModel):
    """One deduped key insight in the statewide insights feed."""

    as_of_date: date
    class_: int
    region: int
    teams: list[str]
    human_text: str
    kind: str | None = None


class InsightsResponse(BaseModel):
    """Statewide, deduped, newest-first feed of key insights."""

    insights: list[InsightModel]


class TravelTripEntry(BaseModel):
    """One away game, ranked by straight-line distance traveled."""

    school: str
    opponent: str
    date: date
    distance_miles: float
    human_text: str


class TravelCumulativeEntry(BaseModel):
    """One school's total away-game mileage in the requested window."""

    school: str
    distance_miles: float
    human_text: str


class TravelInsightsResponse(BaseModel):
    """Statewide travel highlights, computed live — separate from the region-scoped /insights feed.

    ``longest_trips`` ranks individual away games by distance; ``longest_cumulative`` ranks
    schools by total away-game mileage across the window. Both default to a fixed window
    (the current Monday-Sunday week for trips, season-to-date for cumulative) when
    ``date_from``/``date_to`` aren't given.
    """

    season: int
    date_from: date | None
    date_to: date
    longest_trips: list[TravelTripEntry]
    longest_cumulative: list[TravelCumulativeEntry]


class ScenarioGameOutcome(BaseModel):
    """The result of one remaining game in a scenario."""

    winner: str
    loser: str


class OpenGroupModel(BaseModel):
    """A tie a scenario leaves to the tiebreaker: its teams' places in ``outcomes`` are only listed
    alphabetically, since the scenario doesn't say their order. ``step`` is where it's decided from:
    3 (point differential, then points allowed), 5 (fewest points allowed, then a coin flip) or
    6 (a coin flip)."""

    step: int
    teams: list[str]
    description: str


class ScenarioTieCondition(BaseModel):
    """One game result an explanation's ``when`` needs: ``winner`` beats ``loser``, by at least
    ``min_margin`` and less than ``max_margin`` (None: no upper limit; a margin of 12 counts as 12 or
    more, as point differential is capped there). A plain win is 1 and None."""

    winner: str
    loser: str
    min_margin: int = 1
    max_margin: int | None = None


class ScenarioTieExplanation(BaseModel):
    """How one tie reaching the playoff places breaks in a scenario's finish ("why this order").

    ``teams`` in the finish's order (a tie it leaves open, in its places alphabetically), ``places``
    the places they take, ``steps`` one sentence per tiebreaker step applied, in order, with the
    numbers it compared; one that varies with the margins ``when`` allows is given as the range it
    takes ("+1 to +11"). Only a step turning on a score still to come (fewest points allowed), or a
    tie the scenario leaves open, ends it early, saying what decides it from there. ``when`` picks
    it out among the results giving this finish, starting from one of the scenario's ways: any one
    set of results (each all of its game results) is enough; empty when it holds whichever way the
    finish comes about.
    """

    teams: list[str]
    places: list[int]
    steps: list[str]
    when: list[list[ScenarioTieCondition]] = []


class ScenarioEntry(BaseModel):
    """One complete-scenario entry: the game results that produce a specific seeding."""

    scenario_num: int
    sub_label: str
    title: str | None = None
    game_winners: list[ScenarioGameOutcome]
    outcomes: dict[str, str]  # team → seed number ("1"–"4")
    conditions: list[dict] | None = (
        None  # structured form of `title` (GameResult/MarginCondition/PDRankCondition/TiebreakDecision dicts)
    )
    # Every alternative set of conditions when more than one leads to this outcome (any one is enough);
    # `conditions` is the first.
    condition_groups: list[list[dict]] | None = None
    open_groups: list[OpenGroupModel] | None = None
    # The chance of this scenario's finish (its seeds and open ties), Toss-up and Projected. Scenarios
    # that reach the same finish by different results share it; the finishes' chances add up to 1.
    # None for snapshots stored before scenarios carried odds, and for a simulated result.
    p: float | None = None
    p_weighted: float | None = None
    # How the finish's ties reaching the playoff places break; every scenario reaching the same finish
    # carries the same list. Empty when it has no such tie; None for snapshots stored before it.
    explanation: list[ScenarioTieExplanation] | None = None


class KeyInsightConditionModel(BaseModel):
    """A single game-result condition within a key insight.

    ``min_margin``/``max_margin`` bound the winning margin (``max_margin``
    exclusive, ``None`` = unbounded); the defaults mean a plain win.
    """

    winner: str
    loser: str
    min_margin: int = 1
    max_margin: int | None = None


class KeyInsightModel(BaseModel):
    """A pre-computed actionable insight about a team's seeding or playoff status."""

    insight_type: str
    team: str
    seed: int | None = None
    conditions: list[KeyInsightConditionModel]
    rendered: str
    r_computed: int


class TiebreakModel(BaseModel):
    """How one tie in a finished region's standings was broken.

    ``teams`` in the order they finished, with their region ``records`` and the ``places`` they
    took; ``steps`` one sentence per tiebreaker step applied, in order, with the actual numbers;
    ``coin_flip`` any groups level on every step, whose order a coin flip decides.
    """

    teams: list[str]
    records: list[str]
    places: list[int]
    steps: list[str]
    coin_flip: list[list[str]] = []


class StandingsResponse(BaseModel):
    """Region standings with seeding odds and (if available) scenarios."""

    season: int
    class_: int
    region: int
    as_of_date: date
    scenarios_available: bool
    remaining_games: list[RemainingGameModel]
    teams: list[TeamStandingsEntry]
    scenarios: list[ScenarioEntry] | None = None
    key_insights: list[KeyInsightModel] | None = None
    computation_state: ComputationStateModel | None = None
    headline: str | None = None
    # Once every region game is played: how each tie in the standings was broken (an empty list
    # when there were none). None while games remain.
    tiebreaks: list[TiebreakModel] | None = None


class ClassRegionStandings(BaseModel):
    """One region's full standings table within the class view (no scenarios)."""

    region: int
    teams: list[TeamStandingsEntry]


class ClassStandingsResponse(BaseModel):
    """Full standings tables for every region in one class, one request."""

    season: int
    class_: int
    as_of_date: date
    regions: list[ClassRegionStandings]
    # Earliest and latest time the rows shown were calculated (None for rows stored without one).
    computed_from: datetime | None = None
    computed_to: datetime | None = None


# ---------------------------------------------------------------------------
# Rankings
# ---------------------------------------------------------------------------


class TeamRankEntry(BaseModel):
    """One team in a rankings response, with all odds, Elo/RPI, and a convenience sort_value field."""

    school: str
    class_: int
    region: int
    as_of_date: date
    record: RecordModel
    seeding_odds: SeedingOddsModel
    bracket: BracketAdvancementOdds
    home: HomeGameOdds
    elo: float | None
    rpi: float | None
    sort_value: float
    rank: int
    rank_prev: int | None
    rank_delta: int | None


class RankingsResponse(BaseModel):
    """Ranked list of teams for a class, sorted by a single odds metric or Elo/RPI."""

    season: int
    class_: int
    sort_by: str
    teams: list[TeamRankEntry]


class StatewideRankingsResponse(BaseModel):
    """Top teams statewide, ranked by Elo (the only metric comparable across class sizes)."""

    season: int
    sort_by: str = "elo"
    teams: list[TeamRankEntry]


# ---------------------------------------------------------------------------
# Hosting odds
# ---------------------------------------------------------------------------


class RoundHostingOdds(BaseModel):
    """Hosting probability for one playoff round."""

    p_host_given_reach: float | None
    p_host_overall: float | None
    p_host_given_reach_weighted: float | None = None
    p_host_overall_weighted: float | None = None


class TeamHostingEntry(BaseModel):
    """Per-team hosting odds across all rounds."""

    school: str
    first_round: RoundHostingOdds
    second_round: RoundHostingOdds
    quarterfinals: RoundHostingOdds
    semifinals: RoundHostingOdds
    scenarios: dict[str, Any] | None = None


class HostingResponse(BaseModel):
    """Region hosting odds response."""

    season: int
    class_: int
    region: int
    as_of_date: date
    teams: list[TeamHostingEntry]


class ClassHostingResponse(BaseModel):
    """Hosting odds across all regions for a classification."""

    season: int
    class_: int
    as_of_date: date
    regions: list[HostingResponse]


# ---------------------------------------------------------------------------
# Bracket advancement
# ---------------------------------------------------------------------------


class BracketSlotHosting(BaseModel):
    """Hosting odds for one bracket slot across all playoff rounds."""

    first_round: RoundHostingOdds
    second_round: RoundHostingOdds
    quarterfinals: RoundHostingOdds
    semifinals: RoundHostingOdds


class TeamBracketEntry(BaseModel):
    """Per-slot bracket advancement odds and hosting odds.

    ``school`` is populated only when the team has clinched that seed position
    (``p{seed}`` is 1, give or take storage rounding).  Before seedings are locked, ``school`` is None
    and the slot is identified by ``region`` + ``seed``.

    ``*_weighted`` fields use Elo-based win probabilities; ``null`` when no
    Elo ratings exist for the season.  ``hosting`` contains ``p_host_given_reach``
    and ``p_host_overall`` hosting odds per round (``null`` fields for 5A–7A second_round).
    """

    region: int
    seed: int
    school: str | None
    second_round: float
    quarterfinals: float
    semifinals: float
    finals: float
    champion: float
    second_round_weighted: float | None = None
    quarterfinals_weighted: float | None = None
    semifinals_weighted: float | None = None
    finals_weighted: float | None = None
    champion_weighted: float | None = None
    hosting: BracketSlotHosting | None = None


class SlotOutlookTeam(BaseModel):
    """One candidate team's outlook for a single bracket slot/round.

    ``p_reach`` is the probability the team plays in this slot's game;
    ``p_host_overall`` is always ``p_reach * p_host_given_reach``, computed
    server-side for consistency. ``*_weighted`` fields use Elo-based win
    probabilities; ``null`` when no Elo ratings exist for the season.
    ``host_conditions``/``reach_conditions`` are ``null`` unless the request
    passed ``include_conditions=true``. ``host_conditions`` is the
    OR-of-AND-groups of conditions under which this team would host, given
    it reaches the round (an empty list means "computed, but this team
    never hosts"). ``reach_conditions`` is the OR-of-AND-groups of
    conditions under which this team reaches the round *at all* — i.e. wins
    every round strictly before it (an unconditional, already-guaranteed
    reach — e.g. ``first_round``, which requires no prior win — is
    represented as a single empty AND-group, ``[[]]``). Each group is a list
    of ``PathConditionModel``.
    """

    school: str
    p_reach: float
    p_host_given_reach: float | None
    p_host_overall: float
    p_reach_weighted: float | None = None
    p_host_given_reach_weighted: float | None = None
    p_host_overall_weighted: float | None = None
    reach_conditions: list[list[PathConditionModel]] | None = None
    host_conditions: list[list[PathConditionModel]] | None = None


class SlotOutlookResponse(BaseModel):
    """Every team still alive for one bracket slot/round, ranked by chance of reaching it."""

    season: int
    class_: int
    round: str
    slot: int
    as_of_date: date
    teams: list[SlotOutlookTeam]


class BracketParticipant(BaseModel):
    """A team occupying one side of a bracket game slot."""

    region: int
    seed: int
    school: str | None = None


class BracketGameResult(BaseModel):
    """Outcome of a completed bracket game."""

    winner: BracketParticipant
    loser: BracketParticipant | None = None
    winner_score: int | None = None
    loser_score: int | None = None
    simulated: bool = False


class BracketGame(BaseModel):
    """One game node in the bracket tree.

    R1 leaf nodes have ``slot`` set and ``participant_a``/``participant_b``
    pre-populated with region and seed (school is null until seedings clinch).
    All later-round nodes have ``feeds_from`` set: a pair of 0-based indices
    into the *previous* round's game list indicating which two winners meet here.
    ``slot`` is ``None`` for non-R1 nodes.

    ``participant_a`` and ``participant_b`` are positional: on R1 nodes
    ``participant_a`` is the format-designated home side; on R2+ nodes it is the
    ``feeds_from[0]`` winner — neither implies hosting.
    ``home_team`` is the authoritative ``{ region, seed, school }`` object for who
    hosts the game. Always set on R1 nodes (region/seed known from the format;
    school null until seedings clinch). Set on R2+ nodes when one participant's
    p_host_given_reach hosting odds are 1.0; null when hosting is not yet determined.
    ``result`` is set once the game has a confirmed or simulated outcome.
    """

    slot: int | None = None
    feeds_from: list[int] | None = None
    round: str | None = None
    participant_a: BracketParticipant | None = None
    participant_b: BracketParticipant | None = None
    home_team: BracketParticipant | None = None
    result: BracketGameResult | None = None
    venue: VenueModel | None = None


class ChampionshipGame(BaseModel):
    """The championship game, fed by the two Semifinal winners."""

    feeds_from_halves: list[str] = ["N", "S"]
    north_participant: BracketParticipant | None = None
    south_participant: BracketParticipant | None = None
    result: BracketGameResult | None = None
    venue: VenueModel | None = None


class BracketLayout(BaseModel):
    """Pre-computed bracket tree for both halves plus the championship.

    ``halves`` maps each bracket half identifier (``"N"`` or ``"S"``) to a list
    of rounds.  ``rounds[0]`` contains the First Round games (``BracketGame``
    nodes with ``slot/home/away``).  Each subsequent round contains games whose
    ``feeds_from`` pair references the two preceding-round indices that produced
    the participants.  The final element of each half's round list is the
    Semifinal.

    ``championship`` carries the two SF-winner participants and the result once
    the championship game has been played.
    """

    halves: dict[str, list[list[BracketGame]]]
    championship: ChampionshipGame


class GameHelmet(BaseModel):
    """The helmet *school* wore (or will wear) against *opponent* in a playoff game, set by a moderator:
    it wins over the team's usual helmet (``/teams``' ``helmet_*_url``) for that game. The same fields."""

    school: str
    opponent: str
    helmet_url: str | None = None
    helmet_left_url: str | None = None
    helmet_right_url: str | None = None


class BracketResponse(BaseModel):
    """Full bracket advancement odds for a class (both halves), and the helmets set for its games."""

    season: int
    class_: int
    bracket_layout: BracketLayout
    teams: list[TeamBracketEntry]
    game_helmets: list[GameHelmet] = []


class MatchupFeeder(BaseModel):
    """A first-round (region, seed) position that can arrive on one side of a game."""

    region: int
    seed: int


class MatchupOccupant(BaseModel):
    """A team that can fill one side of a bracket game.

    ``p_reach`` is the chance this team is the one on this side (the side's
    values sum to 1). ``is_locked`` means it's certain: seed clinched and every
    game before this one won. ``p_champion`` (the championship game only, null
    elsewhere) is the chance it wins the state championship, the same figure as
    its ``bracket_odds.champion``. ``*_weighted`` is Projected (Elo) odds; null
    when no ratings exist.
    """

    team: str
    p_reach: float
    p_reach_weighted: float | None
    is_locked: bool
    p_champion: float | None = None
    p_champion_weighted: float | None = None


class MatchupSide(BaseModel):
    """One side of a bracket game: where it comes from and who might fill it.

    ``bye`` is true for a first-round side whose seed doesn't exist: its region has too few teams
    for it (a three-team region has no #4 seed). ``occupants`` is then empty, and the other side's
    team advances to the next round without playing.
    """

    feeders: list[MatchupFeeder]
    occupants: list[MatchupOccupant]
    bye: bool = False


class Matchup(BaseModel):
    """One specific pairing for a bracket game.

    ``team_a`` is from side A. ``p_matchup`` is the chance this exact game
    happens; ``p_host_a`` the chance team_a hosts it if it does (null at a
    neutral site). Computed from the region's joint seeding, never by
    multiplying two teams' separate odds.
    """

    team_a: str
    team_b: str
    p_matchup: float
    p_matchup_weighted: float | None
    p_host_a: float | None
    p_host_a_weighted: float | None


class MatchupRemainder(BaseModel):
    """Combined chance of every pairing too unlikely to list (below 0.5% in both modes), and how many there are."""

    p_matchup: float
    p_matchup_weighted: float | None
    count: int = 0


class BracketMatchupGame(BaseModel):
    """Possible occupants and matchups for one bracket game.

    ``id`` is ``{half}-{round_index}-{game_index}`` (matching the position of
    the game in ``BracketLayout.halves``) or ``final`` for the championship.
    ``matchups`` is null when a region's joint seeding isn't stored for this
    snapshot (see ``notes``); the sides are still complete.
    """

    id: str
    round: str
    half: str | None
    decided: bool
    side_a: MatchupSide
    side_b: MatchupSide
    matchups: list[Matchup] | None
    other: MatchupRemainder | None
    notes: list[str]


class BracketMatchupsResponse(BaseModel):
    """Who might play whom, and where, in every game of a class's bracket."""

    season: int
    class_: int
    as_of_date: date | None
    games: list[BracketMatchupGame]


# ---------------------------------------------------------------------------
# Games
# ---------------------------------------------------------------------------


class GameModel(BaseModel):
    """A single game (played or upcoming)."""

    game_id: int | None = None
    season: int
    date: date | None
    team_a: str
    team_b: str
    score_a: int | None = None
    score_b: int | None = None
    location_a: str | None = None
    is_region_game: bool
    status: str | None = None
    final: bool = False
    round: str | None = None
    kickoff_time: datetime | None = None
    overtime: int | None = None
    game_quarter: int | None = None
    game_clock: str | None = None
    source: str | None = None
    venue: VenueModel | None = None
    helmet_a: HelmetDesignModel | None = None
    helmet_b: HelmetDesignModel | None = None
    pregame_prob: float | None = None
    live_prob: float | None = None
    prob_as_of: datetime | None = None


class PreGameWinProbResponse(BaseModel):
    """Pre-game win probability with Elo context."""

    team_a: str
    team_b: str
    elo_a: float
    elo_b: float
    elo_date_a: date
    elo_date_b: date
    location_a: str | None
    hfa_adjustment: float
    p_team_a: float


class UpsetModel(BaseModel):
    """A finished game the model rated as an upset for the winner."""

    school: str
    opponent: str
    date: date
    points_for: int
    points_against: int
    pregame_prob: float
    class_: int | None
    region: int | None
    region_game: bool


class UpsetsResponse(BaseModel):
    """Finished games sorted by the winner's pregame win probability, ascending."""

    upsets: list[UpsetModel]


class LiveWinProbResponse(BaseModel):
    """In-game win probability (regulation)."""

    p_team_a: float


class OTWinProbResponse(BaseModel):
    """OT mid-possession win probability."""

    p_team_a: float


# ---------------------------------------------------------------------------
# Ratings
# ---------------------------------------------------------------------------


class TeamRatingModel(BaseModel):
    """Current Elo and RPI for a single team."""

    school: str
    season: int
    elo: float
    rpi: float | None
    as_of_date: date
    games_played: int
    computed_at: datetime


class MoverModel(BaseModel):
    """A team's Elo change between two rating snapshots."""

    school: str
    class_: int | None
    region: int | None
    elo_before: float
    elo_after: float
    delta: float


class MoversResponse(BaseModel):
    """Biggest Elo risers/fallers between two rating snapshots."""

    risers: list[MoverModel]
    fallers: list[MoverModel]


class EloSnapshot(BaseModel):
    """Single date point in an Elo trend series."""

    date: date
    elo: float
    rpi: float | None


class EloTrendResponse(BaseModel):
    """Elo time-series for one team."""

    school: str
    season: int
    snapshots: list[EloSnapshot]


# ---------------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------------


class LocationModel(BaseModel):
    """A venue in the locations table."""

    id: int
    name: str
    city: str | None = None
    home_team: str | None = None


class LocationDetailModel(BaseModel):
    """A venue with full coordinate data."""

    id: int
    name: str
    city: str | None = None
    home_team: str | None = None
    latitude: float | None = None
    longitude: float | None = None


class AdminSchoolModel(BaseModel):
    """A school as /moderate edits it: its stored values (``base``, the pipelines') and its overrides,
    and where its stored image paths (logos, helmets, on R2) are served from (``image_base``)."""

    school: str
    base: dict[str, Any]
    overrides: dict[str, Any]
    image_base: str


class SchoolLookModel(BaseModel):
    """A school's past look: its stored values (``base``: the looks file's, or as added on /moderate),
    its overrides, where it came from (``source``: "file" or "moderator") and its color variants (from
    its colors with overrides)."""

    id: int
    school: str
    source: str
    note: str | None
    base: dict[str, Any]
    overrides: dict[str, Any]
    color_variants: dict[str, Any] | None


class OverrideAuditRow(BaseModel):
    """One active manual override entry."""

    source: str
    key: str
    value: str


class ColorVariantsRecomputeResult(BaseModel):
    """Result of recomputing color_variants for a single school."""

    school: str
    color_variants: dict | None


class BulkColorRecomputeResult(BaseModel):
    """Result of recomputing color_variants for a batch of schools."""

    recomputed: int
    clamp_failed_schools: list[str]


class ChampionshipGameRow(BaseModel):
    """One game row updated by assign-championship-venue."""

    school: str
    date: date
    opponent: str
    class_: int


class AssignChampionshipVenueResult(BaseModel):
    """Result of assigning a championship venue."""

    season: int
    location_id: int
    location_name: str
    classes: list[int]
    games_updated: int
    games: list[ChampionshipGameRow]
    dry_run: bool


class ChampionshipVenueAssignment(BaseModel):
    """One season/class's currently assigned championship venue."""

    season: int
    class_: int
    location_id: int
    location_name: str
    kickoff: datetime | None = None  # championship_venues.kickoff


class ChampionshipVenueModel(BaseModel):
    """One season/class's championship venue, for the public almanac view."""

    season: int
    class_: int
    location: LocationDetailModel
    has_games: bool
    # When the game starts: a moderator's kickoff_time override on its Championship Game rows, else
    # championship_venues.kickoff; null when neither is known.
    kickoff: datetime | None = None


# ---------------------------------------------------------------------------
# Submissions
# ---------------------------------------------------------------------------


class SubmissionCreatedResponse(BaseModel):
    """Returned after a user successfully creates a submission."""

    id: int
    type: str
    school: str | None
    submitted_at: datetime


class HelmetAssignmentAlreadyConfirmed(BaseModel):
    """Returned instead of SubmissionCreatedResponse when a helmet-assignment submission
    exactly matches the game's current assignment — no new submission is queued."""

    already_confirmed: bool = True
    school: str
    date: _Date
    helmet_design_id: int


class SubmissionSummary(BaseModel):
    """A submission row as returned in list views."""

    id: int
    type: str
    status: str
    school: str | None
    submitted_at: datetime
    reviewed_at: datetime | None
    helmet_design_id: int | None = None


class SubmissionDetail(SubmissionSummary):
    """A single submission with its full payload and moderator notes."""

    payload: dict
    moderator_notes: str | None


class CurrentGameScore(BaseModel):
    """The live game row (games_effective) a score or date report would correct, from the submitting school's side."""

    opponent: str | None
    location: str | None
    points_for: int | None
    points_against: int | None
    result: str | None
    date: date_type | None = None


class ModerationQueueItem(SubmissionDetail):
    """A submission as the moderation page shows it: the full payload, plus the game a score would change."""

    current_game: CurrentGameScore | None = None
    # For a design from the uniform archive: where its drawings' paths are served from.
    image_base: str | None = None


class ModerationQueue(BaseModel):
    """One page of the moderation queue and the pending count for each submission type."""

    pending_counts: dict[str, int]
    items: list[ModerationQueueItem]


class ClientConfig(BaseModel):
    """Public settings the site's browser code needs: the Turnstile site key, the moderator sign-in,
    and where the API docs are (Swagger UI is only served in some environments).

    Each value is None when that feature isn't configured on this server.
    """

    turnstile_site_key: str | None
    auth0_domain: str | None
    auth0_audience: str | None
    auth0_client_id: str | None
    api_docs_url: str | None = None
    # PostHog: the project key the site's visit counts go to, and the dashboards linked for the owner on /moderate
    # (web analytics, and the "Site activity" dashboard scripts/posthog_dashboard.py builds).
    posthog_key: str | None = None
    posthog_dashboard_url: str | None = None
    posthog_activity_url: str | None = None
    # The feature flags on for this viewer (backend/helpers/feature_flags.py): those on for everyone, and for the
    # owner's browser, those on for the owner only too.
    features: list[str] = []


class FeatureFlagModel(BaseModel):
    """A feature flag as /moderate shows it: what it switches, and who sees it (off, owner or on)."""

    name: str
    description: str
    state: Literal["off", "owner", "on"]
    updated_at: datetime | None = None


class ColorVariantsPreview(BaseModel):
    """Primary + secondary color_variants blobs for a preview (no computed_at/algorithm_version — ephemeral)."""

    primary: dict | None
    secondary: list[dict]


class ColorSubmissionPreview(BaseModel):
    """Current vs. proposed WCAG color variants for a pending 'colors' submission.

    Computed on demand via the same compute_color_variants() call approval
    uses, so it never drifts from what actually gets persisted on approve —
    but it is itself never persisted (never computed on read only governs the
    team-facing color_variants column; this preview is inherently ephemeral).
    """

    submission_id: int
    school: str
    current: ColorVariantsPreview
    proposed: ColorVariantsPreview


# ---------------------------------------------------------------------------
# Auth / Users
# ---------------------------------------------------------------------------


class UserProfileResponse(BaseModel):
    """Full profile returned from GET /users/me."""

    id: int
    email: str
    display_name: str
    role: str
    favorite_team: str | None
    is_active: bool
    created_at: datetime
    phone: str | None
    hometown: str | None
    followed_teams: list[str]
    games_attended_count: int


class AttendedGameModel(BaseModel):
    """A game the user has marked as attended."""

    school: str
    date: date
    opponent: str
    result: str | None
    venue: VenueModel | None
    distance_miles: float | None


class UserAdminRow(BaseModel):
    """User row as seen in the owner-only admin list."""

    id: int
    email: str
    display_name: str
    role: str
    is_active: bool
    created_at: datetime
