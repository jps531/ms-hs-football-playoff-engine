"""Share cards: text helpers match the site, cards render, and the pipeline writes every file."""

import json
import xml.etree.ElementTree as ET
from datetime import date

from PIL import Image, ImageChops, ImageDraw

from backend.helpers.share_cards import (
    HEIGHT,
    ODDS_BG,
    WIDTH,
    _inter,
    bracket_description,
    bracket_favorites,
    bracket_odds_open,
    classes_settled,
    description,
    display_order,
    format_pct,
    meta_tags,
    odds_bucket,
    odds_left,
    odds_mode,
    page_status,
    position_labels,
    provenance,
    render_bracket_card,
    render_class_card,
    render_region_card,
    render_site_card,
    render_team_bracket_card,
    render_team_card,
    road_steps,
    seeds_settled,
    settled_seed,
    slugify,
    standing_positions,
    team_bracket_description,
    team_card_alt,
    team_description,
    team_road,
    team_status,
    wrap,
)
from backend.prefect.share_assets_pipeline import build_share_assets


def _team(name, p_playoffs, p1=0.0, weighted=True, region_wins=3, region_losses=1):
    """A team's standings entry with these odds (its Projected twins zero when not *weighted*)."""
    w = (lambda v: v) if weighted else (lambda v: 0.0)
    return {
        "school": name,
        "record": {
            "wins": 6,
            "losses": 2,
            "ties": 0,
            "region_wins": region_wins,
            "region_losses": region_losses,
            "region_ties": 0,
        },
        "odds": {
            "p1": p1,
            "p2": 0.0,
            "p3": 0.0,
            "p4": 0.0,
            "p_playoffs": p_playoffs,
            "p1_weighted": w(p1),
            "p2_weighted": 0.0,
            "p3_weighted": 0.0,
            "p4_weighted": 0.0,
            "p_playoffs_weighted": w(p_playoffs),
        },
    }


TEAMS = [_team("Raleigh", 1.0, 0.8), _team("Seminary", 0.94, 0.15), _team("Magee", 0.42), _team("Mize", 0.004)]
DATES = [
    {"date": "2026-10-01", "kind": "games", "week": 7, "description": "Week 7"},
    {"date": "2026-10-03", "kind": "games", "week": 7, "description": "Week 7"},
    {"date": "2026-10-09", "kind": "games", "week": 8, "description": "Week 8"},
    {"date": "2026-10-16", "kind": "games", "week": 9, "description": "Week 9"},
]


def test_percent_and_ramp_match_the_site():
    """Same text and color buckets as format.js: rounding half up, <1% / >99% edges, 79% stays out of the 80s."""
    assert [format_pct(p) for p in (0, 0.004, 0.005, 0.125, 0.995, 0.999, 1)] == [
        "0%",
        "<1%",
        "1%",
        "13%",
        ">99%",
        ">99%",
        "100%",
    ]
    assert [odds_bucket(p) for p in (0, 0.004, 0.2, 0.79, 0.8, 1)] == [1, 1, 2, 4, 5, 5]


def test_provenance_says_what_the_page_says():
    """Newest week the snapshot reaches; "Latest update" when it predates that week's last games."""
    assert provenance(date(2026, 10, 9), DATES, "projected", date(2026, 10, 14)) == "Through Week 8 · Oct 9 · Projected odds"
    assert (
        provenance(date(2026, 10, 2), DATES, "tossup", date(2026, 10, 14))
        == "Through Week 7 · Latest update Oct 2 · Toss-up odds"
    )
    # Games on or after today don't count yet.
    assert (
        provenance(date(2026, 10, 16), DATES, "projected", date(2026, 10, 16)) == "Through Week 8 · Oct 9 · Projected odds"
    )
    assert provenance(date(2026, 8, 20), [], "tossup", date(2026, 8, 21)) == "Updated Aug 20 · Toss-up odds"


def test_odds_mode_is_projected_only_when_weighted_odds_exist():
    """Cards say Projected only when the teams have Elo-weighted odds; otherwise Toss-up."""
    assert odds_mode(TEAMS) == "projected"
    assert odds_mode([_team("A", 0.5, weighted=False)]) == "tossup"


def test_description_keeps_the_headline_and_cuts_long_ones_at_a_word():
    """A short headline is the description as is; a long one is cut at a word, within 155 characters, with an ellipsis."""
    short = "Raleigh clinches the region with a win over Seminary."
    assert description(short) == short
    long = "Raleigh clinches the region with a win over Seminary, " * 5
    cut = description(long)
    assert len(cut) <= 155 and cut.endswith("…") and not cut.endswith(" …")
    assert long.startswith(cut[:-1])


def test_meta_tags_escape_and_carry_every_preview_tag():
    """The title, description and URLs are escaped, and every tag link previews read is there."""
    tags = meta_tags(
        'Region 6-3A "race" & more',
        "D'Iberville <wins>",
        "https://x/og.png?v=1&a=2",
        "https://x/standings/3a/6",
        image_alt="D'Iberville's \"card\"",
    )
    assert "<title>Region 6-3A &quot;race&quot; &amp; more</title>" in tags
    # The image's alt text, for both kinds of preview.
    assert '<meta property="og:image:alt" content="D&#x27;Iberville&#x27;s &quot;card&quot;">' in tags
    assert '<meta name="twitter:image:alt" content="D&#x27;Iberville&#x27;s &quot;card&quot;">' in tags
    assert 'content="D&#x27;Iberville &lt;wins&gt;"' in tags
    for tag in (
        'property="og:title"',
        'property="og:description"',
        'property="og:image"',
        'name="twitter:card"',
        'rel="canonical"',
    ):
        assert tag in tags
    assert "og.png?v=1&amp;a=2" in tags


def test_a_team_card_s_alt_names_the_playoff_rounds_only_when_the_card_shows_them():
    """The alt text says what's on the card: the round chances appear only with a playoff path."""
    t = _bracket_team("Raleigh", 0.4, 0.2, 0.12)
    t = {**t, "odds": {**t["odds"], "p1": 0.6, "p1_weighted": 0.6, "p2": 0.4, "p2_weighted": 0.4}}  # seed still open
    assert team_card_alt(t, 3, 6, "projected") == (
        "Raleigh, Region 6-3A: its records and its chances of each seed and of making the playoffs, and its"
        " chance of reaching each playoff round."
    )
    assert "playoff round" not in team_card_alt({**t, "bracket_odds": None}, 3, 6, "projected")


