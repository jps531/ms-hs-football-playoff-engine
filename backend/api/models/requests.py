"""Pydantic request body models for the playoff engine REST API."""

from datetime import date as date_type
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from backend.helpers.image_helpers import LogoProgram, LogoTreatment, LogoType

# ---------------------------------------------------------------------------
# Override field type aliases — used in request bodies and DELETE path validation
# ---------------------------------------------------------------------------

SchoolOverrideField = Literal[
    "display_name",
    "mascot",
    "primary_color",
    "secondary_color",
    "primary_color_hex",
    "secondary_color_hex",
    "latitude",
    "longitude",
]

GameOverrideField = Literal[
    "location",
    "location_id",
    "points_for",
    "points_against",
    "region_game",
    "round",
    "kickoff_time",
    "game_status",
    "game_quarter",
    "game_clock",
    "overtime",
    "ot_period_start_score_for",
    "ot_period_start_score_against",
    "ot_next_possession",
]

LocationOverrideField = Literal["home_team", "latitude", "longitude"]


class GameResultRequest(BaseModel):
    """A single hypothetical game result for what-if simulation."""

    winner: str
    loser: str
    winner_score: int | None = None
    loser_score: int | None = None


class SimulateRegionRequest(BaseModel):
    """Request body for region what-if simulation endpoints."""

    results: list[GameResultRequest] = Field(min_length=1, max_length=20)


class ParticipantRef(BaseModel):
    """A bracket participant identified by school name OR by (region, seed) slot.

    Accepts a plain string for backward compatibility:
    ``"School Name"`` coerces to ``ParticipantRef(school="School Name")``.
    """

    school: str | None = None
    region: int | None = Field(default=None, ge=1, le=8)
    seed: int | None = Field(default=None, ge=1, le=4)

    @model_validator(mode="before")
    @classmethod
    def _coerce_string(cls, v: object) -> object:
        """Coerce a plain school-name string into a ``{"school": ...}`` mapping."""
        if isinstance(v, str):
            return {"school": v}
        return v

    @model_validator(mode="after")
    def _validate_ref(self) -> "ParticipantRef":
        """Require exactly one of ``school`` or the (``region``, ``seed``) pair."""
        has_name = self.school is not None
        half_slot = (self.region is None) != (self.seed is None)
        has_slot = self.region is not None and self.seed is not None
        if half_slot:
            raise ValueError("'region' and 'seed' must both be provided together")
        if has_name and has_slot:
            raise ValueError("Provide either 'school' or 'region'+'seed', not both")
        if not has_name and not has_slot:
            raise ValueError("Provide either 'school' or 'region'+'seed'")
        return self


_VALID_ROUNDS = {"second_round", "quarterfinals", "semifinals"}


class BracketGameResultRequest(BaseModel):
    """A hypothetical bracket game result — participants identified by name or (region, seed).

    Provide either ``loser`` (specific opponent) or ``round`` (unspecified opponent),
    but not both.  When ``round`` is given, all teams that could have faced the winner
    in that round are marked eliminated so they do not appear in later rounds.
    """

    winner: ParticipantRef
    loser: ParticipantRef | None = None
    round: str | None = None
    winner_score: int | None = None
    loser_score: int | None = None

    @model_validator(mode="after")
    def _validate_loser_or_round(self) -> "BracketGameResultRequest":
        """Require exactly one of ``loser`` or ``round``, and validate ``round``'s value."""
        has_loser = self.loser is not None
        has_round = self.round is not None
        if not has_loser and not has_round:
            raise ValueError("provide either 'loser' or 'round'")
        if has_loser and has_round:
            raise ValueError("provide either 'loser' or 'round', not both")
        if has_round and self.round not in _VALID_ROUNDS:
            raise ValueError(f"'round' must be one of {sorted(_VALID_ROUNDS)}")
        return self


class SimulateBracketRequest(BaseModel):
    """Request body for all three bracket/hosting simulate endpoints."""

    results: list[BracketGameResultRequest] = Field(min_length=1, max_length=20)


class LiveWinProbRequest(BaseModel):
    """Request body for live (in-game regulation) win probability."""

    pregame_prob: float = Field(gt=0.0, lt=1.0)
    current_margin: int
    seconds_remaining: int = Field(ge=0, le=2880)


