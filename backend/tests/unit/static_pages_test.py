"""Static page content (backend.helpers.static_pages) and the pipeline that writes it."""

import re
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

import backend.helpers.static_pages as static_pages_module
from backend.helpers.static_pages import (
    CARD_H,
    ODDS_COLUMNS,
    PITCH,
    bracket_body,
    bracket_preview_html,
    bracket_shot_text,
    bracket_trail,
    breadcrumb_ld,
    breadcrumb_nav,
    champions_images,
    class_body,
    helmet_alt,
    helmet_images,
    initials,
    insight_lines,
    json_ld,
    landing_body,
    landing_computed_span,
    layout_results,
    locked_seeds,
    pick_featured,
    region_body,
    region_shot_text,
    region_trail,
    round_picks,
    side_label,
    sitemap_xml,
    tie_heading,
    tree_centers,
    tree_columns,
)
from backend.prefect.share_assets_pipeline import build_share_assets
from backend.tests.unit.share_cards_test import DATES, TEAMS, _team

STAMP = "Through Week 8 · Oct 9 · Projected"
HELMETS = {"Raleigh": {"helmet_url": "https://img.example/raleigh.png"}}


def _region(**extra):
    """A Region 6-3A payload as the API returns it."""
    return {
        "as_of_date": "2026-10-09",
        "headline": "Raleigh clinches the region with a win over Seminary <Friday>.",
        "teams": TEAMS,
        "remaining_games": [
            {"team_a": "Raleigh", "team_b": "Seminary", "location_a": "home"},
            {"team_a": "Magee", "team_b": "Mize", "location_a": "away"},
            {"team_a": "Mize", "team_b": "Raleigh", "location_a": None},
        ],
        "key_insights": [
            {
                "insight_type": "eliminated_if",
                "team": "Mize",
                "rendered": "Mize is eliminated from the playoffs: Magee beats Mize",
            },
            {
                "insight_type": "clinch_seed",
                "team": "Raleigh",
                "seed": 1,
                "rendered": "Raleigh clinches 1st seed: Raleigh beats Seminary",
            },
            {
                "insight_type": "clinch_seed",
                "team": "Raleigh",
                "seed": 1,
                "rendered": "Raleigh clinches 1st seed: Raleigh beats Seminary",
            },
            {"insight_type": "already_clinched", "team": "Raleigh", "rendered": "Raleigh has clinched a playoff spot"},
        ],
        **extra,
    }


def _text(fragment: str) -> str:
    """The fragment's visible text, tags stripped and whitespace collapsed."""
    return " ".join(re.sub(r"<[^>]+>", " ", fragment).split())


_TIE = {
    "teams": ["Petal", "Brandon", "Northwest Rankin"],
    "records": ["3-2", "3-2", "3-2"],
    "places": [2, 3, 4],
    "steps": ["Head-to-head records against each other: … That doesn't separate them.", "Petal finishes 2nd <b>."],
    "coin_flip": [],
}


class TestTiebreaks:
    """How a finished region's ties were broken, on the pre-rendered page."""

    def test_heading_says_the_places_and_a_shared_record_only_when_shared(self):
        """Matches standings.js's tieHeading."""
        assert tie_heading(_TIE) == ("Tied for 2nd–4th", "Petal, Brandon and Northwest Rankin, all 3-2")
        assert tie_heading({**_TIE, "teams": ["A", "B"], "records": ["2-0", "1-0"], "places": [1, 2]}) == (
            "Tied for 1st and 2nd",
            "A (2-0) and B (1-0)",
        )

    def test_finished_region_shows_each_tie_with_its_steps_escaped(self):
        """Under the table, each tie's heading and its steps in order, text escaped."""
        body = region_body(3, 6, _region(remaining_games=[], tiebreaks=[_TIE]), STAMP, "projected", {})
        text = _text(body)
        assert "How the ties were broken" in text and "Tied for 2nd–4th" in text
        assert text.index("Head-to-head records") < text.index("Petal finishes 2nd")
        assert "&lt;b&gt;" in body and '<a href="/about#tiebreakers">' in body
        assert body.index("</table>") < body.index("How the ties were broken")

    def test_no_section_without_ties(self):
        """No tiebreaks (games left, or no ties): no section."""
        assert "How the ties were broken" not in region_body(3, 6, _region(), STAMP, "projected", {})
        assert "How the ties were broken" not in region_body(3, 6, _region(tiebreaks=[]), STAMP, "projected", {})


class TestRegionBody:
    """What a region page reads like before the app loads, or without JavaScript."""

    def test_title_headline_snapshot_and_links(self):
        """The h1, the escaped headline and the snapshot line, with links to the class and its bracket."""
        body = region_body(3, 6, _region(), STAMP, "projected", HELMETS)
        assert '<h1 class="title">Region 6-3A</h1>' in body
        assert "Seminary &lt;Friday&gt;." in body
        assert f'<p class="provenance provenance--static">{STAMP}</p>' in body
        assert 'href="/standings/3a"' in body  # the class crumb; the bracket is a click away in the header nav

    def test_standings_table_in_display_order_with_projected_odds(self):
        """Rows follow the app's order; odds are the mode's, as text; each team links to its view."""
        body = region_body(3, 6, _region(), STAMP, "projected", HELMETS)
        names = re.findall(r'<span class="team-name">([^<]+)</span>', body)
        assert names == ["Raleigh", "Seminary", "Magee", "Mize"]
        row = body[body.index("Raleigh</span>") : body.index("</tr>", body.index("Raleigh</span>"))]
        assert "3–1" in row and "6–2" in row and ">80%<" in row and ">100%<" in row
        assert 'href="/standings/3a/6?team=raleigh"' in body
        assert '<img class="mark mark--helmet" src="https://img.example/raleigh.png" alt="Raleigh helmet"' in body
        assert '<span class="mark mark--initials" aria-hidden="true">S</span>' in body
        assert "projected odds of finishing in each playoff position" in body

    def test_tossup_mode_uses_the_unweighted_odds(self):
        """Toss-up pages show the 50/50 numbers and say so."""
        teams = [_team("Raleigh", 1.0, 0.8, weighted=False)]
        body = region_body(3, 6, _region(teams=teams), STAMP, "tossup", {})
        assert ">80%<" in body and "toss-up odds" in body

    def test_remaining_games_put_the_away_team_first(self):
        """Without a schedule: 'A at B' when the standings know the site, 'A vs B' when not."""
        text = _text(region_body(3, 6, _region(), STAMP, "projected", {}))
        assert "Remaining games Seminary at Raleigh Magee at Mize Mize vs Raleigh" in text

    def test_remaining_games_take_dates_and_sites_from_the_schedule(self):
        """As the region view does: the schedule's date and home/away win; dated games first, oldest first."""
        games = [
            {
                "team_a": "Raleigh",
                "team_b": "Mize",
                "location_a": "away",
                "date": "2026-10-16",
                "is_region_game": True,
                "final": False,
            },
            {
                "team_a": "Seminary",
                "team_b": "Raleigh",
                "location_a": None,
                "date": "2026-10-23",
                "is_region_game": True,
                "final": False,
            },
            {
                "team_a": "Magee",
                "team_b": "Raleigh",
                "location_a": "home",
                "date": "2026-10-02",
                "is_region_game": True,
                "final": True,
                "score_a": 7,
                "score_b": 21,
            },
        ]
        text = _text(region_body(3, 6, _region(), STAMP, "projected", {}, games))
        assert ("Remaining games Fri, Oct 16: Raleigh at Mize Fri, Oct 23: Seminary at Raleigh Magee at Mize") in text

    def test_conditions_are_grouped_like_the_scenario_cards(self):
        """One line per outcome, worded as the cards are, ways joined by 'or'; clinches before eliminations."""
        insights = [
            *_region()["key_insights"],
            {
                "insight_type": "clinch_seed",
                "team": "Raleigh",
                "seed": 1,
                "rendered": "Raleigh clinches 1st seed: Seminary beats Magee; Mize beats Magee",
            },
            {
                "insight_type": "clinch_playoffs",
                "team": "Magee",
                "rendered": "Magee clinches a playoff spot: Magee beats Mize",
            },
        ]
        assert insight_lines(insights) == [
            "Raleigh clinches the region if Raleigh beats Seminary or if Seminary beats Magee and Mize beats Magee",
            "Magee clinches a playoff spot if Magee beats Mize",
            "Mize is eliminated if Magee beats Mize",
        ]
        assert "What has to happen" in region_body(3, 6, _region(), STAMP, "projected", {})

    def test_a_settled_region_has_no_empty_sections(self):
        """No remaining games or conditions: those sections are left out, not left empty."""
        body = region_body(3, 6, _region(remaining_games=[], key_insights=None, headline=None), STAMP, "projected", {})
        assert "Remaining games" not in body and "What has to happen" not in body
        assert 'class="headline"' not in body

    def test_status_badges_and_dimmed_eliminated_rows(self):
        """Clinched and eliminated teams carry the app's badges; eliminated rows are dimmed."""
        out = {**_team("Mize", 0.0), "eliminated": True}
        clinched = {**TEAMS[0], "clinched": True}
        body = region_body(3, 6, _region(teams=[clinched, out]), STAMP, "projected", {})
        assert '<span class="badge badge--clinched">' in body
        assert '<tr class="is-eliminated">' in body
        assert '<span class="badge badge--eliminated"><svg' in body and "</svg>Eliminated</span>" in body

    def test_settled_region_shows_boxed_seeds_and_no_odds(self):
        """Once every seed is settled, the table shows the seeds (boxed, in place of the position) and no odds."""
        second = {**_team("Seminary", 1.0), "odds": {**_team("Seminary", 1.0)["odds"], "p2": 1.0}}
        out = {**_team("Mize", 0.0), "eliminated": True}
        settled = [_team("Raleigh", 1.0, 1.0), second, out]
        body = region_body(3, 6, _region(teams=settled, remaining_games=[]), STAMP, "projected", {})
        seed = '<td class="col-pos"><span class="outcome__seed">2<span class="visually-hidden"> Seed</span></span></td>'
        assert seed in body
        assert 'class="col-odds' not in body and "table-hint" not in body and "Projected odds" not in body
        assert '<table class="standings is-settled">' in body and "final standings and seeds" in body
        assert "</svg>Missed Playoffs</span>" in body
        block = class_body(3, {"regions": [{"region": 6, "teams": settled}]}, STAMP, "projected", {})
        assert 'class="col-odds' not in block and "Region 6-3A standings and seeds" in block
        # An open region keeps its odds; a team whose seed is settled still shows it boxed.
        racing = [_team("Raleigh", 1.0, 1.0), _team("Magee", 0.42)]
        open_body = region_body(3, 6, _region(teams=racing), STAMP, "projected", {})
        assert 'class="col-odds' in open_body and '1<span class="visually-hidden"> Seed</span>' in open_body


def test_initials_match_the_app():
    """Same rule as format.js: skip County/High/School/Academy, two letters at most."""
    assert initials("Jefferson Davis County") == "JD"
    assert initials("Oak Grove High School") == "OG"
    assert initials("St. Andrew's Academy") == "SA"
    assert initials("Academy") == "A"
    assert initials("Greene County") == "GC"
    assert initials("Forrest County Agricultural") == "FA"


def test_class_body_lists_every_region_in_order():
    """Region blocks in number order, each linking to its region page."""
    body = class_body(
        3, {"regions": [{"region": 7, "teams": TEAMS}, {"region": 6, "teams": TEAMS}]}, STAMP, "projected", {}
    )
    assert '<h1 class="title">Class 3A</h1>' in body
    assert body.index('id="region-6"') < body.index('id="region-7"')
    assert '<a href="/standings/3a/6">Region 6</a>' in body
    assert 'href="/standings/3a/7?team=raleigh"' in body