def test_card_alts_say_what_a_settled_card_shows():
    """Once the odds are gone from a card, its alt text doesn't describe them."""
    from backend.helpers.share_cards import class_card_alt, region_card_alt

    assert class_card_alt(3, settled=True) == (
        "Class 3A: each region's winner, with its region record and how its season ended."
    )
    assert region_card_alt(3, 6, settled=True) == (
        "Region 6-3A standings and seeds, with the teams' region and overall records."
    )
    road = [{"round": "Semifinals", "kind": "lost", "opponent": "Union", "score_for": 7, "score_against": 21}]
    semis = _seeded("Raleigh", 1, second_round=1, quarterfinals=1, semifinals=1)
    assert team_card_alt(semis, 3, 6, "tossup", road) == "Raleigh, Region 6-3A: its records and its playoff games."
    assert team_card_alt(_seeded("Mize", 0), 3, 6, "tossup") == "Mize, Region 6-3A: its records."
    running = _seeded("Raleigh", 1, second_round=1, quarterfinals=0.5)
    assert team_card_alt(running, 3, 6, "tossup") == (
        "Raleigh, Region 6-3A: its records and its chance of reaching each playoff round."
    )


def test_headline_wraps_to_at_most_three_lines():
    """A long headline wraps to three lines that fit the card, the last ending in an ellipsis; a short one stays one line."""
    draw = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    font = _inter(34, 600)
    lines = wrap(draw, "word " * 200, font, 1072, 3)
    assert len(lines) == 3 and lines[-1].endswith("…")
    assert all(draw.textlength(line, font=font) <= 1072 for line in lines)
    assert wrap(draw, "Short and sweet.", font, 1072, 3) == ["Short and sweet."]


def test_cards_render_at_link_preview_size():
    """Region, class and site cards render at the link-preview size, even with no headline or teams."""
    region = render_region_card(
        3, 6, {"headline": "Raleigh has it won.", "teams": TEAMS}, "Through Week 8 · Oct 9 · Projected", "projected"
    )
    eight = {"regions": [{"region": r, "teams": TEAMS} for r in range(1, 9)]}
    four = {"regions": [{"region": r, "teams": TEAMS} for r in range(1, 5)]}
    for img in (
        region,
        render_class_card(3, eight, "x", "projected"),
        render_class_card(7, four, "x", "tossup"),
        render_site_card(),
    ):
        assert img.size == (WIDTH, HEIGHT)
    # No headline, no teams: still a card, not a crash.
    assert render_region_card(3, 6, {"headline": None, "teams": []}, "x", "tossup").size == (WIDTH, HEIGHT)


def test_pipeline_writes_a_card_and_meta_file_for_every_region_and_class(tmp_path):
    """Built from the API's own responses; regions and classes without data are skipped."""
    api = {
        "/seasons": [{"season": 2026}, {"season": 2025}],
        "/standings/3?season=2026": {
            "as_of_date": "2026-10-09",
            "regions": [{"region": 6, "teams": TEAMS}, {"region": 7, "teams": TEAMS}],
        },
        "/seasons/2026/dates?class=3": {"dates": DATES},
        "/standings/3/6?season=2026": {
            "as_of_date": "2026-10-09",
            "headline": "Raleigh has the region won.",
            "teams": TEAMS,
        },
        "/standings/3/7?season=2026": {"as_of_date": "2026-10-09", "headline": None, "teams": TEAMS},
    }
    written = build_share_assets(api.get, tmp_path, "https://mshsfootball.com/", date(2026, 10, 14))
    assert written == {
        "regions": 2,
        "classes": 1,
        "teams": 8,
        "brackets": 0,
        "bracket_teams": 0,
        "past_brackets": 0,
        "past_pages": 0,
        "past_region_images": 0,  # no past season here
        "images_removed": 0,
        # the link previews: the site's, the class's, the 2 regions' and the 8 teams'
        "cards": 12,
        "cards_kept": 0,
        # each region's overview, scenarios (in pages, and on one image), and each of its 4 teams' season, in
        # each odds mode and theme
        "region_images": 56,
        "region_images_kept": 0,
        # no season's schools in /teams here, so no Regions pages (share_regions_test.py has those)
        "region_maps": 0,
        "region_map_images": 0,
        "region_map_images_kept": 0,
    }
    overview = tmp_path / "region" / "2026" / "3a-6-overview-projected-light.png"
    assert Image.open(overview).size == (2160, 2700)  # 1080x1350 (4:5) at 2x
    # These regions have no games left, so their scenarios image has nothing to show: no file, and the
    # index (for the page's share sheet) says so.
    variants = [f"{m}-{t}" for m in ("projected", "tossup") for t in ("dark", "light")]
    schools = [t["school"] for t in TEAMS]
    assert sorted(p.name for p in (tmp_path / "region" / "2026").glob("*.png")) == sorted(
        [f"3a-{r}-overview-{v}.png" for r in (6, 7) for v in variants]
        + [f"3a-{r}-team-{slugify(s)}-season-{v}.png" for r in (6, 7) for s in schools for v in variants]
    )
    team = tmp_path / "region" / "2026" / f"3a-6-team-{slugify(schools[0])}-season-tossup-dark.png"
    assert Image.open(team).size == (2160, 2700)
    assert json.loads((tmp_path / "region" / "2026" / "3a-6.json").read_text()) == {
        "overview": dict.fromkeys(variants, 1),
        "scenarios": dict.fromkeys(variants, 0),
        "scenarios-all": dict.fromkeys(variants, 0),  # nothing left to decide: neither has an image
        "teams": {s: {"season": dict.fromkeys(variants, 1)} for s in schools},
    }
    for name in ("site.png", "3.png", "3-6.png", "3-7.png"):
        assert Image.open(tmp_path / "og" / name).size == (WIDTH, HEIGHT)
    meta = (tmp_path / "meta" / "3-6.html").read_text()
    assert "<title>Region 6-3A playoff race — Mississippi High School Football</title>" in meta
    assert 'content="Raleigh has the region won."' in meta
    assert "https://mshsfootball.com/static/og/3-6.png?v=20261009" in meta
    assert 'href="https://mshsfootball.com/standings/3a/6"' in meta
    # A region without a headline still gets a specific description, not the site's.
    assert "Region 7-3A standings" in (tmp_path / "meta" / "3-7.html").read_text()
    assert "/standings/3a" in (tmp_path / "meta" / "3.html").read_text()
    # The sitemap lists each page's images: the class card; the region's card, its overview and its helmets.
    sitemap = ET.fromstring((tmp_path / "sitemap.xml").read_text())
    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9", "i": "http://www.google.com/schemas/sitemap-image/1.1"}
    images = {
        u.find("s:loc", ns).text.removeprefix("https://mshsfootball.com"): [i.text for i in u.findall("i:image/i:loc", ns)]
        for u in sitemap.findall("s:url", ns)
    }
    assert images["/standings/3a"] == ["https://mshsfootball.com/static/og/3.png"]
    assert images["/standings/3a/6"][:2] == [
        "https://mshsfootball.com/static/og/3-6.png",
        "https://mshsfootball.com/static/region/2026/3a-6-overview-projected-light.png",
    ]
    assert images["/"] == ["https://mshsfootball.com/static/og/site.png"]  # no champions yet
    assert not list(tmp_path.rglob(".*"))  # no temp files left behind
    # Run again with nothing changed: every card and image is kept, none drawn again.
    again = build_share_assets(api.get, tmp_path, "https://mshsfootball.com/", date(2026, 10, 14))
    assert (again["cards"], again["cards_kept"], again["region_images"]) == (0, 12, 0)