class OTWinProbRequest(BaseModel):
    """Request body for OT mid-possession win probability."""

    pregame_prob: float = Field(gt=0.0, lt=1.0)
    ot_scored_margin: int = Field(ge=0)


# ---------------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------------


class AssignChampionshipVenueRequest(BaseModel):
    """Request body for assigning a venue to championship games."""

    season: int
    location: str = Field(
        description=(
            "Venue as the admin would pick/type it — matched case-insensitively and exactly "
            "against either locations.name (e.g. 'Renasant Stadium') or locations.home_team "
            "(e.g. 'Southern Miss'). Must resolve to exactly one location."
        )
    )
    class_: int | None = Field(default=None, alias="class", ge=1, le=7)

    model_config = {"populate_by_name": True}


class SetChampionshipKickoffRequest(BaseModel):
    """When a season/class's championship game starts, in Central time, or null to clear it."""

    kickoff: str | None = Field(
        default=None,
        pattern=r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}$",
        description="Central (Mississippi) wall-clock time, 'YYYY-MM-DDTHH:MM' (e.g. '2026-12-05T12:00'); null clears it.",
    )


# ---------------------------------------------------------------------------
# Override endpoints
# ---------------------------------------------------------------------------


class SetSchoolOverrideRequest(BaseModel):
    """Set one key in a school's overrides JSONB, shadowing the pipeline-written value."""

    field: SchoolOverrideField
    value: str


SchoolLookOverrideField = Literal[
    "first_season",
    "last_season",
    "mascot",
    "primary_color",
    "secondary_color",
    "primary_color_hex",
    "secondary_color_hex",
    "approximate",
]


class SetSchoolLookOverrideRequest(BaseModel):
    """Override one field of a past look. Seasons are a year, or blank (as far back as known, or still
    in use); ``approximate`` is "true" or "false"; a hex color is #RRGGBB (a secondary may be several,
    comma-joined)."""

    field: SchoolLookOverrideField
    value: str = Field(max_length=200)