def _card(region, alive, volatility=0.5):
    """A /standings/summary region card."""
    return {"region": region, "teams_alive": alive, "volatility": volatility, "num_clinched": 1, "num_eliminated": 1}


SUMMARY = {
    "as_of_date": "2026-10-14",
    "classes": [
        {"class_": 3, "regions": [_card(1, 4, 0.9), _card(2, 5, 0.1)]},
        {"class_": 6, "regions": [_card(1, 5, 0.1), _card(2, 2, 0.99)]},
    ],
}
FEATURED = {
    "clazz": 3,
    "card": _card(6, 3),
    "standings": _region(headline="D'Iberville and Raleigh chase two spots <Friday>."),
    "stamp": "2026 season · " + STAMP,
    "mode": "projected",
    "bracket_html": "",
    "class_standings": {"regions": [{"region": 7, "teams": TEAMS}, {"region": 6, "teams": TEAMS}]},
}


def _side(feeders, occupants):
    """A matchups side: its feeder positions and who might fill it (team, p, locked)."""
    return {
        "feeders": [{"region": r, "seed": k} for r, k in feeders],
        "occupants": [{"team": t, "p_reach": p, "p_reach_weighted": p, "is_locked": lock} for t, p, lock in occupants],
    }


def _game(gid, rnd, a, b, matchups=()):
    """A /bracket/matchups game."""
    return {
        "id": gid,
        "round": rnd,
        "half": gid.split("-")[0],
        "side_a": a,
        "side_b": b,
        "matchups": [
            {"team_a": x, "team_b": y, "p_matchup": p, "p_matchup_weighted": p, "p_host_a": h, "p_host_a_weighted": h}
            for x, y, p, h in matchups
        ],
    }


BRACKET = [
    _game(
        "N-0-0",
        "First Round",
        _side([(1, 1)], [("Raleigh", 1.0, True)]),
        _side([(2, 4)], [("Mize", 0.6, False), ("Magee", 0.4, False)]),
        [("Raleigh", "Mize", 0.6, 1.0), ("Raleigh", "Magee", 0.4, 1.0)],
    ),
    _game(
        "N-0-1",
        "First Round",
        _side([(2, 2)], [("Seminary", 0.7, False)]),
        _side([(1, 3)], [("Taylorsville", 0.5, False)]),
    ),
    _game(
        "N-0-2",
        "First Round",
        _side([(3, 1)], [("Bay Springs", 0.8, False)]),
        _side([(4, 4)], [("Stringer", 0.3, False)]),
    ),
    _game(
        "N-0-3", "First Round", _side([(4, 2)], [("Lumberton", 0.6, False)]), _side([(3, 3)], [("Collins", 0.4, False)])
    ),
    _game(
        "N-1-0",
        "Second Round",
        _side(
            [(1, 1), (2, 4)],
            [("Raleigh", 0.7, False), ("Mize", 0.2, False), ("Magee", 0.1, False), ("Seminary", 0.05, False)],
        ),
        _side([(2, 2), (1, 3)], [("Seminary", 0.5, False), ("Taylorsville", 0.5, False)]),
        [("Raleigh", "Seminary", 0.35, 0.5), ("Raleigh", "Taylorsville", 0.35, 1.0), ("Mize", "Seminary", 0.1, 0.0)],
    ),
    _game(
        "N-1-1",
        "Second Round",
        _side([(3, 1), (4, 4)], [("Bay Springs", 0.6, False)]),
        _side([(4, 2), (3, 3)], [("Lumberton", 0.5, False)]),
    ),
    _game(
        "N-2-0",
        "Quarterfinals",
        _side([(1, 1), (2, 4), (2, 2), (1, 3)], [("Raleigh", 0.4, False)]),
        _side([(3, 1), (4, 4), (4, 2), (3, 3)], [("Bay Springs", 0.3, False)]),
    ),
    _game("final", "Championship Game", _side([], []), _side([], [])),
]
BRACKET_CTX = {"mode": "projected", "results": {}, "seeds": {"Raleigh": (1, 1)}, "teams": {}}


class TestBracketPreview:
    """The bracket page in miniature: the same cards and sheet the page draws."""

    def test_side_labels_match_bracket_js(self):
        """One or two positions by name; more by region; whole regions as 'Any Seed'."""
        assert side_label([{"region": 3, "seed": 1}]) == "Region 3 #1 Seed"
        assert (
            side_label([{"region": 1, "seed": 1}, {"region": 2, "seed": 4}]) == "Region 1 #1 Seed or Region 2 #4 Seed"
        )
        whole = [{"region": r, "seed": k} for r in (1, 2, 3) for k in (1, 2, 3, 4)]
        assert side_label(whole) == "Regions 1–3 (Any Seed)"
        mixed = [{"region": 1, "seed": 1}, {"region": 1, "seed": 3}, {"region": 2, "seed": 2}]
        assert side_label(mixed) == "Region 1 (#1 Seed, #3 Seed), Region 2 (#2 Seed)"

    def test_three_rounds_with_lines_and_one_open_game(self):
        """Seven cards in three columns, connector lines, the second-round game selected with its sheet open."""
        html = bracket_preview_html(3, BRACKET, BRACKET_CTX)
        assert html.count('class="bracket-preview__slot"') == 7
        assert [t for t in re.findall(r'class="tcol__title"[^>]*>([^<]+)<', html)] == [
            "First Round",
            "Second Round",
            "Quarterfinals",
        ]
        assert html.count("M") >= 6 and '<svg class="tree__lines"' in html
        assert html.count(" is-path") == 1 and "Second Round · North" in html

    def test_cards_read_like_the_tree(self):
        """Locked teams carry their seed and a lock; first-round slots their position; later ones '+N more'; the home side goes last."""
        html = bracket_preview_html(3, BRACKET, BRACKET_CTX)
        first = html.split('class="bracket-preview__slot"')[1]
        assert "Region 1 #1 Seed" in html and 'class="lock"' in html
        assert "Region 2 #4 Seed" in html and "+3 more" in html
        # Raleigh hosts its first-round game whoever comes, so it's the bottom row, with "at".
        assert first.index("Mize") < first.index("Raleigh")

    def test_sheet_lists_sides_and_matchups(self):
        """Top occupants per side with a 'Show all', then the possible matchups with who hosts."""
        html = bracket_preview_html(3, BRACKET, BRACKET_CTX)
        sheet = html[html.index('<div class="game-sheet bracket-preview__sheet">') :]
        assert "Show all 4" in sheet and "Possible matchups" in sheet
        assert "50% chance Raleigh hosts" in sheet
        assert sheet.count('<li><span class="mu__teams">') == 2

    def test_an_undecided_host_is_named_from_the_likelier_side(self):
        """'X% chance Y hosts' names whichever team is likelier to host, so the chance is always at least 50%."""
        games = [dict(g) for g in BRACKET]
        games[4] = {**games[4], "matchups": [{**games[4]["matchups"][0], "p_host_a": 0.3, "p_host_a_weighted": 0.3}]}
        html = bracket_preview_html(3, games, BRACKET_CTX)
        sheet = html[html.index('<div class="game-sheet bracket-preview__sheet">') :]
        assert "70% chance Seminary hosts" in sheet and "30%" not in sheet

    def test_results_show_scores(self):
        """A played game shows the score, winner first in weight, not odds."""
        layout = {
            "halves": {
                "N": [
                    [
                        {
                            "result": {
                                "winner": {"school": "Raleigh"},
                                "loser": {"school": "Mize"},
                                "winner_score": 35,
                                "loser_score": 7,
                            }
                        }
                    ]
                ]
            }
        }
        results = layout_results(layout)
        assert results == {"N-0-0": {"winner": "Raleigh", "loser": "Mize", "winner_score": 35, "loser_score": 7}}
        html = bracket_preview_html(3, BRACKET, {**BRACKET_CTX, "results": results})
        assert "tgame--played" in html and ">35<" in html and "trow--result is-winner" in html
        assert "Region 1 #1 Seed" in html  # the winner's seed, kept on the finished game

    def test_a_bye_reads_bye_with_no_opponent(self):
        """A seed a small region can't fill: the card says BYE with no "vs", and the sheet says why."""
        import backend.helpers.static_pages as sp

        game = {**BRACKET[2], "side_b": {**_side([(4, 4)], []), "bye": True}, "matchups": []}
        card = sp._tree_card(game, BRACKET_CTX, False)
        assert "tgame--bye" in card and ">BYE<" in card and "Bay Springs" in card
        assert card.index("Bay Springs") < card.index("BYE")
        assert re.findall(r'class="trow__gutter">([^<]*)<', card) == ["", ""]
        sheet = sp._sheet(game, BRACKET_CTX)
        assert ">Bye<" in sheet and "bgame__vs" not in sheet and "Region 4 #4 Seed" not in sheet.split("bgame__detail")[0]
        assert "There is no Region 4 #4 Seed, so the Region 3 #1 Seed gets a bye." in sheet
        locked = {**game, "side_a": _side([(3, 1)], [("Bay Springs", 1.0, True)])}
        assert "There is no Region 4 #4 Seed, so Bay Springs gets a bye." in sp._sheet(locked, BRACKET_CTX)

    def test_too_small_a_bracket_draws_nothing(self):
        """Fewer than two rounds in a half: no preview (the landing just links)."""
        assert bracket_preview_html(3, BRACKET[:4], BRACKET_CTX) == ""

    def test_locked_seeds_from_class_standings(self):
        """A team certain of a seed gets that seed's label."""
        standings = {"regions": [{"region": 6, "teams": [_team("Raleigh", 1.0, 1.0), _team("Mize", 0.4, 0.2)]}]}
        assert locked_seeds(standings) == {"Raleigh": (6, 1)}

    def test_locked_seeds_fall_back_to_the_first_round_spot(self):
        """Without standings, a team locked into a first-round spot still gets that spot's seed; open spots don't."""
        assert locked_seeds(None, BRACKET) == {"Raleigh": (1, 1)}
        standings = {"regions": [{"region": 6, "teams": [_team("Raleigh", 1.0, 1.0)]}]}
        assert locked_seeds(standings, BRACKET) == {"Raleigh": (6, 1)}  # the standings win


COLORS = {"Seminary": {"color_variants": {"primary": {"raw": "#123456"}, "secondary": [{"raw": "#ffcc00"}]}}}


def test_featured_race_is_the_most_open_one():
    """Most undecided, then most volatile, then the higher class; a settled season still gets an example."""
    assert pick_featured(SUMMARY) == {"clazz": 6, "card": _card(1, 5, 0.1)}
    closer = {"classes": [{"class_": 3, "regions": [_card(2, 5, 0.3)]}, *SUMMARY["classes"][1:]]}
    assert pick_featured(closer)["clazz"] == 3
    assert pick_featured({"classes": [{"class_": 1, "regions": [_card(1, 0)]}]})["clazz"] == 1
    assert pick_featured({"classes": []}) is None