def test_card_order_and_tied_positions_match_the_standings_table():
    """Region record first, then odds; ties share a position (Region 6-3A on Oct 9, 2026)."""
    api_order = [
        _team("Magee", 1.0, 0.33, region_wins=2, region_losses=0),
        _team("Seminary", 0.997, 0.28, region_wins=1, region_losses=0),
        _team("Raleigh", 0.998, 0.39, region_wins=1, region_losses=0),
        _team("McLaurin", 0.39, 0.0, region_wins=0, region_losses=2),
        _team("Jefferson Davis County", 0.61, 0.0, region_wins=0, region_losses=2),
    ]
    ordered = display_order(api_order)
    assert [t["school"] for t in ordered] == ["Magee", "Raleigh", "Seminary", "Jefferson Davis County", "McLaurin"]
    assert standing_positions(ordered) == [1, 1, 1, 4, 4]
    assert position_labels(standing_positions(ordered)) == ["T-1", "T-1", "T-1", "T-4", "T-4"]
    assert position_labels([1, 2, 2, 4]) == ["1", "T-2", "T-2", "4"]  # a shared position reads as a tie, not a seed
    # A team that hasn't played sits with the .500 teams.
    fresh = [_team("A", 0.5, region_wins=1, region_losses=1), _team("B", 0.5, region_wins=0, region_losses=0)]
    assert standing_positions(display_order(fresh)) == [1, 1]


def _with_bracket(team, **reach):
    """A team entry with round-by-round reach odds (same in both modes)."""
    rounds = {"second_round": 0.0, "quarterfinals": 0.0, "semifinals": 0.0, "finals": 0.0, "champion": 0.0, **reach}
    return {**team, "bracket_odds": {**rounds, **{f"{k}_weighted": v for k, v in rounds.items()}}}


def test_slugs_match_the_site():
    """Same cases as routes.test.mjs, so a card's file matches the ?team= the app writes."""
    assert slugify("St. Martin") == "st-martin"
    assert slugify("D'Iberville") == "diberville"
    assert slugify("St. Andrew’s") == "st-andrews"
    assert slugify("St. Andrew's") == "st-andrews"
    assert slugify("H. W. Byers") == "h-w-byers"
    assert slugify("Jefferson Davis County") == "jefferson-davis-county"


def test_team_status_matches_the_page_badges():
    """A team card's status is the page's badge: clinched (with its seed when locked), eliminated, or none; then the playoff run."""
    locked = _team("Raleigh", 1.0, 1.0)
    assert team_status(locked, 3) == ("clinched", "Clinched #1")
    assert team_status({**_team("Magee", 0.4), "eliminated": True}, 3) == ("eliminated", "Eliminated")
    assert team_status({**_team("Seminary", 1.0, 0.5), "clinched": True}, 3) == ("clinched", "Clinched")
    assert team_status(_team("Mize", 0.5), 3) is None
    # Once the bracket is underway, the run takes over.
    assert team_status(_with_bracket(locked, second_round=1.0, quarterfinals=0.0), 3) == (
        "eliminated",
        "Lost in Second Round",
    )
    assert team_status(_with_bracket(locked, second_round=1.0, quarterfinals=1.0, semifinals=0.5), 3) == (
        "clinched",
        "Advanced to Quarterfinals",
    )
    champ = _with_bracket(locked, second_round=1, quarterfinals=1, semifinals=1, finals=1, champion=1)
    assert team_status(champ, 3) == ("champion", "State Champion")


def test_page_status_says_how_far_a_run_got_and_who_missed_the_playoffs():
    """The site's badges (components.js's teamStatuses): a finished run in neutral words, Missed Playoffs once region play is over."""
    locked = _team("Raleigh", 1.0, 1.0)
    assert page_status(_with_bracket(locked), 3) == ("ended", "Lost in First Round")
    assert page_status(_with_bracket(locked, second_round=1.0), 3) == ("ended", "Lost in Second Round")
    semis = _with_bracket(locked, second_round=1, quarterfinals=1, semifinals=1)
    assert page_status(semis, 3) == ("ended", "Semifinalist")
    final = _with_bracket(locked, second_round=1, quarterfinals=1, semifinals=1, finals=1)
    assert page_status(final, 3) == ("ended", "Runner-Up")
    champ = _with_bracket(locked, second_round=1, quarterfinals=1, semifinals=1, finals=1, champion=1)
    assert page_status(champ, 3) == ("champion", "State Champion")
    out = {**_team("Magee", 0.0), "eliminated": True}
    assert page_status(out, 3) == ("eliminated", "Eliminated")
    assert page_status(out, 3, complete=True) == ("eliminated", "Missed Playoffs")
    assert page_status(locked, 3, complete=True) == ("clinched", "Clinched #1")


def test_settled_seeds_match_the_page():
    """standings.js's settledSeed / seedsSettled: a seed once none of its odds can change, 0 for a sure miss."""
    second = {**_team("Seminary", 1.0), "odds": {**_team("Seminary", 1.0)["odds"], "p2": 1.0}}
    assert settled_seed(_team("Raleigh", 1.0, 1.0)) == 1
    assert settled_seed(second) == 2
    assert settled_seed(_team("Mize", 0.0)) == 0
    assert settled_seed(_team("Magee", 1.0, 0.5)) is None
    assert seeds_settled([_team("Raleigh", 1.0, 1.0), second, _team("Mize", 0.0)])
    assert not seeds_settled([_team("Raleigh", 1.0, 1.0), _team("Magee", 0.42)])
    assert not seeds_settled([])


def _seeded(name, seed, **reach):
    """A team sure of its seed (0: sure to miss the playoffs), with these bracket reach odds."""
    odds = {**_team(name, 1.0 if seed else 0.0)["odds"], **{f"p{k}": float(k == seed) for k in (1, 2, 3, 4)}}
    odds |= {f"{k}_weighted": v for k, v in odds.items() if not k.endswith("_weighted")}
    return _with_bracket({**_team(name, 1.0 if seed else 0.0), "odds": odds}, **reach)


def _colors(img):
    """Every color in *img*, as hex like ODDS_BG's."""
    return {"#{:02X}{:02X}{:02X}".format(*px) for px in img.getdata()}


def test_odds_are_left_while_seeds_or_bracket_odds_can_change():
    """standings.js's bracketOddsOpen, and whether a region's images still have odds to show (the page's switch)."""
    open_ = [_seeded("Raleigh", 1, second_round=1.0, quarterfinals=0.5), _seeded("Mize", 0)]
    over = [_seeded("Raleigh", 1, second_round=1.0, quarterfinals=0.0), _seeded("Mize", 0)]
    assert bracket_odds_open(open_, 3) and not bracket_odds_open(over, 3)
    assert odds_left(open_, 3)
    assert not odds_left(over, 3)
    assert odds_left([_team("Raleigh", 1.0, 0.5), _seeded("Mize", 0)], 3)  # a seed still open


