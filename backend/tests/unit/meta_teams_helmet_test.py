"""Unit tests for the resolved helmet image on GET /teams and GET /teams/{team}."""

from backend.api.routers import meta


def _team_row(helmet_image: str | None, left: str | None = None, right: str | None = None) -> tuple:
    """A 20-column team row (see meta._row_to_team_model) with the given helmet image paths: the one to
    show, then the design's left and right views."""
    return (
        "Oxford", "Oxford", 2026, 7, 2,  # school, display_name, season, class, region
        "Oxford", "Chargers", "Blue", "Gold",  # city, mascot, primary_color, secondary_color
        "", "", "",  # logo_primary/secondary/tertiary
        None, None, None, None,  # latitude, longitude, zip, secondary_color_hex
        None,  # color_variants
        helmet_image, left, right,
    )  # fmt: skip


def test_helmet_path_becomes_full_url(monkeypatch):
    """A stored R2 path is assembled into a full URL, like logos are."""
    monkeypatch.setenv("IMAGE_BASE_URL", "https://images.unisdatabase.com")
    team = meta._row_to_team_model(_team_row("engine/helmets/4/right/aaaa1111/"))
    assert team.helmet_url == "https://images.unisdatabase.com/engine/helmets/4/right/aaaa1111/original.png"


def test_no_resolved_helmet_is_none():
    """A team without a helmet design covering the season gets helmet_url=None."""
    assert meta._row_to_team_model(_team_row(None)).helmet_url is None


def test_both_views_of_the_design_are_full_urls(monkeypatch):
    """The resolved design's left and right views, for a matchup's helmets facing each other; None when missing."""
    monkeypatch.setenv("IMAGE_BASE_URL", "https://images.unisdatabase.com")
    team = meta._row_to_team_model(
        _team_row(
            "engine/helmets/4/right/aaaa1111/", "engine/helmets/4/left/bbbb2222/", "engine/helmets/4/right/aaaa1111/"
        )
    )
    assert team.helmet_left_url == "https://images.unisdatabase.com/engine/helmets/4/left/bbbb2222/original.png"
    assert team.helmet_right_url == "https://images.unisdatabase.com/engine/helmets/4/right/aaaa1111/original.png"
    only_left = meta._row_to_team_model(_team_row("engine/helmets/4/left/bbbb2222/", "engine/helmets/4/left/bbbb2222/"))
    assert only_left.helmet_right_url is None


def test_resolved_helmet_join_matches_resolution_order():
    """The join resolves helmets in the documented order and prefers the right-side view."""
    join = meta._RESOLVED_HELMET_JOIN
    assert "ORDER BY helmet_primary_in_season(hd.primary_years, ss.season) DESC, hd.year_first_worn DESC" in join
    assert "helmet_covers_season(" in join
    assert "COALESCE(sh.image_right, sh.image_left)" in join
    assert "sh.image_left AS helmet_left, sh.image_right AS helmet_right" in join


def test_resolved_helmet_is_drawn_on_the_seasons_shell():
    """The design's drawings come from the shell that season shows (the year rule, else the nearest shell)."""
    join = meta._RESOLVED_HELMET_JOIN
    assert "LEFT JOIN helmet_design_shells sh" in join
    assert "sh.shell = helmet_shell_for_season(hd.id, ss.season)" in join