class TestLandingBody:
    """The front page: who we are on the left, a tour of the site on the right."""

    def test_carries_when_its_numbers_were_calculated(self):
        """The page root carries the earliest and latest calculation times of everything it shows, for the
        footer; with nothing calculated it carries none."""
        state = lambda at: {"computation_state": {"computed_at": at}}  # noqa: E731
        featured = {
            **FEATURED,
            "standings": {**FEATURED["standings"], **state("2026-10-24T14:10:00+00:00")},
            "class_standings": {
                **(FEATURED.get("class_standings") or {}),
                "computed_from": "2026-10-24T14:05:00+00:00",
                "computed_to": "2026-10-24T14:20:00+00:00",
            },
        }
        earlier = {"standings": state("2026-10-17T14:12:00Z"), "scenario_payload": state("2026-10-17T14:12:00Z")}
        assert landing_computed_span(featured) == ("2026-10-24T14:05:00+00:00", "2026-10-24T14:20:00+00:00")
        assert landing_computed_span(featured, None, earlier) == ("2026-10-17T14:12:00Z", "2026-10-24T14:20:00+00:00")
        assert landing_computed_span(None) == (None, None)
        body = landing_body(featured, {})
        assert 'data-computed-from="2026-10-24T14:05:00+00:00" data-computed-to="2026-10-24T14:20:00+00:00"' in body
        assert "data-computed-from" not in landing_body(None, {})

    def test_intro_and_every_tour_section(self):
        """Welcome, helmet, about, principles and how it works; then the tour: class, region (with its scenario
        kinds) and bracket."""
        body = landing_body(FEATURED, HELMETS)
        assert '<h1 class="landing-title">Mississippi High School Football</h1>' in body
        assert 'src="/static/helmet.webp"' in body
        for heading in (
            "About the site",
            "Principles",
            "How it works",
            "Insights we provide",
            "Class standings",
            "Region breakdown",
            "Standings",
            "Region title scenarios",
            "Team seeding scenarios",
            "Unique region scenarios",
            "Bracket page",
        ):
            assert f">{heading}</h" in body, heading
        assert body.index("Class standings") < body.index("Region breakdown") < body.index("Bracket page")
        assert body.index("About the site") < body.index("Principles") < body.index(">How it works<")
        assert body.index("Insights we provide") < body.index("Class standings")
        assert 'href="/about"' in body

    def test_how_it_works_matches_the_pipeline_thresholds(self):
        """The steps it lists are the ones the pipeline and API use, so the front page can't drift from the code."""
        from backend.helpers.engine_settings import ENUMERATE_MAX_LEFT, FULL_MARGINS_MAX_LEFT, MONTE_CARLO_SAMPLES
        from backend.helpers.static_pages import HOW_IT_WORKS_HTML
        from backend.prefect import region_scenarios_pipeline as pipeline

        steps = " ".join(HOW_IT_WORKS_HTML)
        # Full scenarios only where every margin is worked through, so a point-differential race is stated exactly.
        assert f"<strong>{FULL_MARGINS_MAX_LEFT} or fewer</strong>" in steps
        assert f"<strong>{FULL_MARGINS_MAX_LEFT + 1} to {pipeline._R_MAX_ATOMS}</strong>" in steps
        assert "as if each remaining game were won by 7 points" in steps
        assert f"<strong>{pipeline._R_MAX_ATOMS + 1} to {ENUMERATE_MAX_LEFT}</strong>" in steps
        assert f"<strong>more than {ENUMERATE_MAX_LEFT}</strong>" in steps
        assert f"{MONTE_CARLO_SAMPLES:,} times" in steps
        assert f"Toss-up odds get their own {MONTE_CARLO_SAMPLES:,} runs with every game a coin flip." in steps
        body = landing_body(None, {})
        assert "<li>When there are <strong>5 or fewer</strong>" in body
        words = {5: "five"}[FULL_MARGINS_MAX_LEFT]
        app_js = (Path(__file__).resolve().parents[3] / "nginx" / "html" / "static" / "js" / "app.js").read_text()
        about = (Path(__file__).resolve().parents[3] / "nginx" / "html" / "about.html").read_text()
        for text in (app_js, about, Path(static_pages_module.__file__).read_text()):
            assert (
                f"Full scenarios appear once {words} or fewer" in text
                or f"Once {words} or fewer region games remain, each team" in text
            )
        assert (
            "</ul><p>Scores are sourced from AHSFHS and are updated every morning.</p>"
            "<p><strong>This website is not associated with the MHSAA or any of its member schools.</strong></p>"
        ) in body
        assert "football: <strong><em>“What does our playoff picture look like?”</em></strong>" in body
        assert "<strong><em>No generative AI models are used to produce any metrics" in body
        assert '<a href="/feedback" data-feedback="other">feedback form</a>' in body

    def test_class_preview_is_the_class_page_in_miniature(self):
        """One link to the class page, with the featured region and the next one inside, as the class page draws them."""
        body = landing_body(FEATURED, {**HELMETS, **COLORS})
        card = body[body.index('<a class="landing-preview landing-preview--class"') :]
        card = card[: card.index("</a>") + 4]
        # Its name is its words on screen (the picture is hidden and inert), so a voice command finds it.
        assert '<a class="landing-preview landing-preview--class" href="/standings/3a">' in card
        assert '<span class="landing-preview__label">Open Class 3A</span>' in card
        assert 'aria-hidden="true" inert' in card
        assert card.count("<a ") == 1 and 'aria-hidden="true"' in card
        assert (
            '<p class="region-block__title">Region 6</p>' in card
            and '<p class="region-block__title">Region 7</p>' in card
        )
        assert "raleigh.png" in card and 'fill="#123456"' in card
        assert '<p class="title">Class 3A</p>' in card

    def test_each_card_is_introduced(self):
        """A sentence before each example says what it is, naming the region the preview starts with; 'most
        unsettled' only while the race is open."""
        body = landing_body({**FEATURED, "bracket_html": "<div>tree</div>"}, {})
        assert "Here’s Class 3A as of the latest update, starting with Region 6:" in body
        assert "Here’s Region 6-3A, one of the most unsettled races in the state as of the latest update:" in body
        assert "Here’s the Class 3A bracket, with one game opened up the way it looks after you tap it:" in body
        alone = landing_body({**FEATURED, "class_standings": None}, {})
        assert "Here’s Class 3A as of the latest update, starting with Region 6:" in alone
        last = landing_body({**FEATURED, "card": {**FEATURED["card"], "region": 7}}, {})
        assert "starting with Region 6:" in last  # the class's last region: the preview starts one earlier
        settled = landing_body({**FEATURED, "card": _card(6, 0)}, {})
        assert "Here’s Region 6-3A:" in settled and "most unsettled" not in settled
        assert "Class 3A bracket, with one game" not in settled  # no bracket preview, so no sentence for it

    def test_region_preview_is_one_link_with_no_links_inside(self):
        """The region page in miniature: a single link to it, hidden from screen readers inside."""
        body = landing_body(FEATURED, HELMETS)
        start = body.index('<a class="landing-preview" ')
        preview = body[start : body.index("</a>", body.index("landing-preview__label", start))]
        assert 'href="/standings/3a/6">' in preview and "aria-label" not in preview.split(">", 1)[0]
        assert '<span class="landing-preview__label">Open Region 6-3A' in preview
        assert preview.count("<a ") == 1 and 'aria-hidden="true"' in preview
        assert "D&#39;Iberville and Raleigh chase two spots &lt;Friday&gt;." in preview
        assert ">1st</span>" in preview and ">Overall</th>" in preview

    def test_bracket_preview_is_the_bracket_page_in_miniature(self):
        """One link to the bracket, with the tree and an open sheet inside; just a link without data."""
        body = landing_body({**FEATURED, "bracket_html": bracket_preview_html(3, BRACKET, BRACKET_CTX)}, {})
        preview = body[body.index('<a class="landing-preview landing-preview--bracket"') :]
        preview = preview[: preview.index("</a>") + 4]
        assert 'href="/brackets/3a">' in preview and "Open the 3A bracket" in preview
        assert preview.count("<a ") == 1 and "Who might play here" in preview
        assert "See the 3A bracket" in landing_body({**FEATURED, "bracket_html": ""}, {})

    def test_no_data_still_renders(self):
        """Before any standings exist: the intro and tour, without examples."""
        body = landing_body(None, {})
        assert "Class standings" in body and "landing-example" not in body and "landing-preview" not in body


def test_sitemap_is_valid_xml_with_lastmod():
    """A well-formed sitemap; pages with a snapshot date carry it."""
    xml = sitemap_xml("https://mshsfootball.com/", [("/", date(2026, 10, 14)), ("/about", None)])
    root = ET.fromstring(xml)
    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    assert [u.findtext("s:loc", namespaces=ns) for u in root] == [
        "https://mshsfootball.com/",
        "https://mshsfootball.com/about",
    ]
    assert root[0].findtext("s:lastmod", namespaces=ns) == "2026-10-14"
    assert root[1].find("s:lastmod", ns) is None


def test_pipeline_writes_page_content_front_page_and_sitemap(tmp_path):
    """Each region and class gets its static content from the same reads as its card; plus site.html and the sitemap."""
    api = {
        "/seasons": [{"season": 2026}],
        "/teams?season=2026": [{"school": "Raleigh", "helmet_url": "https://img.example/raleigh.png"}],
        "/standings/3?season=2026": {"as_of_date": "2026-10-09", "regions": [{"region": 6, "teams": TEAMS}]},
        "/seasons/2026/dates?class=3": {"dates": DATES},
        "/standings/3/6?season=2026": _region(scenarios_available=True),
        "/standings/3/6?season=2026&include_team_scenarios=true": _example()["scenario_payload"],
        "/standings/summary?season=2026": {
            "as_of_date": "2026-10-09",
            "classes": [{"class_": 3, "regions": [_card(6, 3)]}],
        },
        "/games?season=2026&class=3&region=6": [
            {
                "team_a": "Raleigh",
                "team_b": "Mize",
                "location_a": "away",
                "date": "2026-10-16",
                "is_region_game": True,
                "final": False,
            }
        ],
    }
    build_share_assets(api.get, tmp_path, "https://mshsfootball.com", date(2026, 10, 14))
    region = (tmp_path / "body" / "3-6.html").read_text()
    assert "Region 6-3A" in region and "2026 season · Through Week 8 · Oct 9 · Projected" in region
    assert "Fri, Oct 16: Raleigh at Mize" in region  # from the schedule
    assert "raleigh.png" in region
    assert "Class 3A" in (tmp_path / "body" / "3.html").read_text()
    site = (tmp_path / "body" / "site.html").read_text()
    assert "Open Region 6-3A" in site and "2026 season · Through Week 8" in site  # the region's own payload
    assert "#scen-title" in site and "#all-scen-title" in site  # the scenario examples, from the scenarios read
    sitemap = (tmp_path / "sitemap.xml").read_text()
    for path in ("/</loc>", "/standings/3a</loc>", "/standings/3a/6</loc>", "/about</loc>"):
        assert path in sitemap
    assert "<lastmod>2026-10-09</lastmod>" in sitemap
    assert "/brackets/3a" not in sitemap  # no bracket odds yet, so no bracket page to list
    assert not (tmp_path / "body" / "bracket-3.html").exists()
    head = (tmp_path / "meta" / "site.html").read_text()
    assert '<link rel="canonical" href="https://mshsfootball.com/">' in head and '"@type":"WebSite"' in head
    class_head = (tmp_path / "meta" / "3.html").read_text()
    assert '"@type":"BreadcrumbList"' in class_head and "https://mshsfootball.com/standings/3a" in class_head


def test_odds_headers_match_the_app():
    """The pre-rendered pages' odds headers and their full names are the app's, so the page doesn't change on load."""
    app_js = (Path(__file__).resolve().parents[3] / "nginx" / "html" / "static" / "js" / "app.js").read_text()
    for key, label, full in ODDS_COLUMNS:
        assert f'{{ key: "{key}", label: "{label}",' in app_js
        assert f'full: "{full}"' in app_js


# ------------------------------------------------------------ breadcrumbs and structured data