def test_a_settled_regions_card_drops_its_odds_and_boxes_its_seeds():
    """No odds pills once every seed is settled (an odds-ramp green is a pill); the seeds boxed, as on the page."""
    settled = {"headline": None, "teams": [_seeded("Raleigh", 1), _seeded("Seminary", 2), _seeded("Mize", 0)]}
    racing = {"headline": None, "teams": TEAMS}
    assert ODDS_BG[5] in _colors(render_region_card(3, 6, racing, "x", "tossup"))
    card = render_region_card(3, 6, settled, "x", "tossup")
    assert ODDS_BG[5] not in _colors(card)
    assert ODDS_BG[1] in _colors(card)  # the seeds' boxes


def test_a_finished_runs_card_lists_its_games_and_a_champion_gets_the_trophy():
    """Once a team's run is over, its card lists its playoff games in place of odds that can't change."""
    road = [
        {"round": "Semifinals", "kind": "won", "opponent": "Union", "score_for": 21, "score_against": 7},
        {"round": "Championship Game", "kind": "won", "opponent": "Magee", "score_for": 14, "score_against": 10},
    ]
    assert road_steps(road) == [
        ("Semifinals", "Beat Union 21–7"),
        ("Championship Game", "Beat Magee 14–10"),
        ("", "Won the state championship"),
    ]
    champ = _seeded("Raleigh", 1, second_round=1, quarterfinals=1, semifinals=1, finals=1, champion=1)
    card = render_team_card(3, 6, champ, "x", "tossup", road=road)
    assert ODDS_BG[5] not in _colors(card)  # no odds pills
    assert "#D9A520" in _colors(card)  # the trophy's gold
    lost = [{**road[0], "kind": "lost"}]
    semis = _seeded("Raleigh", 1, second_round=1, quarterfinals=1, semifinals=1)
    assert "#D9A520" not in _colors(render_team_card(3, 6, semis, "x", "tossup", road=lost))


def test_a_settled_class_card_names_each_regions_winner_without_odds():
    """Once every region's seeds are settled (the class page drops its odds), no odds pills: each region's
    winner and how its season ended."""
    settled = [_seeded("Raleigh", 1), _seeded("Seminary", 2), _seeded("Mize", 0)]
    for n in (4, 8):
        payload = {"regions": [{"region": r, "teams": settled} for r in range(1, n + 1)]}
        assert classes_settled(payload)
        assert ODDS_BG[5] not in _colors(render_class_card(3, payload, "x", "tossup"))
    racing = {"regions": [{"region": 1, "teams": settled}, {"region": 2, "teams": TEAMS}]}
    assert not classes_settled(racing)
    assert ODDS_BG[5] in _colors(render_class_card(3, racing, "x", "tossup"))
    assert not classes_settled({"regions": []})


def test_settled_classes_and_played_finals_name_no_odds_mode(tmp_path):
    """The class page's copy and card, and the bracket's, stop naming an odds mode when the page does: once
    every region's seeds are settled, and once the championship game is played."""
    settled = [_seeded("Raleigh", 1, champion=1.0), _seeded("Union", 2), _seeded("Mize", 0)]

    def build(teams, final):
        api = {
            "/seasons": [{"season": 2026}],
            "/standings/3?season=2026": {"as_of_date": "2026-10-09", "regions": [{"region": 6, "teams": teams}]},
            "/seasons/2026/dates?class=3": {"dates": DATES},
            "/standings/3/6?season=2026": {"as_of_date": "2026-10-09", "headline": None, "teams": teams},
            "/bracket/matchups?season=2026&class=3": {"games": GAMES},
        }
        if final:
            result = {
                "winner": {"school": "Raleigh"},
                "loser": {"school": "Union"},
                "winner_score": 21,
                "loser_score": 7,
            }
            api["/bracket?season=2026&class=3"] = {"bracket_layout": {"championship": {"result": result}}}
        out = tmp_path / f"{len(teams)}-{final}"
        build_share_assets(api.get, out, "https://mshsfootball.com", date(2026, 10, 14))
        bracket = out / "body" / "bracket-3.html"
        return (out / "body" / "3.html").read_text(), bracket.read_text() if bracket.exists() else ""

    class_page, bracket_page = build(settled, final=True)
    assert "Projected" not in class_page and "Projected" not in bracket_page
    class_page, bracket_page = build(settled, final=False)
    assert "Projected" not in class_page and "Projected" in bracket_page  # the bracket's odds still open
    class_page, _ = build(TEAMS, final=False)  # seeds still open
    assert "Projected" in class_page


def test_team_description_states_its_numbers():
    """A team's description gives its record, the odds mode, and the odds that apply (no "0% to win the region"; none once it's out)."""
    racing = _with_bracket(_team("Raleigh", 0.997, 0.39), second_round=0.6, champion=0.04)
    assert team_description(racing, 3, 6, "projected") == (
        "Raleigh (6–2, 3–1 in Region 6-3A), Projected odds: 39% to win the region, >99% to make the playoffs, 4% to win the state championship."
    )
    locked = _with_bracket(_team("Raleigh", 1.0, 1.0), second_round=0.8, champion=0.06)
    assert (
        team_description(locked, 3, 6, "projected")
        == "Raleigh (6–2, 3–1 in Region 6-3A), Projected odds: locked in as the #1 seed, 6% to win the state championship."
    )
    # Can't win the region: it doesn't lead with "0% to win the region".
    chasing = _team("Magee", 0.28, 0.0)
    assert (
        team_description(chasing, 3, 6, "projected")
        == "Magee (6–2, 3–1 in Region 6-3A), Projected odds: 28% to make the playoffs."
    )
    # The mode comes up front, so trimming a long line to the preview limit can't drop it.
    assert team_description(chasing, 3, 6, "tossup").startswith("Magee (6–2, 3–1 in Region 6-3A), Toss-up odds: ")
    out = {**_team("Mize", 0.0), "eliminated": True}  # facts only: no odds mode named
    assert team_description(out, 3, 6, "projected") == "Mize (6–2, 3–1 in Region 6-3A): out of the playoff race."


def test_team_card_renders_with_and_without_a_playoff_path():
    """A team card renders at preview size for both bracket shapes and with a long school name."""
    team = _with_bracket(_team("Jefferson Davis County Attendance Center", 0.6, 0.1), second_round=0.3, champion=0.01)
    for clazz in (3, 6):  # 5A-7A have no second round
        assert render_team_card(clazz, 6, team, "Through Week 8 · Oct 9 · Projected", "projected").size == (
            WIDTH,
            HEIGHT,
        )
    assert render_team_card(3, 6, _team("Mize", 0.5), "x", "tossup").size == (WIDTH, HEIGHT)