class CreateSchoolLookRequest(BaseModel):
    """A past look added on /moderate (the looks file's pipeline leaves it alone)."""

    first_season: int | None = Field(default=None, ge=1900, le=2100)
    last_season: int | None = Field(default=None, ge=1900, le=2100)
    mascot: str | None = Field(default=None, max_length=80)
    primary_color: str | None = Field(default=None, max_length=60)
    secondary_color: str | None = Field(default=None, max_length=60)
    primary_color_hex: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    secondary_color_hex: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}(\s*,\s*#[0-9A-Fa-f]{6})*$")
    approximate: bool = False
    note: str | None = Field(default=None, max_length=500)


class BulkRecomputeColorsRequest(BaseModel):
    """Recompute color_variants for a set of schools, or every school if omitted."""

    schools: list[str] | None = None


class SetGameOverrideRequest(BaseModel):
    """Set one key in a game row's overrides JSONB, shadowing the pipeline-written value."""

    field: GameOverrideField
    value: str


class SetLocationOverrideRequest(BaseModel):
    """Set one key in a location's overrides JSONB, shadowing the base column value."""

    field: LocationOverrideField
    value: str


# ---------------------------------------------------------------------------
# Game helmet assignment
# ---------------------------------------------------------------------------


class SetGameHelmetRequest(BaseModel):
    """Assign or clear the helmet design worn by a school in a specific game."""

    helmet_design_id: int | None


# ---------------------------------------------------------------------------
# School season flags
# ---------------------------------------------------------------------------


class PatchSchoolSeasonRequest(BaseModel):
    """Manually-managed school_season fields (pipeline never writes these)."""

    is_active: bool


class UpsertSchoolSeasonRequest(BaseModel):
    """Create or overwrite a school_seasons row with explicit class, region, and is_active.

    A quick fix until the season's region file (backend/data/regions/) has the change:
    the next regions load writes the file's class and region over it.

    ``copy_identity_from`` — if provided, copies mascot, colors, city, zip, latitude, and
    longitude from that school into the new school's base columns immediately, so identity
    data is available before the MHSAA identity and NCES pipelines run. 404s if the source
    school does not exist.
    """

    class_: int = Field(alias="class", ge=1, le=7)
    region: int = Field(ge=1, le=8)
    is_active: bool = True
    copy_identity_from: str | None = None

    model_config = {"populate_by_name": True}


# ---------------------------------------------------------------------------
# Location CRUD
# ---------------------------------------------------------------------------


class CreateLocationRequest(BaseModel):
    """Create a new venue in the locations table."""

    name: str
    city: str | None = None
    home_team: str | None = None
    latitude: float | None = None
    longitude: float | None = None


class PatchLocationRequest(BaseModel):
    """Partial update for an existing venue — only provided fields are written."""

    name: str | None = None
    city: str | None = None
    home_team: str | None = None
    latitude: float | None = None
    longitude: float | None = None


# ---------------------------------------------------------------------------
# Helmet design CRUD
# ---------------------------------------------------------------------------


class YearsWornRangeInput(BaseModel):
    """A contiguous span of seasons: ``end`` None means still worn (only the last span)."""

    start: int = Field(ge=1880, le=2100)
    end: int | None = Field(default=None, ge=1880, le=2100)


class CreateHelmetDesignRequest(BaseModel):
    """Create a new helmet design record. Upload images separately via /images/helmets/{id}/{type}.

    The seasons it was worn are ``year_first_worn`` to ``year_last_worn``, or ``years_worn``'s spans (which then
    set both). ``primary_years``: the seasons it's the school's default, within those; taken from the school's
    other designs."""

    school: str
    year_first_worn: int
    year_last_worn: int | None = None
    years_worn: list[YearsWornRangeInput] | None = None
    color: str | None = None
    finish: str | None = None
    facemask_color: str | None = None
    logo: str | None = None
    stripe: str | None = None
    tags: list[str] = []
    notes: str | None = None
    primary_years: list[YearsWornRangeInput] | None = None
    from_submission_id: int | None = None


class PatchHelmetDesignRequest(BaseModel):
    """Partial update for a helmet design — only provided fields are written. Image columns are managed via /images/helmets/."""

    year_first_worn: int | None = None
    year_last_worn: int | None = None
    years_worn: list[YearsWornRangeInput] | None = None
    color: str | None = None
    finish: str | None = None
    facemask_color: str | None = None
    logo: str | None = None
    stripe: str | None = None
    tags: list[str] | None = None
    notes: str | None = None
    primary_years: list[YearsWornRangeInput] | None = None


class CreateTeamLogoRequest(BaseModel):
    """Create a new team_logos record. Upload the asset separately via
    POST /api/v1/images/team-logos/{id}."""

    school: str
    logo_type: LogoType
    program: LogoProgram = "athletics"
    treatment: LogoTreatment = "standard"
    year_start: int | None = None
    year_end: int | None = None
    is_primary: bool = False
    has_keyline: bool = False
    notes: str | None = None
    from_submission_id: int | None = None


class PatchTeamLogoRequest(BaseModel):
    """Partial update for a team_logos row — only provided fields are written.
    Image column is managed via /images/team-logos/."""

    program: LogoProgram | None = None
    treatment: LogoTreatment | None = None
    year_start: int | None = None
    year_end: int | None = None
    is_primary: bool | None = None
    has_keyline: bool | None = None
    notes: str | None = None


# ---------------------------------------------------------------------------
# User submissions
# ---------------------------------------------------------------------------


class ColorEntry(BaseModel):
    """A single named color with its hex code."""

    name: str = Field(min_length=1, max_length=60)
    hex: str = Field(pattern=r"^#[0-9A-Fa-f]{6}$")


class SubmitColorsRequest(BaseModel):
    """Submit a school color correction. At least one of primary_color or secondary_colors is required."""

    school: str = Field(max_length=100)
    primary_color: ColorEntry | None = None
    secondary_colors: list[ColorEntry] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def _require_at_least_one(self) -> "SubmitColorsRequest":
        """Require at least one of primary_color or secondary_colors."""
        if self.primary_color is None and not self.secondary_colors:
            raise ValueError("At least one of primary_color or secondary_colors must be provided")
        return self


class SubmitLocationRequest(BaseModel):
    """Submit corrected GPS coordinates for a school."""

    school: str = Field(max_length=100)
    latitude: float = Field(ge=-90.0, le=90.0)
    longitude: float = Field(ge=-180.0, le=180.0)


# Shared by the public submission forms. ``page`` is the site path the report
# came from (for context); ``website`` is a honeypot: the form hides it from
# people, so anything in it means an automated submission.
_PagePath = Field(default=None, max_length=300, pattern=r"^$|^/[^\s]*$")
_Honeypot = Field(default=None, max_length=500)
# Cloudflare Turnstile's token (see backend/api/turnstile.py); checked, never stored.
_TurnstileToken = Field(default=None, max_length=2048)

FeedbackCategory = Literal["score", "odds", "other"]


class SubmitScoreRequest(BaseModel):
    """Submit a corrected game score."""

    school: str
    date: date_type
    points_for: int = Field(ge=0, le=200)
    points_against: int = Field(ge=0, le=200)
    note: str | None = Field(default=None, max_length=1000)
    page: str | None = _PagePath
    website: str | None = _Honeypot
    turnstile_token: str | None = _TurnstileToken


class SubmitPlayoffScoreRequest(BaseModel):
    """Report the final score of a playoff game the schedule doesn't have a score for yet.

    ``game`` is the bracket game's id from ``/bracket/matchups``; ``team_a``/``team_b`` are its
    side A and side B teams, and ``points_a``/``points_b`` their points.
    """

    season: int
    class_: int = Field(ge=1, le=7)
    game: str = Field(max_length=20)
    team_a: str = Field(max_length=100)
    team_b: str = Field(max_length=100)
    date: date_type
    points_a: int = Field(ge=0, le=200)
    points_b: int = Field(ge=0, le=200)
    note: str | None = Field(default=None, max_length=1000)
    page: str | None = _PagePath
    website: str | None = _Honeypot
    turnstile_token: str | None = _TurnstileToken


class SubmitDateRequest(BaseModel):
    """Report that a game is on the wrong date: the date it's shown on, and the right one."""

    school: str
    date: date_type
    new_date: date_type
    note: str | None = Field(default=None, max_length=1000)
    page: str | None = _PagePath
    website: str | None = _Honeypot
    turnstile_token: str | None = _TurnstileToken


class SubmitHelmetAssignmentRequest(BaseModel):
    """Submit or confirm which helmet design a school wore in a specific game."""

    school: str = Field(max_length=100)
    date: date_type
    helmet_design_id: int


class SubmitFeedbackRequest(BaseModel):
    """Submit feedback visible to moderators: a score report without a specific game, wrong odds or
    scenarios, or anything else (``category``), with an optional email for a reply."""

    subject: str = Field(min_length=1, max_length=200)
    message: str = Field(min_length=1, max_length=2000)  # the form's limit too (feedback.js MESSAGE_MAX)
    category: FeedbackCategory = "other"
    page: str | None = _PagePath
    email: str | None = Field(default=None, max_length=254, pattern=r"^$|^[^@\s]+@[^@\s]+\.[^@\s]+$")
    website: str | None = _Honeypot
    turnstile_token: str | None = _TurnstileToken


class ModerationDecisionRequest(BaseModel):
    """Optional body for a moderator approve/reject action. Approving a design from the uniform archive takes
    more: an ``archive_helmet_new`` the seasons it was worn (``years_worn``, required), the seasons it's the
    default (``primary_years``) and its finish; an ``archive_helmet_gone`` whether to keep it with our own copy of
    its drawings (``keep: true``) or remove it."""

    notes: str | None = None
    years_worn: list[YearsWornRangeInput] | None = None
    primary_years: list[YearsWornRangeInput] | None = None
    finish: str | None = Field(default=None, max_length=40)
    keep: bool | None = None


class SetFeatureFlagRequest(BaseModel):
    """Body for setting a feature flag: off (nobody), owner (only the owner), or on (everyone)."""

    state: Literal["off", "owner", "on"]


# ---------------------------------------------------------------------------
# Auth / Users
# ---------------------------------------------------------------------------


class PatchUserRequest(BaseModel):
    """Body for PATCH /users/me — all fields optional."""

    display_name: str | None = Field(default=None, min_length=1, max_length=100)
    phone: str | None = None
    hometown: str | None = None
    favorite_team: str | None = None


class SetUserRoleRequest(BaseModel):
    """Body for PATCH /users/{id}/role — owner cannot be assigned via API."""

    role: Literal["user", "moderator"]


class SetUserActiveRequest(BaseModel):
    """Body for PATCH /users/{id}/active."""

    is_active: bool