def test_breadcrumbs_link_every_level_but_this_one():
    """Home › Class 3A › Region 6-3A, the last unlinked and marked current; the same markup as components.js."""
    nav = breadcrumb_nav(region_trail(3, 6))
    assert nav == (
        '<nav class="crumbs" aria-label="Breadcrumb"><ol><li><a href="/">Home</a></li>'
        '<li><a href="/standings/3a">Class 3A</a></li><li aria-current="page">Region 6-3A</li></ol></nav>'
    )
    components = (
        Path(__file__).resolve().parents[3] / "nginx" / "html" / "static" / "js" / "components.js"
    ).read_text()
    for fragment in ('<li aria-current="page">', '<nav class="crumbs" aria-label="Breadcrumb"><ol>'):
        assert fragment in components


def test_breadcrumb_structured_data_uses_full_addresses():
    """BreadcrumbList items count from 1 and name absolute URLs."""
    data = breadcrumb_ld("https://mshsfootball.com", bracket_trail(3))
    assert [(i["position"], i["name"], i["item"]) for i in data["itemListElement"]] == [
        (1, "Home", "https://mshsfootball.com/"),
        (2, "Class 3A", "https://mshsfootball.com/standings/3a"),
        (3, "Class 3A Bracket", "https://mshsfootball.com/brackets/3a"),
    ]


def test_structured_data_cannot_close_its_script_element():
    """A value containing </script> can't end the block early."""
    block = json_ld({"name": "</script><script>alert(1)</script>"})
    assert block.count("</script>") == 1 and "\\u003c/script>" in block


def test_region_and_class_pages_carry_breadcrumbs():
    """The static pages start with the same breadcrumbs as the app's."""
    assert breadcrumb_nav(region_trail(3, 6)) in region_body(3, 6, _region(), "stamp", "projected", {})


# ------------------------------------------------------------ the bracket page


def _games(ids: list[str]) -> list[dict]:
    """Bare games with the given ids (round named from the id's round number)."""
    names = {"0": "First Round", "1": "Quarterfinals", "2": "Semifinals"}
    return [{"id": i, "round": "Championship Game" if i == "final" else names[i.split("-")[1]]} for i in ids]


def test_tree_columns_match_bracket_js():
    """Both halves stacked per round, then the final fed by every semifinal (bracket.test.mjs's case)."""
    ids = [f"{h}-0-{i}" for h in "NS" for i in range(4)] + [f"{h}-1-{i}" for h in "NS" for i in range(2)]
    cols = tree_columns(_games([*ids, "N-2-0", "S-2-0", "final"]))
    assert [c["name"] for c in cols] == ["First Round", "Quarterfinals", "Semifinals", "Championship Game"]
    assert [(g["game"]["id"], g["feeders"]) for g in cols[1]["games"]] == [
        ("N-1-0", [0, 1]),
        ("N-1-1", [2, 3]),
        ("S-1-0", [4, 5]),
        ("S-1-1", [6, 7]),
    ]
    assert [g["feeders"] for g in cols[2]["games"]] == [[0, 1], [2, 3]]
    assert cols[3]["games"][0]["feeders"] == [0, 1]


def test_tree_centers_match_bracket_js_at_focus_zero():
    """The first column stacks; each later game sits between its feeders (bracket.js treeLayout(cols, 0))."""
    cols = tree_columns(_games(["N-0-0", "N-0-1", "N-0-2", "N-0-3", "N-1-0", "N-1-1", "N-2-0"]))
    centers, height = tree_centers(cols)
    first = [CARD_H / 2 + PITCH * i for i in range(4)]
    assert centers[0] == first
    assert centers[1] == [(first[0] + first[1]) / 2, (first[2] + first[3]) / 2]
    assert centers[2] == [(centers[1][0] + centers[1][1]) / 2]
    assert height == first[-1] + CARD_H / 2


# 6-3A's first-round sides on Oct 16 (Projected): Magee is about as likely #1 as #2 (bracket.test.mjs's case).
_REGION_6 = [
    _game(
        "N-0-0",
        "First Round",
        _side([(6, 1)], [("Magee", 0.48, False), ("Seminary", 0.47, False), ("Raleigh", 0.05, False)]),
        _side([(6, 4)], [("McLaurin", 0.47, False), ("Jefferson Davis County", 0.469, False)]),
    ),
    _game(
        "N-0-1",
        "First Round",
        _side([(6, 2)], [("Magee", 0.479, False), ("Raleigh", 0.27, False), ("Seminary", 0.25, False)]),
        _side([(6, 3)], [("Raleigh", 0.62, False), ("Seminary", 0.28, False), ("Magee", 0.04, False)]),
    ),
]


def test_round_picks_match_bracket_js():
    """Each team shows in one slot of a round, its likeliest; the others show their next likeliest."""
    picks = round_picks(tree_columns(_REGION_6)[0], "projected", {})
    assert picks == {"N-0-0:a": "Magee", "N-0-1:b": "Raleigh", "N-0-1:a": "Seminary", "N-0-0:b": "McLaurin"}


def test_bracket_page_shows_a_team_once_per_round():
    """The pre-rendered tree shows Magee only at #1, and Seminary (not Magee) at #2."""
    html = bracket_body(3, _REGION_6, {**BRACKET_CTX, "seeds": {}}, "x")
    assert html.count('<span class="trow__name">Magee</span>') == 1
    assert html.count('<span class="trow__name">Seminary</span>') == 1


def test_bracket_page_has_every_game_positioned_with_breadcrumbs():
    """Title, breadcrumbs, the snapshot line, and every game in its slot, readable without JavaScript."""
    html = bracket_body(3, BRACKET, BRACKET_CTX, "2026 season · Through Week 8")
    assert breadcrumb_nav(bracket_trail(3)) in html and '<h1 class="title">Class 3A Bracket</h1>' in html
    assert html.count('class="tslot"') == len(BRACKET)
    assert "translateY(0px)" in html and f"translateY({PITCH:g}px)" in html
    assert "Raleigh" in html and "Bay Springs" in html and "Championship Game" in html
    assert '<span class="visually-hidden">First Round, One spot set: </span>' in html
    assert bracket_body(3, [], BRACKET_CTX, "x") == ""


def test_a_round_button_is_named_by_its_words_on_screen_then_the_round():
    """A phone's round buttons read "R1" on screen: their name starts with that ("R1: First Round"), so a
    voice command of what's shown finds them, and a screen reader still hears the round."""
    html = bracket_body(3, BRACKET, BRACKET_CTX, "x")
    assert 'title="First Round">R1<span class="visually-hidden">: First Round</span></button>' in html
    assert 'class="round-tabs__item" data-round-jump="0" aria-current="true" title=' in html


def test_a_finished_bracket_names_its_champion_under_the_trophy():
    """The trophy, the season and class, the champion and the championship game; nothing until it's played."""
    final = {"winner": "Raleigh", "loser": "Mize", "winner_score": 12, "loser_score": 6}
    html = bracket_body(3, BRACKET, {**BRACKET_CTX, "results": {"final": final}, "season": 2025}, "x")
    assert '<section class="champion" aria-label="State champion"><svg class="trophy"' in html
    assert '<p class="champion__label">2025 Class 3A State Champion</p>' in html
    assert '<p class="champion__game">Beat Mize 12–6 in the Championship Game</p>' in html
    assert "Raleigh" in html[html.index("champion__team") :]
    assert static_pages_module.plaque(3) in html  # the trophy's own class
    assert "champion" not in bracket_body(3, BRACKET, {**BRACKET_CTX, "season": 2026}, "x")


def test_the_championship_game_card_says_where_its_played_and_the_projected_champion():
    """Under the final's card: the venue, then (Projected odds, before it's played) the likeliest champion."""
    venue = {"name": "Davis Wade Stadium", "city": "Starkville, MS"}
    games = [dict(g) for g in BRACKET]
    final = next(g for g in games if g["id"] == "final")
    final["side_a"] = {**final["side_a"], "occupants": [
        {"team": "Raleigh", "p_reach": 0.5, "p_reach_weighted": 0.6, "is_locked": False, "p_champion": 0.25, "p_champion_weighted": 0.31},
    ]}  # fmt: skip
    html = bracket_body(3, games, {**BRACKET_CTX, "venue": venue}, "x")
    note = html[html.index('<div class="tfinal">') :]
    assert note.startswith('<div class="tfinal"><p class="tfinal__venue">Davis Wade Stadium • Starkville</p>')
    assert "Projected champion:</span> <span class=\"champ-line__team\"><strong>Raleigh</strong> · 31%</span>" in note
    tossup = bracket_body(3, games, {**BRACKET_CTX, "mode": "tossup", "venue": venue}, "x")
    assert "Projected champion" not in tossup and "Davis Wade Stadium • Starkville" in tossup
    banner = bracket_body(
        3,
        games,
        {
            **BRACKET_CTX,
            "venue": venue,
            "season": 2025,
            "results": {"final": {"winner": "Raleigh", "loser": "Mize", "winner_score": 12, "loser_score": 6}},
        },
        "x",
    )
    assert "in the Championship Game at Davis Wade Stadium in Starkville</p>" in banner
    assert "Projected champion" not in banner


def test_front_page_has_every_classs_standings_bracket_and_regions_under_the_helmet():
    """Three rows of seven buttons, each saying what it opens; the same markup as landing.js's classGrid."""
    from backend.helpers.static_pages import class_grid

    grid = class_grid()
    assert grid.count('class="landing-classes__item"') == 21
    assert '<a class="landing-classes__item" href="/maps/regions/5a">5A<span class="visually-hidden"> region maps</span></a>' in grid
    assert (
        '<a class="landing-classes__item" href="/standings/3a">3A<span class="visually-hidden"> standings</span></a>'
        in grid
    )
    assert (
        '<a class="landing-classes__item" href="/brackets/7a">7A<span class="visually-hidden"> brackets</span></a>'
        in grid
    )
    body = landing_body(None, {})
    assert body.index("landing-helmet") < body.index("landing-classes") < body.index("About the site")
    js = (Path(__file__).resolve().parents[3] / "nginx" / "html" / "static" / "js" / "landing.js").read_text()
    assert 'class="landing-classes__item" href="${path(c)}">${c}A<span class="visually-hidden">' in js


# ---------------------------------------------------------------- scenario previews
# Mirrors nginx/tests/scenarios.test.mjs, so the front page's examples pick the same cards the region page shows.


def _cond(w, l):
    """One alternative: *w* beats *l*."""
    return [[{"type": "game_result", "school": w, "opponent": l}]]


def _seed(value, groups):
    """A team path to seed *value*, under *groups* of conditions."""
    return {"outcome": {"type": "seed", "value": value}, "conditions": groups}


def _playoffs(groups):
    """A team path to the playoffs (any seed), under *groups* of conditions."""
    return {"outcome": {"type": "playoffs"}, "conditions": groups}


UNCONDITIONAL = [[]]


def _odds(p1, p2, p3, p4, w=None):
    """Odds where the toss-up and projected columns differ."""
    ww = w or [p1, p2, p3, p4]
    return {
        "p1": p1, "p2": p2, "p3": p3, "p4": p4, "p_playoffs": p1 + p2 + p3 + p4,
        "p1_weighted": ww[0], "p2_weighted": ww[1], "p3_weighted": ww[2], "p4_weighted": ww[3],
        "p_playoffs_weighted": sum(ww),
    }  # fmt: skip