def test_team_files_for_teams_no_longer_in_a_region_are_removed(tmp_path):
    """Writing a region's team files removes one for a team no longer there and writes each current team's card and tags."""
    api = {
        "/seasons": [{"season": 2026}],
        "/standings/3?season=2026": {"as_of_date": "2026-10-09", "regions": [{"region": 6, "teams": TEAMS}]},
        "/seasons/2026/dates?class=3": {"dates": DATES},
        "/standings/3/6?season=2026": {"as_of_date": "2026-10-09", "headline": "Raleigh leads.", "teams": TEAMS},
    }
    (tmp_path / "meta" / "3-6").mkdir(parents=True)
    (tmp_path / "meta" / "3-6" / "moved-away.html").write_text("old")
    assert build_share_assets(api.get, tmp_path, "https://mshsfootball.com", date(2026, 10, 14))["teams"] == 4
    assert sorted(p.name for p in (tmp_path / "meta" / "3-6").iterdir()) == [
        "magee.html",
        "mize.html",
        "raleigh.html",
        "seminary.html",
    ]
    meta = (tmp_path / "meta" / "3-6" / "raleigh.html").read_text()
    assert "<title>Raleigh in the Region 6-3A playoff race — Mississippi High School Football</title>" in meta
    assert "https://mshsfootball.com/static/og/3-6/raleigh.png?v=20261009" in meta
    assert 'href="https://mshsfootball.com/standings/3a/6?team=raleigh"' in meta
    assert Image.open(tmp_path / "og" / "3-6" / "raleigh.png").size == (WIDTH, HEIGHT)


def _occ(team, p, locked=False):
    """A bracket side's occupant: *team*, its chance of being there, and whether it's locked in."""
    return {"team": team, "p_reach": p, "p_reach_weighted": None, "is_locked": locked}


def _mu(a, b, p, host_a):
    """A bracket matchup: *a* vs *b*, its chance, and *a*'s chance of hosting."""
    return {
        "team_a": a,
        "team_b": b,
        "p_matchup": p,
        "p_matchup_weighted": None,
        "p_host_a": host_a,
        "p_host_a_weighted": None,
    }


GAMES = [
    # First round: Raleigh is the 1 seed or the 2 seed, in two different games.
    {
        "id": "S-0-0",
        "round": "First Round",
        "side_a": {"occupants": [_occ("Raleigh", 0.6), _occ("Magee", 0.4)]},
        "side_b": {"occupants": [_occ("Tylertown", 1.0, True)]},
        "matchups": [_mu("Raleigh", "Tylertown", 0.6, 1.0), _mu("Magee", "Tylertown", 0.4, 1.0)],
    },
    {
        "id": "S-0-1",
        "round": "First Round",
        "side_a": {"occupants": [_occ("Union", 1.0, True)]},
        "side_b": {"occupants": [_occ("Raleigh", 0.4), _occ("Magee", 0.6)]},
        "matchups": [_mu("Union", "Raleigh", 0.4, 1.0), _mu("Union", "Magee", 0.6, 1.0)],
    },
    {
        "id": "S-1-0",
        "round": "Second Round",
        "side_a": {"occupants": [_occ("Raleigh", 0.5), _occ("Tylertown", 0.5)]},
        "side_b": {"occupants": [_occ("Union", 0.7), _occ("Magee", 0.3)]},
        "matchups": [
            _mu("Raleigh", "Union", 0.35, 0.6),
            _mu("Raleigh", "Magee", 0.15, 0.6),
            _mu("Tylertown", "Union", 0.35, 0.5),
        ],
    },
    {
        "id": "final",
        "round": "Championship Game",
        "side_a": {"occupants": [_occ("Raleigh", 0.1)]},
        "side_b": {"occupants": [_occ("Pisgah", 0.2)]},
        "matchups": [],
    },
]


def test_team_road_adds_both_sides_and_finds_the_likeliest_opponent():
    """Raleigh can be in either first-round game; the road sums them and names the likeliest opponent overall."""
    road = team_road(GAMES, "Raleigh", "tossup")
    assert [s["round"] for s in road] == ["First Round", "Second Round", "Championship Game"]
    first, second, final = road
    assert first["reach"] == 1.0
    assert (first["opponent"], first["hosts"]) == ("Tylertown", "team")  # 0.6 vs Tylertown beats 0.4 at Union
    assert abs(first["p_if_there"] - 0.6) < 1e-9
    assert (second["opponent"], second["hosts"]) == ("Union", "split")
    assert abs(second["p_if_there"] - 0.7) < 1e-9 and abs(second["p_team_hosts"] - 0.6) < 1e-9
    assert final["opponent"] is None  # every pairing under the listing floor
    union = team_road(GAMES, "Union", "tossup")[0]
    assert (union["opponent"], union["hosts"]) == ("Magee", "team")
    assert team_road(GAMES, "Nobody", "tossup") == []


def test_team_bracket_description_names_the_road():
    """A team's bracket description names its likeliest opponent in each round and its title chance."""
    road = team_road(GAMES, "Raleigh", "tossup")
    assert team_bracket_description("Raleigh", road, 0.04, "tossup") == (
        "Raleigh’s likeliest opponents (Toss-up): First Round vs Tylertown, Second Round vs Union; 4% to win the state championship."
    )


# Raleigh won its first-round game (S-0-0) over Tylertown, 28-14; Union and Magee haven't played.
PLAYED = {"S-0-0": {"winner": "Raleigh", "loser": "Tylertown", "winner_score": 28, "loser_score": 14}}


def test_team_road_shows_a_played_round_as_its_result():
    """A round the team played is its result (opponent and score from its side), not its odds."""
    first = team_road(GAMES, "Raleigh", "tossup", PLAYED)[0]
    assert first["played"] == {"won": True, "opponent": "Tylertown", "score_for": 28, "score_against": 14}
    lost = team_road(GAMES, "Tylertown", "tossup", PLAYED)[0]
    assert lost["played"] == {"won": False, "opponent": "Raleigh", "score_for": 14, "score_against": 28}
    assert team_road(GAMES, "Union", "tossup", PLAYED)[0]["played"] is None


def test_a_set_game_is_next_not_likeliest():
    """Both teams in it and not yet played: the game is set."""
    games = [
        {
            **GAMES[0],
            "side_a": {"occupants": [_occ("Raleigh", 1.0, True)]},
            "matchups": [_mu("Raleigh", "Tylertown", 1.0, 1.0)],
        }
    ]
    step = team_road(games, "Raleigh", "tossup")[0]
    assert step["set"] is True
    assert team_bracket_description("Raleigh", [step], 0.04, "tossup") == (
        "Raleigh’s next game: First Round vs Tylertown; 4% to win the state championship."
    )
    assert team_road(GAMES, "Raleigh", "tossup")[0]["set"] is False