def test_outcome_cards_match_scenarios_js_for_the_2_7a_shape():
    """Mirrors scenarios.test.mjs: no card for an unconditional #1, then the playoff and seeding cards in order."""
    from backend.helpers.static_pages import outcome_cards

    teams = [
        {"school": "Oxford", "clinched": True, "odds": _odds(1, 0, 0, 0),
         "paths": [_seed(1, UNCONDITIONAL), _playoffs(UNCONDITIONAL)]},
        {"school": "Starkville", "clinched": True, "odds": _odds(0, 0, 0.5, 0.5),
         "paths": [_seed(3, _cond("Clinton", "MC")), _seed(4, _cond("MC", "Clinton")), _playoffs(UNCONDITIONAL)]},
        {"school": "MC", "odds": _odds(0, 0, 0.5, 0.146),
         "paths": [_seed(3, _cond("MC", "Clinton")), _seed(4, _cond("Clinton", "MC")), _playoffs(_cond("MC", "Clinton"))]},
        {"school": "Clinton", "odds": _odds(0, 0, 0, 0.354),
         "paths": [_seed(4, _cond("Clinton", "MC")), _playoffs(_cond("Clinton", "MC"))]},
        {"school": "Murrah", "eliminated": True, "odds": _odds(0, 0, 0, 0),
         "paths": [{"outcome": {"type": "eliminated"}, "conditions": UNCONDITIONAL}]},
    ]  # fmt: skip
    g = outcome_cards(teams, "tossup")
    assert g["title"] == []  # an unconditional #1 is a badge, not a card
    assert [c["title"] for c in g["playoffs"]] == [
        "MC makes the playoffs",
        "Clinton makes the playoffs as the #4 seed",
    ]
    assert [c["title"] for c in g["seeding"]] == [
        "Starkville finishes as the #3 seed",
        "Starkville finishes as the #4 seed",
        "MC finishes as the #3 seed",
        "MC finishes as the #4 seed",
    ]


def test_outcome_cards_title_elimination_and_order_match_scenarios_js():
    """Mirrors scenarios.test.mjs: title cards, an elimination card when it's the shorter way to say it, and title cards ordered by the mode's chance."""
    from backend.helpers.static_pages import outcome_cards

    mize = [{"school": "Mize", "odds": _odds(0.25, 0, 0, 0),
             "paths": [_seed(1, _cond("Mize", "Bay")), _playoffs(_cond("Mize", "Bay"))]}]  # fmt: skip
    g = outcome_cards(mize, "tossup")
    assert [c["title"] for c in g["title"]] == ["Mize wins the region"] and g["playoffs"] == []

    many = _cond("A", "B") + _cond("C", "D") + _cond("E", "F")
    nwr = [{"school": "NWR", "odds": _odds(0, 0.4, 0, 0.35), "paths": [
        _seed(2, _cond("NWR", "Pearl")), _seed(4, _cond("Pearl", "NWR")), _playoffs(many),
        {"outcome": {"type": "eliminated"}, "conditions": _cond("Brandon", "NWR")},
    ]}]  # fmt: skip
    assert [(c["title"], round(c["p"], 6)) for c in outcome_cards(nwr, "tossup")["playoffs"]] == [
        ("NWR is eliminated", 0.25)
    ]

    pair = [
        {"school": "A", "clinched": True, "odds": _odds(0.25, 0.75, 0, 0, [0.6, 0.4, 0, 0]),
         "paths": [_seed(1, _cond("A", "B")), _seed(2, _cond("B", "A")), _playoffs(UNCONDITIONAL)]},
        {"school": "B", "clinched": True, "odds": _odds(0.75, 0.25, 0, 0, [0.4, 0.6, 0, 0]),
         "paths": [_seed(1, _cond("B", "A")), _seed(2, _cond("A", "B")), _playoffs(UNCONDITIONAL)]},
    ]  # fmt: skip
    assert [c["team"] for c in outcome_cards(pair, "tossup")["title"]] == ["B", "A"]
    assert [(c["team"], c["p"]) for c in outcome_cards(pair, "projected")["title"]] == [("A", 0.6), ("B", 0.4)]


STRINGER = {
    "scenario_num": 2,
    "sub_label": "a",
    "title": "Stringer beats Richton by 8 or more AND Stringer's points margin and Lumberton's points margin combined total 10 or more"
    " AND Lumberton beats Magee",
    "game_winners": [{"winner": "Stringer", "loser": "Richton"}, {"winner": "Lumberton", "loser": "Magee"}],
    "conditions": [
        {"type": "game_result", "winner": "Stringer", "loser": "Richton", "min_margin": 8, "max_margin": None},
        {"type": "margin_condition", "add": [], "sub": [], "op": ">=", "threshold": 10},
        {"type": "game_result", "winner": "Lumberton", "loser": "Magee", "min_margin": 1, "max_margin": None},
    ],
    "outcomes": {"Lumberton": "2", "Stringer": "1", "Magee": "4", "Richton": "3", "Taylorsville": "5"},
}


def test_complete_scenario_cards_match_scenarios_js():
    """Mirrors scenarios.test.mjs: numbered by position, seeds in order, who's out, the conditions, and finishes merged."""
    from backend.helpers.static_pages import complete_scenario_cards

    [card] = complete_scenario_cards([STRINGER])
    assert card["label"] == "Scenario 1"  # numbered by position on the page
    assert [(s["seed"], s["team"]) for s in card["seeds"]] == [
        (1, "Stringer"),
        (2, "Lumberton"),
        (3, "Richton"),
        (4, "Magee"),
    ]
    assert card["out"] == ["Taylorsville"]
    [group] = card["groups"]
    assert [c["type"] for c in group] == ["game_result", "text", "game_result"]
    assert group[0]["min_margin"] == 8
    assert group[1]["description"] == "Stringer's points margin and Lumberton's points margin combined total 10 or more"

    [fallback] = complete_scenario_cards([{
        "scenario_num": 1, "sub_label": "", "title": "A beats B",
        "game_winners": [{"winner": "A", "loser": "B"}], "conditions": None, "outcomes": {"A": "1", "B": "2"},
    }])  # fmt: skip
    assert fallback["groups"] == [[{"type": "game_result", "school": "A", "opponent": "B", "required_result": "win",
                                    "min_margin": 1, "max_margin": None}]]  # fmt: skip

    def sc(num, title, outcomes):
        """A stored scenario in the older shape: *title* is "W beats L", with its outcomes."""
        w, l = title.split(" beats ")
        return {"scenario_num": num, "title": title, "outcomes": outcomes,
                "conditions": [{"type": "game_result", "winner": w, "loser": l, "min_margin": 1, "max_margin": None}]}  # fmt: skip

    x, y = {"A": "1", "B": "2"}, {"B": "1", "A": "2"}
    cards = complete_scenario_cards(
        [sc(1, "A beats B", x), sc(2, "B beats A", y), sc(2, "B beats C", y), sc(3, "B beats A", y),
         sc(3, "B beats C", y), sc(4, "C beats A", y)]
    )  # fmt: skip
    # One card per finish, like scenarios.js: every way to B-then-A once, joined by OR.
    assert [c["label"] for c in cards] == ["Scenario 1", "Scenario 2"]
    assert [f"{g[0]['school']} beats {g[0]['opponent']}" for g in cards[1]["groups"]] == [
        "B beats A",
        "B beats C",
        "C beats A",
    ]


def test_margin_text_matches_format_js():
    """Margin wording matches format.js's marginText: none for any margin, "by 8+", "by exactly 3", ranges."""
    from backend.helpers.static_pages import margin_text

    assert margin_text(1, None) == margin_text(None, None) == ""
    assert margin_text(8, None) == " by 8+"
    assert margin_text(3, 4) == " by exactly 3"
    assert margin_text(3, 7) == " by 3–6"


def _entry(open_teams, scenarios=True, bubble=True):
    """A region for pick_scenario_region with *open_teams* teams still able to win it, and with or without
    a team still able to make or miss the playoffs."""
    contender = _odds(0.5, 0, 0, 0) if bubble else _odds(0.5, 0.5, 0, 0)
    teams = [{"odds": contender} for _ in range(open_teams)] + [{"odds": _odds(0, 0, 0, 0)}]
    return {"standings": {"scenarios_available": scenarios, "teams": teams}, "mode": "tossup"}


def test_scenario_region_is_the_featured_one_when_its_title_is_open():
    """The scenario example is the featured region while its title is open, else its class's most open race, else the most open anywhere."""
    from backend.helpers.static_pages import pick_scenario_region

    regions = {(3, 5): _entry(1), (3, 6): _entry(2), (3, 7): _entry(3), (5, 1): _entry(4), (4, 2): _entry(5, False)}
    assert pick_scenario_region(regions, (3, 6)) == (3, 6)
    assert pick_scenario_region(regions, (3, 5)) == (3, 7)  # title decided: the most open race in its class
    assert pick_scenario_region(regions, (2, 1)) == (5, 1)  # nothing in its class: the most open anywhere
    assert pick_scenario_region(regions, None) == (5, 1)
    assert pick_scenario_region({(3, 5): _entry(1), (4, 2): _entry(5, False)}, (3, 5)) is None
    # One with a playoff spot still open too wins, so the playoff spots example has something to show.
    assert pick_scenario_region({(3, 6): _entry(4, bubble=False), (6, 2): _entry(2)}, (3, 6)) == (6, 2)


def _example():
    """Region 6-3A with its title, a playoff spot and seeding all still open, and three ways to finish."""
    teams = [
        {"school": "A", "odds": _odds(0.6, 0.4, 0, 0),
         "paths": [_seed(1, _cond("A", "B")), _seed(2, _cond("B", "A")), _playoffs(UNCONDITIONAL)], "clinched": True},
        {"school": "B", "odds": _odds(0.4, 0.6, 0, 0),
         "paths": [_seed(1, _cond("B", "A")), _seed(2, _cond("A", "B")), _playoffs(UNCONDITIONAL)], "clinched": True},
        {"school": "C", "odds": _odds(0, 0, 0, 0.3),
         "paths": [_seed(4, _cond("C", "D")), _playoffs(_cond("C", "D"))]},
    ]  # fmt: skip
    scenarios = [
        {"scenario_num": 1, "title": "A beats B", "outcomes": {"A": "1", "B": "2"},
         "conditions": [{"type": "game_result", "winner": "A", "loser": "B", "min_margin": 1, "max_margin": None}]},
        {"scenario_num": 2, "title": "B beats A", "outcomes": {"B": "1", "A": "2"},
         "conditions": [{"type": "game_result", "winner": "B", "loser": "A", "min_margin": 1, "max_margin": None}]},
        {"scenario_num": 3, "title": "B beats A by 9+", "outcomes": {"B": "1", "A": "2"},
         "conditions": [{"type": "game_result", "winner": "B", "loser": "A", "min_margin": 9, "max_margin": None}]},
    ]  # fmt: skip
    return {"clazz": 3, "region": 6, "stamp": STAMP, "mode": "tossup",
            "scenario_payload": {"scenarios_available": True, "teams": teams, "scenarios": scenarios}}  # fmt: skip


def test_front_page_shows_each_scenario_kind_linking_to_its_section():
    """Each scenario preview shows its kind's cards, in order, linking to the region's scenarios section."""
    from backend.helpers.static_pages import scenario_previews

    out = scenario_previews(_example(), {})
    assert "two likeliest champions of Region 6-3A" in out["title"]
    assert 'href="/standings/3a/6#scen-title"' in out["title"] and "A wins the region" in out["title"]
    assert out["title"].index("A wins the region") < out["title"].index("B wins the region")
    assert (
        "B finishes as the #2 seed" in out["seeding"]
        and 'Open Region 6-3A<span class="visually-hidden">: seeding scenarios</span></span></a>' in out["seeding"]
        and "aria-label" not in out["seeding"].split('class="landing-preview__frame"')[0]
    )
    assert "Region 6-3A can still finish 2 ways. Here are the first two:" in out["unique"]
    assert 'href="/standings/3a/6#all-scen-title"' in out["unique"]
    assert "Scenario 2" in out["unique"] and "Scenario 3" not in out["unique"]
    assert STAMP in out["unique"]
    assert "the last playoff spots in Region 6-3A:" in out["playoffs"]
    assert "C makes the playoffs as the #4 seed" in out["playoffs"]
    assert (
        '<div class="scenario-group"><h3 class="sub-title">Playoff spots</h3><div class="scenario-grid">'
        in out["playoffs"]
    )

    body = landing_body(None, {}, _example())
    assert body.index("Region title scenarios") < body.index("two likeliest champions")
    assert body.index("Unique region scenarios") < body.index("can still finish 2 ways")
    order = ["Region title scenarios", "Playoff spot scenarios", "Team seeding scenarios", "Unique region scenarios"]
    assert [body.index(t) for t in order] == sorted(body.index(t) for t in order)  # the region page's order
    assert scenario_previews(None, {}) == {"title": "", "playoffs": "", "seeding": "", "unique": ""}
    unavailable = {**_example(), "scenario_payload": {"scenarios_available": False}}
    assert scenario_previews(unavailable, {}) == {"title": "", "playoffs": "", "seeding": "", "unique": ""}