def test_team_bracket_description_tells_the_rounds_played_and_not_the_title_odds_once_out():
    """Results first, then the likeliest opponents; a team that's lost has no title chance to tell."""
    road = team_road(GAMES, "Raleigh", "tossup", PLAYED)
    assert team_bracket_description("Raleigh", road, 0.04, "tossup") == (
        "Raleigh beat Tylertown 28–14 in the First Round; likeliest opponent (Toss-up): Second Round vs Union; 4% to win the state championship."
    )
    lost = team_road(GAMES, "Tylertown", "tossup", PLAYED)
    assert (
        team_bracket_description("Tylertown", lost, 0.0, "tossup")
        == "Tylertown lost to Raleigh 14–28 in the First Round."
    )


def _bracket_team(name, semis, final, champ, playoffs=1.0):
    """A team with these semifinal, final and championship odds (both modes)."""
    t = _team(name, playoffs)
    odds = {"second_round": 0.8, "quarterfinals": 0.5, "semifinals": semis, "finals": final, "champion": champ}
    return {**t, "bracket_odds": {**odds, **{f"{k}_weighted": v for k, v in odds.items()}}}


def test_bracket_favorites_and_description():
    """The bracket's favorites are the likeliest champions (ties broken by the final, then the semifinal); the description follows the season to its champion."""
    teams = [
        _bracket_team("Magee", 0.3, 0.15, 0.05),
        _bracket_team("Raleigh", 0.4, 0.2, 0.12),
        _bracket_team("Out", 0.0, 0.0, 0.0, playoffs=0.0),
        _bracket_team("Seminary", 0.3, 0.16, 0.05),
    ]
    favorites = bracket_favorites(teams, "projected")
    assert [t["school"] for t in favorites] == ["Raleigh", "Seminary", "Magee"]  # ties broken by the final, then semis
    assert bracket_description(3, favorites, "projected") == (
        "Projected odds: Raleigh leads the Class 3A bracket at 12% to win the state championship, ahead of Seminary (5%) and Magee (5%)."
    )
    champ = [_bracket_team("Raleigh", 1.0, 1.0, 1.0)]
    assert bracket_description(3, champ, "projected") == "Raleigh won the Class 3A state championship."
    assert bracket_description(3, [], "projected") == "Who might play whom in the Class 3A playoffs, and where."


def test_bracket_cards_render():
    """The class bracket card and a team's bracket card render at preview size."""
    teams = [_bracket_team(n, 0.3, 0.15, 0.05) for n in ("Raleigh", "Magee", "Seminary Attendance Center Long Name")]
    regions = {t["school"]: 6 for t in teams}
    assert render_bracket_card(3, teams, regions, "x", "projected").size == (WIDTH, HEIGHT)
    road = team_road(GAMES, "Raleigh", "tossup")
    assert render_team_bracket_card(3, 6, teams[0], road, "x", "tossup").size == (WIDTH, HEIGHT)
    played = team_road(GAMES, "Raleigh", "tossup", PLAYED)  # a result above the rounds to come
    assert render_team_bracket_card(3, 6, teams[0], played, "x", "tossup").size == (WIDTH, HEIGHT)
    out = team_road(GAMES, "Tylertown", "tossup", PLAYED)  # results only
    assert render_team_bracket_card(3, 6, teams[1], out, "x", "tossup").size == (WIDTH, HEIGHT)


def test_pipeline_writes_bracket_cards_for_teams_with_a_road(tmp_path):
    """The pipeline writes a bracket card and tags for each team with a road, removes stale ones, and writes the bracket page."""
    teams = [_bracket_team("Raleigh", 0.4, 0.2, 0.12), _bracket_team("Union", 0.3, 0.1, 0.05)]
    api = {
        "/seasons": [{"season": 2026}],
        "/standings/3?season=2026": {"as_of_date": "2026-10-09", "regions": [{"region": 6, "teams": teams}]},
        "/seasons/2026/dates?class=3": {"dates": DATES},
        "/standings/3/6?season=2026": {"as_of_date": "2026-10-09", "headline": "Raleigh leads.", "teams": teams},
        "/bracket/matchups?season=2026&class=3": {"games": GAMES},
        "/championships?season=2026&class=3": [
            {"season": 2026, "class_": 3, "location": {"name": "Davis Wade Stadium", "city": "Starkville, MS"}}
        ],
    }
    (tmp_path / "og" / "bracket-3").mkdir(parents=True)
    (tmp_path / "og" / "bracket-3" / "gone.png").write_bytes(b"old")
    (tmp_path / "bracket" / "2026").mkdir(parents=True)
    (tmp_path / "bracket" / "2026" / "3a-all-odds.png").write_bytes(b"named before themes")
    (tmp_path / "og" / "bracket-3.png").write_bytes(b"named before it carried the season")
    written = build_share_assets(api.get, tmp_path, "https://mshsfootball.com", date(2026, 10, 14))
    assert (written["brackets"], written["bracket_teams"]) == (1, 2)
    assert sorted(p.name for p in (tmp_path / "og" / "bracket-3").iterdir()) == ["raleigh.png", "union.png"]
    meta = (tmp_path / "meta" / "bracket-3" / "raleigh.html").read_text()
    assert "Raleigh’s path in the Class 3A bracket" in meta
    assert 'href="https://mshsfootball.com/brackets/3a?team=raleigh"' in meta
    assert "https://mshsfootball.com/static/og/bracket-3/raleigh.png?v=20261009" in meta
    page = (tmp_path / "body" / "bracket-3.html").read_text()  # the bracket page itself, readable without JavaScript
    assert '<h1 class="title">Class 3A Bracket</h1>' in page and 'class="tslot"' in page
    assert '<p class="tfinal__venue">Davis Wade Stadium • Starkville</p>' in page  # where the final is played
    assert '"@type":"BreadcrumbList"' in (tmp_path / "meta" / "bracket-3.html").read_text()
    assert "Raleigh leads the Class 3A bracket" in (tmp_path / "meta" / "bracket-3.html").read_text()
    # The link preview: a picture of the whole bracket, named for its season, under both names: the
    # page's (/brackets/3a) and the season's (/brackets/3a/2026), the same page while it's the current season.
    assert not (tmp_path / "og" / "bracket-3.png").exists()
    assert Image.open(tmp_path / "og" / "bracket-2026-3.png").size == (WIDTH, HEIGHT)
    card = "https://mshsfootball.com/static/og/bracket-2026-3.png?v=20261009"
    assert card in (tmp_path / "meta" / "bracket-3.html").read_text()
    season_meta = (tmp_path / "meta" / "bracket-2026-3.html").read_text()
    assert card in season_meta and "<title>2026 Class 3A playoff bracket — " in season_meta
    assert '<link rel="canonical" href="https://mshsfootball.com/brackets/3a">' in season_meta
    assert (tmp_path / "body" / "bracket-2026-3.html").read_text() == page
    # The class and region pages too: /standings/3a/2026 and /standings/3a/6/2026 are the plain pages.
    for name in ("3", "3-6"):
        for kind in ("meta", "body"):
            assert (tmp_path / kind / f"2026-{name}.html").read_text() == (tmp_path / kind / f"{name}.html").read_text()
    # The bracket's image to share: the whole bracket, blank; no Projected one without Projected odds. The
    # sitemap lists it with the bracket page.
    images = sorted(p.name for p in (tmp_path / "bracket" / "2026").iterdir())
    assert images == [f"3a-all-blank-{t}.png" for t in ("dark", "light")]
    sitemap = (tmp_path / "sitemap.xml").read_text()
    assert (
        "<loc>https://mshsfootball.com/brackets/3a</loc><lastmod>2026-10-09</lastmod><image:image>"
        "<image:loc>https://mshsfootball.com/static/bracket/2026/3a-all-blank-light.png</image:loc></image:image>"
    ) in sitemap