def test_after_the_season_the_examples_say_how_things_stood_going_into_the_final_week():
    """After the season the previews say they're how things stood going into the final week."""
    from backend.helpers.static_pages import scenario_previews

    out = scenario_previews({**_example(), "final": True}, {})
    assert (
        "what had to happen for the two likeliest champions of Region 6-3A going into its final week:" in out["title"]
    )
    assert "what decided the last playoff spots in Region 6-3A going into its final week:" in out["playoffs"]
    assert "Here’s what would put teams in Region 6-3A at a particular seed:" in out["seeding"]
    assert "Going into its final week, Region 6-3A could finish 2 ways. Here are the first two:" in out["unique"]


def test_final_week_eve_is_the_day_before_the_last_weeks_first_game():
    """The final week's eve is the day before that week's first game."""
    from backend.prefect.share_assets_pipeline import final_week_eve

    dates = [
        {"date": "2026-10-23", "kind": "games", "week": 10},
        {"date": "2026-10-29", "kind": "games", "week": 11},
        {"date": "2026-10-30", "kind": "games", "week": 11},
    ]
    assert final_week_eve(date(2026, 10, 30), dates) == date(2026, 10, 28)
    assert final_week_eve(date(2026, 11, 2), dates) == date(2026, 10, 28)  # a makeup game counts in its week


def test_after_the_season_the_pipeline_reads_the_regions_before_their_final_week(tmp_path):
    """Nothing is open once every region game is played, so the examples come from the eve of the last week."""
    done = {**_region(), "remaining_games": [], "teams": [{**t, "odds": _odds(1, 0, 0, 0)} for t in TEAMS[:1]]}
    eve = _region(scenarios_available=True, as_of_date="2026-10-08")
    api = {
        "/seasons": [{"season": 2026}],
        "/teams?season=2026": [],
        "/standings/3?season=2026": {"as_of_date": "2026-10-17", "regions": [{"region": 6, "teams": TEAMS}]},
        "/seasons/2026/dates?class=3": {"dates": DATES},
        "/standings/3/6?season=2026": done,
        "/standings/3/6?season=2026&date=2026-10-15": eve,
        "/standings/3/6?season=2026&date=2026-10-15&include_team_scenarios=true": _example()["scenario_payload"],
        "/standings/3/6?season=2026&date=2026-09-30": {**_region(), "key_insights": INSIGHTS, "remaining_games": [{}] * 9},
        "/games?season=2026&class=3&region=6": [
            {"team_a": f"T{day}{n}", "team_b": f"U{day}{n}", "date": f"2026-10-{day:02d}", "is_region_game": True}
            for day in (3, 9, 16) for n in range(3)
        ],
    }  # fmt: skip
    build_share_assets(api.get, tmp_path, "https://mshsfootball.com", date(2026, 10, 17))
    site = (tmp_path / "body" / "site.html").read_text()
    assert "going into its final week" in site and "#all-scen-title" in site
    # And the "settles a spot" example from the last week eve with 7-10 left: Sept 30, with 9.
    assert "Earlier in the season, with 9 region games left in Region 6-3A" in site


INSIGHTS = [
    {"insight_type": "eliminated_if", "team": "Murrah", "seed": None, "rendered": "",
     "conditions": [{"winner": "Starkville", "loser": "Terry", "min_margin": 1, "max_margin": None}]},
    {"insight_type": "already_clinched", "team": "Oxford", "conditions": [], "rendered": ""},
    {"insight_type": "clinch_seed", "team": "Taylorsville", "seed": 1, "rendered": "",
     "conditions": [{"winner": "Taylorsville", "loser": "Stringer", "min_margin": 8, "max_margin": None}]},
    {"insight_type": "eliminated_if", "team": "Murrah", "seed": None, "rendered": "",
     "conditions": [{"winner": "Terry", "loser": "Murrah", "min_margin": 1, "max_margin": None}]},
]  # fmt: skip


def test_insight_cards_match_scenarios_js():
    """Mirrors scenarios.test.mjs: one card per insight, its conditions as chips, two ways joined by OR."""
    from backend.helpers.static_pages import insight_cards

    cards = insight_cards(INSIGHTS)
    assert [c["title"] for c in cards] == ["Taylorsville clinches the region", "Murrah is eliminated"]
    assert cards[0]["groups"][0][0]["min_margin"] == 8 and cards[0]["p"] is None
    assert len(cards[1]["groups"]) == 2  # two ways to the same outcome, joined by OR
    assert cards[1]["groups"][1][0] == {"type": "game_result", "school": "Terry", "opponent": "Murrah",
                                        "required_result": "win", "min_margin": 1, "max_margin": None}  # fmt: skip


def _far_out(cards=True, scenarios=False):
    """A region still too far out for full scenarios, with or without results that settle a spot."""
    standings = {"scenarios_available": scenarios, "key_insights": INSIGHTS if cards else [],
                 "remaining_games": [{}] * 8}  # fmt: skip
    return {"standings": standings, "stamp": STAMP, "mode": "tossup"}


def test_settled_spot_example_is_a_region_still_far_out():
    """The settles-a-spot example is a region still too far out for full scenarios, with cards to show."""
    from backend.helpers.static_pages import insight_preview, pick_insight_region

    regions = {(3, 6): _far_out(), (3, 7): _far_out(scenarios=True), (4, 1): _far_out(cards=False)}
    assert pick_insight_region(regions, (3, 7)) == (3, 6)  # full scenarios replace these cards on its page
    assert pick_insight_region({(4, 1): _far_out(cards=False)}, None) is None
    html = insight_preview({**_far_out(), "clazz": 3, "region": 6}, {})
    assert "Region 6-3A still has 8 region games left, too many for full scenarios" in html
    assert 'href="/standings/3a/6#scen-title"' in html and "Taylorsville clinches the region" in html
    assert "Full scenarios appear once five or fewer region games remain; 8 are left." in html
    earlier = insight_preview({**_far_out(), "clazz": 3, "region": 6, "earlier": True}, {})
    assert "Earlier in the season, with 8 region games left in Region 6-3A, these results would settle" in earlier
    assert insight_preview(None, {}) == ""
    body = landing_body(None, {}, _example(), {**_far_out(), "clazz": 3, "region": 6})
    assert body.index("Results that settle a spot") < body.index("too many for full") < body.index("Region title")


def test_insight_week_eve_is_the_last_with_seven_to_ten_games_left():
    """The insight example's date is the last past eve with seven to ten region games left."""
    from backend.prefect.share_assets_pipeline import insight_week_eve

    dates = [{"date": f"2026-10-{d:02d}", "kind": "games", "week": w} for w, d in ((8, 2), (9, 9), (10, 16), (11, 23))]
    games = [date(2026, 10, d) for d in (2, 2, 2, 9, 9, 9, 16, 16, 16, 23, 23, 23)]
    # Before week 9: 9 left; before week 10: 6 left. So the eve of week 9.
    assert insight_week_eve(games, dates, date(2026, 10, 30)) == date(2026, 10, 8)
    assert insight_week_eve(games, dates, date(2026, 10, 8)) is None  # only past eves; 12 left on Oct 1
    assert insight_week_eve(games[:6], dates, date(2026, 10, 30)) is None  # never had more than 6 left


def test_pictures_without_odds_leave_the_odds_mode_out_of_their_provenance():
    """Previews with odds carry the odds mode in their provenance; those without (complete scenarios, insights) leave it out."""
    from backend.helpers.share_cards import provenance
    from backend.helpers.static_pages import insight_preview, scenario_previews

    assert provenance(date(2026, 10, 9), DATES, None, date(2026, 10, 14)) == "Through Week 8 · Oct 9"
    plain = "2026 season · Through Week 8 · Oct 9"
    out = scenario_previews({**_example(), "plain_stamp": plain}, {})
    assert STAMP in out["title"] and STAMP in out["playoffs"] and STAMP in out["seeding"]  # these show odds
    assert plain in out["unique"] and "Projected" not in out["unique"]  # complete scenarios have none
    settled = insight_preview({**_far_out(), "plain_stamp": plain, "clazz": 3, "region": 6}, {})
    assert plain in settled and "Projected" not in settled


def test_complete_scenario_cards_or_groups_and_ties_match_scenarios_js():
    """Mirrors scenarios.test.mjs: alternatives become OR groups; a tie left open is one unordered row."""
    from backend.helpers.static_pages import complete_scenario_cards, outcome_scenario_card

    tiebreak = {"type": "tiebreak_decision", "description": "Point differential in games among A, B and C: A best"}
    [card] = complete_scenario_cards([{
        "scenario_num": 1, "sub_label": "a", "title": "ignored", "game_winners": [{"winner": "A", "loser": "B"}],
        "condition_groups": [
            [{"type": "game_result", "winner": "A", "loser": "B", "min_margin": 1, "max_margin": 8}],
            [{"type": "game_result", "winner": "A", "loser": "B", "min_margin": 1, "max_margin": None}, tiebreak],
        ],
        "outcomes": {"A": "1", "B": "2", "C": "3", "D": "4", "E": "5"},
        "open_groups": [{"step": 5, "teams": ["B", "C", "D"], "description": "..."}],
    }])  # fmt: skip
    assert len(card["groups"]) == 2 and card["groups"][1][1] == {"type": "text", "description": tiebreak["description"]}
    assert card["seeds"] == [
        {"team": "A", "seed": 1},
        {"seed": "2–4", "teams": ["B", "C", "D"], "note": "Order decided by fewest total points allowed in region games. Teams that remain tied start the tiebreakers over among themselves, and a coin flip decides if they're tied on every other tiebreaker."},
    ]  # fmt: skip
    assert card["out"] == ["E"]
    html = outcome_scenario_card(card, {})
    assert '<li class="outcome__tie"><span class="outcome__seed">2–4</span>' in html
    assert "a coin flip decides if they&#39;re tied on every other tiebreaker.</span>" in html

    [straddle] = complete_scenario_cards([{
        "scenario_num": 1, "sub_label": "", "title": "A beats B", "game_winners": [{"winner": "A", "loser": "B"}],
        "outcomes": {"A": "1", "B": "2", "C": "3", "D": "4", "E": "5"},
        "open_groups": [{"step": 3, "teams": ["D", "E"], "description": "..."}],
    }])  # fmt: skip
    assert straddle["seeds"][3]["note"].startswith("1 of these 2 make the playoffs. Order decided by the tiebreaker")
    assert straddle["out"] == ["the rest of the tie"]