def test_past_seasons_get_their_final_bracket_images_once(tmp_path, monkeypatch):
    """A past season's bracket is drawn as of its last week of games, blank (results), and not again next run
    unless the drawing code has changed."""
    import backend.prefect.share_assets_pipeline as pipeline

    teams = [_bracket_team("Raleigh", 0.4, 0.2, 0.12), _bracket_team("Union", 0.3, 0.1, 0.05)]
    calls: list[str] = []
    api = {
        "/seasons": [{"season": 2026}, {"season": 2025}],
        "/standings/3?season=2026": {"as_of_date": "2026-10-09", "regions": [{"region": 6, "teams": teams}]},
        "/seasons/2026/dates?class=3": {"dates": DATES},
        "/standings/3/6?season=2026": {"as_of_date": "2026-10-09", "headline": None, "teams": teams},
        "/seasons/2025/dates?class=3": {
            "dates": [{"date": "2025-12-05", "kind": "games", "week": 15, "description": "Championship Game"}]
        },
        # Its last game day was Friday, Dec 5: the bracket as of that week's Sunday, Dec 7.
        "/bracket/matchups?season=2025&class=3&date=2025-12-07": {"as_of_date": "2025-12-07", "games": GAMES},
        # Its pages, as it finished (_write_past_season).
        "/standings/3?season=2025": {"as_of_date": "2025-12-07", "regions": [{"region": 6, "teams": teams}]},
        "/standings/3/6?season=2025": {"as_of_date": "2025-12-07", "headline": "Raleigh won the region.", "teams": teams},
        "/bracket/matchups?season=2025&class=3": {"as_of_date": "2025-12-07", "games": GAMES},
    }

    def fetch(path):
        calls.append(path)
        return api.get(path)

    assert build_share_assets(fetch, tmp_path, "https://mshsfootball.com", date(2026, 10, 14))["past_brackets"] == 1
    assert sorted(p.name for p in (tmp_path / "bracket" / "2025").iterdir()) == [
        f"3a-all-blank-{t}.png" for t in ("dark", "light")
    ]
    # Its link preview, and its page at its own address, /brackets/3a/2025.
    assert Image.open(tmp_path / "og" / "bracket-2025-3.png").size == (WIDTH, HEIGHT)
    meta = (tmp_path / "meta" / "bracket-2025-3.html").read_text()
    assert "<title>2025 Class 3A playoff bracket — " in meta
    assert "https://mshsfootball.com/static/og/bracket-2025-3.png?v=20251207" in meta
    assert '<link rel="canonical" href="https://mshsfootball.com/brackets/3a/2025">' in meta
    assert '<meta name="description" content="The 2025 Class 3A playoff bracket.">' in meta  # no final result here
    assert '"item":"https://mshsfootball.com/standings/3a/2025"' in meta  # its breadcrumbs stay in the season
    body = (tmp_path / "body" / "bracket-2025-3.html").read_text()
    assert 'class="tslot"' in body and "2025 season" in body
    assert 'href="/standings/3a/2025"' in body and 'href="/standings/3a"' not in body
    # Its class and region pages.
    region = (tmp_path / "meta" / "2025-3-6.html").read_text()
    assert "<title>2025 Region 6-3A playoff race — " in region and "Raleigh won the region." in region
    assert '<link rel="canonical" href="https://mshsfootball.com/standings/3a/6/2025">' in region
    region_page = (tmp_path / "body" / "2025-3-6.html").read_text()
    assert 'href="/standings/3a/6/2025?team=raleigh"' in region_page
    assert "<title>2025 Class 3A playoff races — " in (tmp_path / "meta" / "2025-3.html").read_text()
    assert 'href="/standings/3a/6/2025"' in (tmp_path / "body" / "2025-3.html").read_text()
    sitemap = (tmp_path / "sitemap.xml").read_text()
    for page in ("standings/3a/2025", "standings/3a/6/2025", "brackets/3a/2025"):
        assert f"<loc>https://mshsfootball.com/{page}</loc><lastmod>2025-12-07</lastmod>" in sitemap, page
    assert "<image:loc>https://mshsfootball.com/static/bracket/2025/3a-all-blank-light.png</image:loc>" in sitemap
    calls.clear()
    assert build_share_assets(fetch, tmp_path, "https://mshsfootball.com", date(2026, 10, 14))["past_brackets"] == 0
    # Already drawn: its bracket isn't fetched again (as of a date). The season's region pages still are,
    # for their pages and images (_write_past_season), drawn only when they change.
    assert not [c for c in calls if "season=2025" in c and "&date=" in c]
    assert len(list((tmp_path / "bracket" / "2025").iterdir())) == 2  # not drawn this run, and not swept
    # Once the drawing code changes, it's drawn again (and then kept again).
    monkeypatch.setattr(pipeline, "code_fingerprint", lambda module: "new drawing code")
    assert build_share_assets(fetch, tmp_path, "https://mshsfootball.com", date(2026, 10, 14))["past_brackets"] == 1
    assert build_share_assets(fetch, tmp_path, "https://mshsfootball.com", date(2026, 10, 14))["past_brackets"] == 0


def test_a_past_season_gets_its_final_region_and_team_images(tmp_path):
    """Each past season's region pages, as they finished, have their images and index, like this season's
    latest; a second run draws none of them again."""
    final = {"as_of_date": "2025-12-07", "headline": None, "teams": TEAMS}
    api = {
        "/seasons": [{"season": 2026}, {"season": 2025}],
        "/standings/3?season=2025": {"as_of_date": "2025-12-07", "regions": [{"region": 6, "teams": TEAMS}]},
        "/seasons/2025/dates?class=3": {"dates": DATES},
        "/standings/3/6?season=2025": final,
    }
    written = build_share_assets(api.get, tmp_path, "https://mshsfootball.com", date(2026, 10, 14))
    # The overview and scenarios (in pages, and on one image), and 4 teams' seasons, in light and dark: one
    # odds mode, since a finished season's two show the same numbers (Projected, as these teams have
    # Projected odds).
    assert written["past_region_images"] == 14
    folder = tmp_path / "region" / "2025"
    assert (folder / "3a-6-overview-projected-light.png").exists()
    assert (folder / f"3a-6-team-{slugify(TEAMS[0]['school'])}-season-projected-dark.png").exists()
    assert not list(folder.glob("*-tossup-*.png"))
    index = json.loads((folder / "3a-6.json").read_text())
    assert (
        index["overview"] == {"projected-dark": 1, "projected-light": 1} and index["scenarios"]["projected-light"] == 0
    )
    again = build_share_assets(api.get, tmp_path, "https://mshsfootball.com", date(2026, 10, 14))
    assert (again["region_images"], again["images_removed"]) == (0, 0)


def test_images_nothing_makes_any_more_are_swept(tmp_path):
    """A season the site no longer has, a region gone in a realignment, a team's card from a region it left:
    removed, with their manifest entries; this run's images and the past brackets' stay."""
    from backend.helpers.image_jobs import MANIFEST

    api = {
        "/seasons": [{"season": 2026}],
        "/standings/3?season=2026": {"as_of_date": "2026-10-09", "regions": [{"region": 6, "teams": TEAMS}]},
        "/seasons/2026/dates?class=3": {"dates": DATES},
        "/standings/3/6?season=2026": {"as_of_date": "2026-10-09", "headline": None, "teams": TEAMS},
    }
    build_share_assets(api.get, tmp_path, "https://mshsfootball.com", date(2026, 10, 14))
    stale = [
        "region/2024/3a-6-overview-tossup-light.png",
        "og/3-9.png",
        "og/3-9/raleigh.png",
        "bracket/2023/3a-all-blank-light.png",
    ]
    for rel in stale:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(b"png")
    manifest = json.loads((tmp_path / MANIFEST).read_text())
    manifest["og/3-9.png"] = {"fp": "x", "files": ["og/3-9.png"]}
    (tmp_path / MANIFEST).write_text(json.dumps(manifest))
    written = build_share_assets(api.get, tmp_path, "https://mshsfootball.com", date(2026, 10, 14))
    assert written["images_removed"] == 4
    assert not any((tmp_path / rel).exists() for rel in stale)
    assert not (tmp_path / "region" / "2024").exists() and not (tmp_path / "og" / "3-9").exists()
    assert "og/3-9.png" not in json.loads((tmp_path / MANIFEST).read_text())
    assert (tmp_path / "og" / "3-6.png").exists() and (tmp_path / "region" / "2026" / "3a-6.json").exists()


def test_titles_fall_back_to_inter_bold_without_the_nippo_file(tmp_path, monkeypatch, caplog):
    """Nippo isn't in the repository (its license), so without the file the cards still draw, in Inter Bold."""
    import backend.helpers.share_cards as sc

    monkeypatch.setattr(sc, "NIPPO", tmp_path / "Nippo-Bold.otf")
    sc._nippo.cache_clear()
    try:
        font = sc._nippo(30)
        assert font.getname()[0] == "Inter" and "Nippo-Bold.otf not found" in caplog.text
        assert render_site_card().size == (WIDTH, HEIGHT)
    finally:
        sc._nippo.cache_clear()


def test_team_road_names_a_host_only_when_hosting_is_certain():
    """A 99.99% chance of hosting is a split with its chance, not "at home"; only a certainty is "team"."""
    near = [{**GAMES[0], "matchups": [_mu("Raleigh", "Tylertown", 0.6, 0.9999), _mu("Magee", "Tylertown", 0.4, 1.0)]}]
    first = team_road(near, "Raleigh", "tossup")[0]
    assert first["hosts"] == "split" and abs(first["p_team_hosts"] - 0.9999) < 1e-12
    away = [{**GAMES[0], "matchups": [_mu("Raleigh", "Tylertown", 0.6, 0.0001), _mu("Magee", "Tylertown", 0.4, 1.0)]}]
    assert team_road(away, "Raleigh", "tossup")[0]["hosts"] == "split"
    assert team_road(GAMES, "Raleigh", "tossup")[0]["hosts"] == "team"  # p_host_a exactly 1


def test_a_past_seasons_bracket_says_who_won_it():
    from backend.helpers.share_cards import bracket_title, past_bracket_description

    assert past_bracket_description(3, 2025, {"final": {"winner": "Raleigh"}}) == (
        "Raleigh won the 2025 Class 3A state championship."
    )
    assert past_bracket_description(3, 2025, {}) == "The 2025 Class 3A playoff bracket."
    assert bracket_title(3, 2025) == "2025 Class 3A playoff bracket — Mississippi High School Football"
    assert bracket_title(3) == "Class 3A playoff bracket — Mississippi High School Football"


def test_the_footer_says_which_odds_in_full():
    """A stamp's mode reads as the odds it is; one without odds is left as it is."""
    from backend.helpers.share_cards import stamp_line

    assert stamp_line("Through Week 8 · Oct 16 · Projected") == "Through Week 8 · Oct 16 · Projected odds"
    assert stamp_line("2026 season · Through Week 8 · Toss-up") == "2026 season · Through Week 8 · Toss-up odds"
    assert stamp_line("2025 season · Final") == "2025 season · Final"


def test_letter_spacing_keeps_the_fonts_kerning():
    """A letter-spaced label is as wide as the line itself (its pairs kerned) plus the spacing between letters."""
    from backend.helpers.share_cards import _tracked_width, smooth_draw

    draw = smooth_draw(Image.new("RGB", (10, 10)))
    font = _inter(30, 600)
    assert _tracked_width(draw, "QUARTERFINALS", font, 2) == draw.textlength("QUARTERFINALS", font=font) + 2 * 12


def test_text_is_measured_as_it_is_drawn():
    """Drawn at four times its size and scaled down, text measures the font's own width, near what Pillow
    measures at size; and it lands where it's put."""
    from backend.helpers.share_cards import smooth_draw

    img = Image.new("RGB", (400, 60), "white")
    draw = smooth_draw(img)
    font = _inter(30, 600)
    assert abs(draw.textlength("Kosciusko", font=font) - ImageDraw.Draw(img).textlength("Kosciusko", font=font)) < 3
    draw.text((20, 40), "Kosciusko", font=font, fill="#000000", anchor="ls")
    left, top, right, bottom = img.convert("L").point(lambda v: 255 - v).getbbox()
    assert 19 <= left <= 23 and 140 <= right - left <= 160 and bottom <= 41


def test_every_card_ends_in_the_sites_footer():
    """The footer's lockup sits along the bottom, the content above where it says the footer starts."""
    from backend.helpers.share_cards import brand_footer

    img = Image.new("RGB", (WIDTH, HEIGHT), "#161616")
    top = brand_footer(img, "dark", 52, "Through Week 8 · Oct 16 · Projected", 21, 19, "#A4A3A4")
    assert HEIGHT - 120 < top < HEIGHT - 60
    drawn = ImageChops.difference(img, Image.new("RGB", img.size, "#161616"))
    assert drawn.crop((0, 0, WIDTH, round(top))).getbbox() is None  # nothing drawn above it
    assert drawn.crop((WIDTH // 2, round(top), WIDTH, HEIGHT)).getbbox() is not None  # the lockup, at the right