def test_complete_scenario_cards_say_shared_conditions_once():
    """Mirrors scenarios.test.mjs: what every alternative shares is pulled out, said once before AND ONE OF."""
    from backend.helpers.static_pages import complete_scenario_cards, outcome_scenario_card

    def win(w, l, lo=1, hi=None):
        """A stored game-result condition: *w* beats *l* by *lo* to *hi*."""
        return {"type": "game_result", "winner": w, "loser": l, "min_margin": lo, "max_margin": hi}

    [card] = complete_scenario_cards([{
        "scenario_num": 1, "sub_label": "a", "title": "", "game_winners": [],
        "condition_groups": [[win("A", "B"), win("C", "D", 1, 8)], [win("A", "B"), win("C", "D", 10)]],
        "outcomes": {"A": "1", "B": "2", "C": "3", "D": "4"},
    }])  # fmt: skip
    assert [c["school"] for c in card["common"]] == ["A"]
    assert [[(c["school"], c["min_margin"]) for c in g] for g in card["groups"]] == [[("C", 1)], [("C", 10)]]
    html = outcome_scenario_card(card, {})
    # The alternatives sit inside the box, after the shared conditions.
    box = html.index('<div class="oneof" role="group" aria-label="And one of">')
    assert '<span class="oneof__label" aria-hidden="true">AND ONE OF</span>' in html[box:]
    assert html.index('class="or"') > box


def test_why_blocks_and_explanation_match_scenarios_js():
    """Mirrors scenarios.test.mjs (whyBlocks): each tie's teams and places, the results it holds for, and its steps;
    the pre-rendered card shows them in a closed disclosure, escaped."""
    from backend.helpers.static_pages import complete_scenario_cards, outcome_scenario_card, why_blocks

    explanation = [
        {"teams": ["Tupelo Christian", "Smithville"], "places": [1, 2], "steps": ["Head-to-head: Tupelo Christian beats Smithville."], "when": []},
        {
            "teams": ["Biggersville", "Tupelo Christian", "Smithville"], "places": [1, 2, 3], "steps": ["s1", "s2 & <b>"],
            "when": [[{"winner": "Smithville", "loser": "Biggersville"}], [{"winner": "A", "loser": "B"}, {"winner": "C", "loser": "D"}]],
        },
    ]  # fmt: skip
    assert why_blocks(explanation) == [
        {"title": "Tupelo Christian and Smithville, tied for 1st and 2nd", "when": None, "steps": ["Head-to-head: Tupelo Christian beats Smithville."]},
        {
            "title": "Biggersville, Tupelo Christian and Smithville, tied for 1st–3rd",
            "when": "If Smithville beats Biggersville, or A beats B and C beats D",
            "steps": ["s1", "s2 & <b>"],
        },
    ]  # fmt: skip
    assert why_blocks(None) == []  # snapshots stored before explanations
    sc = {"scenario_num": 1, "sub_label": "", "game_winners": [{"winner": "A", "loser": "B"}],
          "outcomes": {"A": "1", "B": "2"}, "explanation": explanation}  # fmt: skip
    [card] = complete_scenario_cards([sc])
    html = outcome_scenario_card(card, {})
    assert '<details class="outcome__why"><summary><svg class="outcome__explain-icon"' in html and "</svg>Explanation</summary>" in html
    assert "<li>s2 &amp; &lt;b&gt;</li>" in html and '<p class="why-tie__when">If Smithville beats Biggersville' in html
    [plain] = complete_scenario_cards([{**sc, "explanation": []}])
    assert "outcome__why" not in outcome_scenario_card(plain, {})


class TestReadability:
    """Headings, captions and labels the pre-rendered pages share with the app (FRONTEND.md)."""

    def test_region_table_says_its_odds_mode_and_where_the_other_seeds_are(self):
        """The caption shows the mode over the odds columns; narrow screens drop 2nd–4th (``col-mid``) and say
        where they went, as app.js's ``standingsTable`` does."""
        for mode, name in (("projected", "Projected"), ("tossup", "Toss-up")):
            body = region_body(3, 6, _region(), STAMP, mode, {})
            caption = re.search(r"<caption>(.*?)</caption>", body).group(1)
            assert f'<span class="mode mode--{mode}">' in caption and f"{name} odds</span>" in caption
        body = region_body(3, 6, _region(), STAMP, "projected", {})
        head = re.search(r"<thead>(.*?)</thead>", body).group(1)
        assert head.count("col-odds col-mid") == 3
        row = re.search(r"<tbody><tr.*?</tr>", body).group(0)
        assert row.count("col-odds col-mid") == 3
        assert '<p class="table-hint muted">Select a team to see its odds of every seed.</p>' in body

    def test_class_tables_say_their_odds_mode(self):
        """Each region block's table carries the mode, like the region page's."""
        body = class_body(3, {"regions": [{"region": 6, "teams": TEAMS}]}, STAMP, "tossup", {})
        assert "standings and toss-up odds</span>" in body
        assert '<span class="mode mode--tossup">' in body

    def test_bracket_round_titles_sit_under_the_page_title(self):
        """Rounds are h2s under the page's h1, so the heading outline doesn't skip a level."""
        html = bracket_body(3, BRACKET, BRACKET_CTX, STAMP)
        assert '<h2 class="tcol__title">First Round</h2>' in html
        assert '<h3 class="tcol__title">' not in html

    def test_scenario_cards_take_their_heading_level(self):
        """A card's heading is one below the heading it sits under (components.js's ``level``)."""
        card = {"title": "Raleigh clinches the region", "team": "Raleigh", "groups": [], "p": None}
        assert '<h4 class="scenario__title">' in static_pages_module.scenario_card(card, {})
        assert '<h3 class="scenario__title">' in static_pages_module.scenario_card(card, {}, level=3)
        outcome = {"label": "Scenario 1", "seeds": [], "out": [], "groups": []}
        assert '<h3 class="scenario__title">Scenario 1</h3>' in static_pages_module.outcome_scenario_card(
            outcome, {}, level=3
        )

    def test_every_sheet_side_says_where_it_comes_from(self):
        """Later rounds name their feeders over the list too, now that the sheet has no separate summary of
        the sides (app.js's ``bracketSide``)."""
        side = _side([(1, 1), (2, 4)], [("Raleigh", 0.6, False), ("Mize", 0.4, False)])
        html = static_pages_module._sheet_side({"side_a": side}, "a", None, BRACKET_CTX)
        assert '<p class="bside__label">Region 1 #1 Seed or Region 2 #4 Seed</p>' in html


def test_the_front_page_shows_a_region_map_once_there_are_regions():
    """A "Maps" section with the class's map (light and dark) linking to its Regions page; without the
    other views' images, nothing more."""
    body = landing_body(None, {}, regions_example={"clazz": 5, "season": 2027})
    assert ">Maps</h2>" in body
    assert 'href="/maps/regions/5a"' in body
    assert "/static/regions/2027/5a-light.png" in body and "/static/regions/2027/5a-dark.png" in body
    assert "Compare" not in body and "Timeline" not in body and "Counties" not in body
    assert ">Maps</h2>" not in landing_body(None, {})


def test_the_front_pages_maps_section_shows_each_view():
    """Compare, Timeline and Counties, each a subsection with its image (light and dark) linking to the
    view; the timeline's image at its own size."""
    compare = {"season": 2027, "pair": "2026 vs. 2027 and 2028"}
    example = {"clazz": 5, "season": 2026, "compare": compare, "timeline": (2160, 1670), "county": "Jefferson Davis"}
    body = landing_body(None, {}, regions_example=example)
    assert ">Compare</h3>" in body and ">Timeline</h3>" in body and ">Counties</h3>" in body
    assert 'href="/maps/regions/5a/compare"' in body and "/static/regions/2027/compare/5a-dark.png" in body
    assert "Compare 5A’s regions<span class=\"visually-hidden\">: 2026 vs. 2027 and 2028</span>" in body
    assert 'href="/maps/regions/5a/timeline"' in body
    assert 'src="/static/regions/timeline/5a-light.png" width="1080" height="835"' in body
    assert 'href="/maps/counties/jefferson-davis"' in body
    assert "/static/regions/2026/county/jefferson-davis-light.png" in body
    assert ">Open Jefferson Davis County<span class=\"visually-hidden\">: its MHSAA schools</span></span>" in body
    # The county's image as its header over its middle: two pieces of the one image.
    county = body[body.index('href="/maps/counties/jefferson-davis"') :]
    assert county.index('class="landing-preview__head"') < county.index('class="landing-preview__middle"')
    assert county.count("/static/regions/2026/county/jefferson-davis-light.png") == 2


def test_a_helmet_mark_asks_for_its_size():
    """A helmet's artwork is fetched at the size the mark shows (components.js sizedImage), not the upload's."""
    from backend.helpers.static_pages import _mark, sized_image

    assert sized_image("https://example.com/h.png", 96) == "https://example.com/h.png"
    r2 = "https://images.unisdatabase.com/engine/helmets/33/speed/right/aaaa1111/original.png"
    sized = r2.replace("original.png", "96.webp")
    assert sized_image(r2, 96) == sized
    assert sized_image(r2, 320) == r2.replace("original.png", "320.webp")
    assert sized_image(r2, 1000) == r2
    assert f'src="{sized}"' in _mark("Raleigh", {"helmet_url": r2})


def test_the_championships_designated_home_team_is_listed_last_at_its_neutral_site():
    """The championship is "vs" at a neutral site, but its designated home team (the North's in even years,
    the South's in odd years) goes last, as app.js's gameOrder puts it; without a season, as before."""
    from backend.helpers.static_pages import _game_order, championship_home

    final = next(g for g in BRACKET if g["id"] == "final")
    assert (championship_home(2026), championship_home(2025)) == ("a", "b")
    assert _game_order(final, "neutral", 2026) == (["b", "a"], "vs")
    assert _game_order(final, "neutral", 2025) == (["a", "b"], "vs")
    assert _game_order(final, "neutral") == (["a", "b"], "vs")


def test_a_helmet_set_for_a_game_marks_the_team_in_that_game_only():
    """with_game_helmets keys a team as drawn in one game "school|opponent" (bracket.js's gameHelmets); the
    tree's cards use it once both teams are known."""
    from backend.helpers.static_pages import _tree_row, team_in_game, with_game_helmets

    teams = with_game_helmets(
        {"Raleigh": {"school": "Raleigh", "helmet_url": "https://x/maroon.png"}},
        [{"school": "Raleigh", "opponent": "Mize", "helmet_url": "https://x/white.png", "helmet_left_url": None, "helmet_right_url": "https://x/white.png"}],
    )
    assert team_in_game(teams, "Raleigh", "Mize")["helmet_url"] == "https://x/white.png"
    assert team_in_game(teams, "Raleigh", "Magee")["helmet_url"] == "https://x/maroon.png"
    assert team_in_game(teams, "Raleigh", None)["helmet_url"] == "https://x/maroon.png"
    ctx = {**BRACKET_CTX, "teams": teams}
    played = {"winner": "Raleigh", "loser": "Mize", "winner_score": 35, "loser_score": 7}
    assert "white.png" in _tree_row(BRACKET[0], "a", played, "", ctx)
    assert "maroon.png" in _tree_row(BRACKET[0], "a", None, "", ctx)  # Mize isn't sure to be there yet


def test_a_game_helmet_whose_artwork_cant_be_had_leaves_the_usual_helmet(monkeypatch):
    """The share pipeline's teams: a game's helmet it can't download is left out, so the team keeps its
    usual artwork rather than falling back to the plain helmet."""
    from backend.helpers import marks
    from backend.prefect import share_assets_pipeline as pipeline

    monkeypatch.setattr(marks, "fetch_art", lambda url: url == "https://x/white.png")
    teams = {"Raleigh": {"school": "Raleigh", "helmet_url": "https://x/maroon.png"}}
    helmets = [
        {"school": "Raleigh", "opponent": "Mize", "helmet_url": "https://x/white.png"},
        {"school": "Raleigh", "opponent": "Magee", "helmet_url": "helmets/right/broken"},
    ]
    out = pipeline._game_teams(teams, {"game_helmets": helmets})
    assert out["Raleigh|Mize"]["helmet_url"] == "https://x/white.png"
    assert "Raleigh|Magee" not in out and out["Raleigh"]["helmet_url"] == "https://x/maroon.png"


# ------------------------------------------------------- the front page's state champions

CHAMP_TEAMS = {
    "Tupelo": {"school": "Tupelo", "mascot": "Golden Wave", "helmet_left_url": "https://x/t-l/original.png", "helmet_right_url": "https://x/t-r/original.png"},
    "Brandon": {"school": "Brandon", "helmet_left_url": "https://x/b-l/original.png", "helmet_right_url": "https://x/b-r/original.png"},
    "Heidelberg": {"school": "Heidelberg", "mascot": "Oilers", "helmet_right_url": "https://x/h-r/original.png"},
    "East Webster": {"school": "East Webster", "color_variants": {"primary": {"raw": "#123456"}}, "secondary_color_hex": "#FFFFFF"},
}
STADIUM = {"name": "Davis Wade Stadium", "city": "Starkville, MS"}


def _champions(**over):
    """Two championships: 2A played, 7A not yet (kicks off Dec 5, 7:00 PM in Mississippi)."""
    games = [
        {"clazz": 2, "north": "East Webster", "south": "Heidelberg", "kickoff": "2026-12-04T22:00:00Z", "venue": STADIUM,
         "result": {"winner": "Heidelberg", "loser": "East Webster", "winner_score": 44, "loser_score": 15}},
        {"clazz": 7, "north": "Tupelo", "south": "Brandon", "kickoff": "2026-12-06T01:00:00Z", "venue": STADIUM, "result": None},
    ]
    return {"season": 2026, "games": games, "teams": CHAMP_TEAMS, "today": date(2026, 12, 5), "past": False, **over}


def test_the_champions_section_names_each_champion_with_its_helmet_top_class_first():
    from backend.helpers.static_pages import champions_section

    html = champions_section(_champions(), "wide")
    assert html.index("Class 7A") < html.index("Class 2A")
    assert '<h2 class="landing-heading" id="champs-wide">2026 State Champions</h2>' in html
    assert "Davis Wade Stadium, Starkville · Dec 4–5" in html
    two = html.split("<li>")[-1]  # 2A's card, the last
    assert "Heidelberg <span class=\"champs__mascot\">Oilers</span>" in two and "Beat East Webster" in two
    assert '<span class="nowrap">44–15</span>' in two and "h-r/320.webp" in two and 'class="trophy"' in two
    assert 'href="/brackets/2a"' in two


def test_a_championship_not_yet_played_shows_both_helmets_home_team_right_and_its_kickoff():
    """2026 is even: the North's team (Tupelo) is the designated home team, its helmet on the right, facing left."""
    from backend.helpers.static_pages import champions_section

    seven = champions_section(_champions(), "narrow").split("Class 2A")[0]
    assert seven.index("b-r") < seven.index("t-l") and "t-r" not in seven
    assert 'Brandon <span class="champs__vs">vs</span> Tupelo' in seven
    assert 'Sat, Dec 5 · <span class="nowrap">7:00 PM</span>' in seven and "CT" not in seven
    # Drawn the day after without a score: it says so rather than a kickoff that's past.
    later = champions_section(_champions(today=date(2026, 12, 6)), "narrow").split("Class 2A")[0]
    assert "Final score to come" in later and "7:00 PM" not in later


def test_a_team_without_artwork_gets_a_helmet_in_its_colors_facing_the_right_way():
    from backend.helpers.static_pages import _champs_helmet

    left = _champs_helmet("East Webster", CHAMP_TEAMS["East Webster"], "left", 80, "champs__mini")
    right = _champs_helmet("East Webster", CHAMP_TEAMS["East Webster"], "right", 80, "champs__mini")
    assert left.count("matrix(-1 0 0 1 200 0)") == 1 and "matrix(" not in right  # the helmet, not its letters
    for html in (left, right):
        assert "champs__plain" in html and html.index('svg#E1"') < html.index('svg#W2"')
    assert _champs_helmet("Nobody", None, "right", 80, "champs__mini") == ""


def test_a_past_seasons_champions_link_to_that_seasons_brackets_and_nothing_shows_without_any():
    from backend.helpers.static_pages import champions_section

    assert 'href="/brackets/2a/2026"' in champions_section(_champions(past=True), "wide")
    assert champions_section(None, "wide") == "" and champions_section(_champions(games=[]), "wide") == ""


def test_the_front_page_has_the_champions_over_both_columns_and_under_the_welcomes_helmet():
    body = landing_body(None, {}, champions=_champions())
    assert body.index("champs--wide") < body.index('class="landing-intro"')
    narrow = body.index("champs--narrow")
    assert body.index('class="landing-helmet"') < narrow < body.index('class="landing-classes"')
    assert "champs" not in landing_body(None, {})


def _api(season_rows, results=None, teams=None):
    """A /championships, /bracket and /teams stand-in: *season_rows* {season: [(class, kickoff)]},
    *results* {(season, class): winner}, *teams* {season: [names]}."""

    def fetch(path):
        if path.startswith("/championships"):
            s = int(path.split("=")[1])
            return [{"class_": c, "kickoff": k, "location": STADIUM} for c, k in season_rows.get(s, [])]
        if path.startswith("/bracket"):
            s, c = int(path.split("season=")[1].split("&")[0]), int(path.split("class=")[1])
            winner = (results or {}).get((s, c))
            final = {"north_participant": {"school": f"N{c}"}, "south_participant": {"school": f"S{c}"}}
            if winner:
                final["result"] = {"winner": {"school": winner}, "loser": {"school": "L"}, "winner_score": 7, "loser_score": 0}
            return {"bracket_layout": {"championship": final}, "game_helmets": []}
        if path.startswith("/teams"):
            s = int(path.split("=")[1])
            return [{"school": n} for n in (teams or {}).get(s, [])]
        return None

    return fetch


def test_the_champions_show_from_the_first_championship_kickoff_until_the_next_seasons_first_games():
    from backend.prefect.share_assets_pipeline import _champions

    rows = {2026: [(6, "2026-12-04T01:30:00Z"), (1, "2026-12-05T18:00:00Z")], 2025: [(3, "2025-12-06T18:00:00Z")]}
    played = {1: [{"kind": "games", "date": "2026-08-28"}]}
    # Championship week, before any kicks off: neither season (2026 has started, so not 2025's either).
    assert _champions(_api(rows), 2026, [2026, 2025], played, {}, date(2026, 12, 2)) is None
    # The first one's day (in Mississippi: 7:30 PM on Dec 3): 2026's, every class, the 6A game included.
    shown = _champions(_api(rows), 2026, [2026, 2025], played, {}, date(2026, 12, 3))
    assert shown["season"] == 2026 and not shown["past"] and [g["clazz"] for g in shown["games"]] == [1, 6]
    assert shown["games"][0]["north"] == "N1" and shown["games"][0]["result"] is None
    # A score before the kickoffs are known still shows it.
    early = _champions(_api({2026: [(6, None)]}, {(2026, 6): "Z"}), 2026, [2026], played, {}, date(2026, 12, 1))
    assert early["games"][0]["result"]["winner"] == "Z"
    # The next season, before its first games: the season before's, with that season's teams.
    summer = {2027: [(6, "2027-12-03T01:30:00Z")], **rows}
    before = {1: [{"kind": "season_start", "date": "2027-08-25"}, {"kind": "games", "date": "2027-08-27"}]}
    past = _champions(_api(summer, teams={2026: ["Tupelo"]}), 2027, [2027, 2026], before, {}, date(2027, 7, 1))
    assert past["season"] == 2026 and past["past"] and "Tupelo" in past["teams"]
    # Once its first games are played: nothing until its own championships.
    assert _champions(_api(summer), 2027, [2027, 2026], before, {}, date(2027, 8, 27)) is None


class TestHelmetAlt:
    def test_names_the_school_and_mascot(self):
        """A helmet's alt text names whose it is, for image search (components.js's helmetAlt)."""
        assert helmet_alt("South Panola", {"mascot": "Tigers"}) == "South Panola Tigers helmet"
        assert helmet_alt("Oxford", {"mascot": " "}) == "Oxford helmet"
        assert helmet_alt("Oxford", None) == "Oxford helmet"


def test_the_sitemap_lists_the_helmets_the_page_shows():
    """The helmet images, as the page sizes them: the marks' and the champions' (each champion's, or before
    its game both teams', the home team's facing left)."""
    teams = {"A": {"helmet_url": "https://images.unisdatabase.com/engine/a/original.png"}, "B": {}}
    assert helmet_images(["A", "B", "A"], teams) == ["https://images.unisdatabase.com/engine/a/96.webp"]
    images = champions_images(_champions())
    assert images and all(u.endswith(("/320.webp", "/160.webp")) for u in images)
    assert champions_images(None) == []


class TestShareShot:
    """The page's image to share at its foot, word for word as components.js's shareShot draws it."""

    def test_a_finished_bracket_names_the_title_game(self):
        final = {"winner": "South Panola", "loser": "Picayune", "winner_score": 34, "loser_score": 3}
        assert bracket_shot_text(2026, 6, final, played=True) == {
            "alt": "2026 MHSAA Class 6A football playoff bracket: South Panola beat Picayune 34–3 in the state championship.",
            "caption": "The 2026 Class 6A bracket with every round’s results through South Panola’s 34–3 state title "
            "win over Picayune. Share it or save it.",
        }
        assert (
            bracket_shot_text(2026, 3, None, odds=True, played=True)["caption"]
            == "The 2026 Class 3A bracket with the results so far and the Projected odds. Share it or save it."
        )

    def test_a_region_says_whether_its_standings_are_final(self):
        assert region_shot_text(2026, 6, 1, "A won the region.", True)["caption"] == (
            "Region 1-6A’s final standings: A won the region. Share it or save it."
        )
        assert region_shot_text(2026, 6, 1, None, False)["caption"] == "Region 1-6A’s standings. Share it or save it."

    def test_the_bracket_page_ends_with_its_image(self):
        ctx = {**BRACKET_CTX, "season": 2026, "as_of": "2026-11-07", "current": True}
        html = bracket_body(3, BRACKET, ctx, "x")
        assert html.endswith("</section></div>\n")
        assert '<h2 class="section-title share-shot__title" id="share-shot-title">Share this bracket</h2>' in html
        assert 'src="/static/bracket/2026/3a-all-odds-light.png?v=2026-11-07"' in html
        assert 'src="/static/bracket/2026/3a-all-odds-dark.png?v=2026-11-07"' in html
        assert 'download="class-3a-bracket-2026.png"' in html
        assert 'data-share-open="bracket"' in html
        # A past season's is drawn without odds; no date, no image.
        past = bracket_body(3, BRACKET, {**ctx, "season": 2025, "current": False}, "x")
        assert "/static/bracket/2025/3a-all-blank-light.png" in past
        assert 'download="class-3a-bracket-2025-blank.png"' in past
        assert "share-shot" not in bracket_body(3, BRACKET, {**BRACKET_CTX, "season": 2026}, "x")

    def test_the_region_page_ends_with_its_overview(self):
        html = region_body(3, 6, _region(), STAMP, "projected", {}, None, 2026)
        assert "Share this region" in html
        assert 'src="/static/region/2026/3a-6-overview-projected-light.png?v=2026-10-09"' in html
        assert 'download="region-6-3a-overview-2026.png"' in html
        assert "Region 6-3A’s standings: Raleigh clinches the region with a win over Seminary &lt;Friday&gt;." in html
        done = region_body(3, 6, _region(remaining_games=[]), STAMP, "tossup", {}, None, 2026)
        assert "Region 6-3A’s final standings" in done and "overview-tossup-dark.png" in done
        assert "share-shot" not in region_body(3, 6, _region(), STAMP, "projected", {})
