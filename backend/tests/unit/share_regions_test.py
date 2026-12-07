"""The Regions pages' files: each season's data, the page without JavaScript and its previews, and the
images to share, from ``/teams`` for each season a region file covers."""

import json
from datetime import date

import pytest
from PIL import Image, ImageDraw

import backend.prefect.share_regions as sr
from backend.helpers.region_pages import season_options


def _team(school, clazz, region, lat=33.5, lon=-89.8):
    """A school as ``/teams`` gives it."""
    return {"school": school, "class_": clazz, "region": region, "latitude": lat, "longitude": lon, "city": "Town"}


S26 = [
    _team("Greenwood", 4, 4, 33.5162, -90.1795),
    _team("Yazoo City", 4, 4, 32.8551, -90.4056),
    _team("Leake", 5, 2, 32.7726, -89.5370),
    _team("Walnut", 2, 1, 34.9487, -88.9054),
]
S27 = [
    _team("Greenwood", 5, 2, 33.5162, -90.1795),
    _team("Leake", 5, 2, 32.7726, -89.5370),
    _team("Natchez", 5, 1, 31.5604, -91.4032),
    _team("North Tippah", 3, 2, 34.9487, -88.9054),
    _team("Yazoo City", 4, 3, 32.8551, -90.4056),
    _team("Lost", 5, 1, 35.1495, -90.0490),  # coordinates in Memphis: listed, but no dot
]
TEAMS = {2026: S26, 2027: S27, 2028: S27}


@pytest.fixture
def written(tmp_path, monkeypatch):
    """Run the step on the seasons above, recording the image jobs instead of drawing them."""
    jobs = []

    def draw(out_dir, todo, prune=(), files_out=None):
        """Record the jobs instead of drawing them."""
        jobs.extend(todo)
        return {"drawn": len(todo), "kept": 0, "removed": 0}

    monkeypatch.setattr(sr, "draw_images", draw)

    def fetch(path):
        """The API: each season's schools, and nothing else."""
        if path.startswith("/teams?season="):
            return TEAMS.get(int(path.split("=")[1]), [])
        return None

    def write(path, text):
        """Write a file, making its folder."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    # The site's current season is 2027 here, so the pages open on 2027 and 2028's regions (2027 has no
    # games yet: /seasons still starts at 2026).
    counts, sitemap = sr.write_regions(
        fetch, tmp_path, "https://example.com", date(2026, 11, 6), [2026, 2025], write, site_season=2027
    )
    return tmp_path, counts, sitemap, jobs


def test_the_page_opens_on_the_regions_of_the_sites_current_season(tmp_path, monkeypatch):
    """With the site's current season 2026, the page opens on 2026, whose previews and pages are drawn,
    though 2027 and 2028's regions are loaded; 2027 is still a choice."""
    jobs = []
    monkeypatch.setattr(
        sr,
        "draw_images",
        lambda out_dir, todo, prune=(), files_out=None: (
            jobs.extend(todo) or {"drawn": len(todo), "kept": 0, "removed": 0}
        ),
    )

    def write(path, text):
        """Write a file, making its folder."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    fetch = lambda path: TEAMS.get(int(path.split("=")[1]), []) if path.startswith("/teams?season=") else None  # noqa: E731
    sr.write_regions(fetch, tmp_path, "https://example.com", date(2026, 11, 6), [2026], write, site_season=2026)
    index = json.loads((tmp_path / "regions" / "index.json").read_text())
    assert index["default"] == 2026 and [o["season"] for o in index["options"]] == [2027, 2026]
    assert '<p class="regions-sub">2026 season</p>' in (tmp_path / "body" / "regions-4.html").read_text()
    assert next(j for j in jobs if j.path == "og/regions-4.png").kwargs["seasons"] == [2026]


def test_the_choice_the_page_opens_on():
    """The choice covering the site's season, else the newest before it, else the newest."""
    options = [{"season": 2027, "seasons": [2027, 2028]}, {"season": 2026, "seasons": [2026]}]
    assert sr.default_option(options, 2026)["season"] == 2026
    assert sr.default_option(options, 2028)["season"] == 2027
    assert sr.default_option(options, 2030)["season"] == 2027
    assert sr.default_option(options, 2020)["season"] == 2027


def test_each_season_and_the_choices(written):
    """2027 and 2028 have the same regions, so they're one choice; 2026 is its own."""
    out, counts, _, _ = written
    index = json.loads((out / "regions" / "index.json").read_text())
    assert index["default"] == 2027 and index["current_season"] == 2026
    assert [(o["season"], o["label"]) for o in index["options"]] == [(2027, "2027 and 2028"), (2026, "2026")]
    assert counts["region_maps"] == 2
    assert (out / "regions" / "map.json").exists() and not (out / "regions" / "2028.json").exists()


def test_a_seasons_data(written):
    """Every school with where it was the season before; one with no place in Mississippi has no dot."""
    out, *_ = written
    data = json.loads((out / "regions" / "2027.json").read_text())
    by = {s["school"]: s for s in data["schools"]}
    assert by["Greenwood"]["before"] == {"class": 4, "region": 4} and by["Greenwood"]["x"] is not None
    assert by["North Tippah"]["before"] is None and by["North Tippah"]["successor_of"] == "Walnut"
    assert by["Lost"]["x"] is None and by["Lost"]["county"] is None
    assert data["prior_season"] == 2026 and data["standings_season"] is None  # 2027 has no games yet
    assert set(data["regions"]["5"]) == {"1", "2"} and data["regions"]["5"]["2"]["d"].startswith("M")


def test_the_page_without_javascript_and_its_previews(written):
    """The page per class of the choice it opens on, its preview and each team's, and a sitemap entry."""
    out, _, sitemap, _ = written
    body = (out / "body" / "regions-5.html").read_text()
    assert '<a href="/standings/5a">Class 5A</a>' in body and "Class 5A Regions" in body
    assert '<p class="regions-sub">2027 and 2028 seasons</p>' in body
    assert "Region 2-5A in 2026" not in body and ">Leake</span></a></li>" in body  # Leake stayed: no note
    assert "4-4A in 2026" in body and ">Region 2</h2>" in body  # no standings yet: the heading isn't a link
    meta = (out / "meta" / "regions-5.html").read_text()
    assert "https://example.com/static/og/regions-5.png?v=20261106" in meta
    assert (
        "https://example.com/maps/regions/5a?team=greenwood" in (out / "meta" / "regions-5" / "greenwood.html").read_text()
    )
    assert ("/maps/regions/5a", None, ["https://example.com/static/regions/2027/5a-light.png"]) in sitemap


def test_the_images(written):
    """Each class's map and preview, each team's region and preview, and its two regions compared when it
    had one the season before (North Tippah, new, has none)."""
    *_, jobs = written
    paths = {j.path for j in jobs}
    assert {"regions/2027/5a-light.png", "regions/2027/5a-dark.png", "og/regions-5.png"} <= paths
    assert {"regions/2027/team/greenwood-dark.png", "regions/2027/compare/greenwood-dark.png"} <= paths
    assert "regions/2027/team/north-tippah-light.png" in paths
    assert "regions/2027/compare/north-tippah-light.png" not in paths
    # The class's two seasons side by side: 5A had schools in 2026 too.
    assert {"regions/2027/compare/5a-light.png", "regions/2027/compare/5a-dark.png"} <= paths
    job = next(j for j in jobs if j.path == "regions/2027/team/greenwood-light.png")
    # Its class, and Yazoo City (its region-mate in 2026, in 4A now) so its image says where Yazoo City went.
    assert {s["school"] for s in job.kwargs["schools"]} == {"Greenwood", "Leake", "Natchez", "Lost", "Yazoo City"}


def test_every_choice_has_its_images_and_only_the_newest_its_previews(written):
    """The page's Share button has images whichever regions it shows: 2026's too (with no season before it
    here, so nothing compared). The link previews are those of the choice the page opens on (2027 here)."""
    *_, jobs = written
    paths = {j.path for j in jobs}
    assert {"regions/2026/4a-light.png", "regions/2026/team/greenwood-dark.png"} <= paths
    assert not any(p.startswith("regions/2026/compare/") for p in paths)
    assert all(not p.startswith("og/") or "2026" not in str(j.kwargs.get("seasons")) for j in jobs for p in [j.path])
    assert sum(p.startswith("og/regions-4") for p in paths) == 2  # 2027's Yazoo City: its class and its own


def test_a_former_region_mate_in_another_class_is_shown_where_it_went(written):
    """Greenwood's image lists Yazoo City (Region 4-4A with it in 2026) as now in Region 3-4A, not as gone."""
    from backend.helpers import region_map_image as ri

    *_, jobs = written
    job = next(j for j in jobs if j.path == "regions/2027/team/greenwood-light.png")
    drawn = []
    original = ImageDraw.ImageDraw.text

    def text(self, xy, words, *args, **kwargs):
        """Keep what's written."""
        drawn.append(words)
        return original(self, xy, words, *args, **kwargs)

    ImageDraw.ImageDraw.text = text
    try:
        ri.render_team_region(**job.kwargs)
    finally:
        ImageDraw.ImageDraw.text = original
    assert "3-4A" in drawn and not any("Not on the" in w for w in drawn)


def test_seasons_with_different_regions_stay_apart():
    """Two seasons of a cycle are one choice only when every school is in the same place both."""
    a = [{"school": "A", "class": 1, "region": 1}]
    b = [{"school": "A", "class": 1, "region": 2}]
    assert [o["seasons"] for o in season_options({2025: a, 2026: b})] == [[2026], [2025]]
    assert [o["seasons"] for o in season_options({2025: a, 2026: a})] == [[2025, 2026]]
    assert [o["seasons"] for o in season_options({2026: a, 2027: a})] == [[2027], [2026]]  # different cycles


def test_the_timeline_images(written):
    """Each class's regions over every season, and each school's under its newest name: North Tippah's
    2026 is Walnut's (merged into it), a renamed school's old name has none of its own."""
    *_, jobs = written
    by_path = {j.path: j for j in jobs}
    assert {"regions/timeline/5a-light.png", "regions/timeline/5a-dark.png", "regions/timeline/2a-light.png"} <= set(
        by_path
    )
    assert "regions/timeline/7a-light.png" not in by_path
    tippah = by_path["regions/timeline/team/north-tippah-light.png"].kwargs
    assert [c["seasons"] for c in tippah["cycles"]] == [[2026], [2027, 2028]]
    assert [[r["school"] for r in c["rows"]] for c in tippah["cycles"]] == [["Walnut"], ["North Tippah"]]
    # Walnut's own: itself, then the school it merged into.
    walnut = by_path["regions/timeline/team/walnut-light.png"].kwargs
    assert [[r["school"] for r in c["rows"]] for c in walnut["cycles"]] == [["Walnut"], ["North Tippah"]]
    # Each season holds only the team's regions' schools.
    greenwood = by_path["regions/timeline/team/greenwood-dark.png"].kwargs
    assert {s["school"] for s in greenwood["cycles"][0]["schools"]} == {"Greenwood", "Yazoo City"}
    assert {s["school"] for s in greenwood["cycles"][1]["schools"]} == {"Greenwood", "Leake"}


def test_a_renamed_schools_old_name_has_no_timeline_of_its_own():
    """Leake Central became Leake in 2026: one timeline, Leake's (old links go there)."""
    seasons = {
        2025: [{"school": "Leake Central", "class": 4, "region": 5, "x": 0, "y": 0}],
        2026: [{"school": "Leake", "class": 5, "region": 2, "x": 0, "y": 0}],
    }
    jobs = sr.timeline_jobs(season_options(seasons), seasons, {})
    paths = {j.path for j in jobs if "/team/" in j.path}
    assert paths == {"regions/timeline/team/leake-light.png", "regions/timeline/team/leake-dark.png"}
    leake = next(j for j in jobs if j.path == "regions/timeline/team/leake-light.png").kwargs
    assert [[r["school"] for r in c["rows"]] for c in leake["cycles"]] == [["Leake Central"], ["Leake"]]


def test_the_counties_pages(written):
    """Every county gets a page without JavaScript and its link preview (its own, or the site's card for
    one with no school), the statewide page too, and all go in the sitemap; a county with no school says
    so."""
    out, _, sitemap, _ = written
    body = (out / "body" / "counties-leflore.html").read_text()
    assert "Leflore County" in body and "Greenwood" in body and "Region 2-5A" in body
    assert "Class 5A regions" in body and "MHSAA" in body
    meta = (out / "meta" / "counties-leflore.html").read_text()
    assert "<title>Leflore County</title>" in meta
    assert "https://example.com/static/og/counties/leflore.png?v=20261106" in meta
    assert "https://example.com/maps/counties/leflore" in meta
    assert "No MHSAA school is in Issaquena County" in (out / "body" / "counties-issaquena.html").read_text()
    picker = (out / "body" / "counties.html").read_text()
    assert picker.count('data-county="') == 82
    assert (
        'href="/maps/counties/jefferson-davis" data-county="Jefferson Davis"><svg class="mark county-mark county-shade--0"'
        in picker
    )
    assert (
        '<span class="regions-list__team">Leflore</span><span class="regions-list__was">1 MHSAA school</span>' in picker
    )
    assert '<h1 class="title county-title"><svg class="mark county-mark county-mark--site"' in body
    paths = [p for p, *_ in sitemap]
    assert "/maps/counties" in paths and "/maps/counties/pearl-river" in paths
    assert sum(p.startswith("/maps/counties/") for p in paths) == 82

    assert "https://example.com/static/og/site.png?v=20261106" in (out / "meta" / "counties-issaquena.html").read_text()
    assert "https://example.com/static/og/counties.png?v=20261106" in (out / "meta" / "counties.html").read_text()


def test_the_counties_images(written):
    """Each county with a school, each season: its image (light and dark), and against the season before
    when there's one; its every season; every county shaded; the newest's previews. None for a county
    with no school."""
    *_, jobs = written
    by_path = {j.path: j for j in jobs}
    assert {"regions/2027/county/leflore-light.png", "regions/2027/county/leflore-dark.png"} <= set(by_path)
    assert "regions/2026/county/leflore-dark.png" in by_path
    assert "regions/2027/county/issaquena-light.png" not in by_path
    assert "regions/2027/county-compare/leflore-light.png" in by_path
    assert not any(p.startswith("regions/2026/county-compare/") for p in by_path)  # no season before 2026 here
    assert {"regions/2027/counties-light.png", "regions/2026/counties-dark.png", "og/counties.png"} <= set(by_path)
    assert "og/counties/leflore.png" in by_path and "og/counties/issaquena.png" not in by_path
    tl = by_path["regions/timeline/county/tippah-light.png"].kwargs
    assert [c["seasons"] for c in tl["cycles"]] == [[2026], [2027, 2028]]
    # A county's image gets every school in its schools' classes (each class's shapes come from all of them).
    county = by_path["regions/2027/county/leflore-light.png"].kwargs
    assert {r["school"] for r in county["schools"]} == {"Greenwood", "Leake", "Natchez", "Lost"}
    counts = by_path["regions/2027/counties-light.png"].kwargs["counts"]
    assert len(counts) == 82 and counts["Leflore"] == 1 and counts["Issaquena"] == 0


def test_the_front_pages_maps_example(written):
    """The front page's Maps section: the class's map, and the other views' images the step drew, the
    county with the most schools first (by name among ties), the timeline's size read from its file."""
    out, *_ = written
    (out / "regions" / "timeline").mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (2160, 1670)).save(out / "regions" / "timeline" / "5a-light.png")
    drawn = {
        "regions/2027/compare/5a-light.png",
        "regions/timeline/5a-light.png",
        "regions/2027/county/leflore-light.png",
        "regions/2027/county/tippah-light.png",
        "regions/2027/county/leake-light.png",
    }
    example = sr.maps_example(out, 5, 2027, drawn)
    pair = {"season": 2027, "pair": "2026 vs. 2027 and 2028"}  # 2027's image draws 2027 beside 2026
    assert example == {"clazz": 5, "season": 2027, "compare": pair, "timeline": (2160, 1670), "county": "Leake"}
    # Opened on 2026, Compare shows the next regions beside it: the same pair, the same image.
    assert sr.maps_example(out, 5, 2026, drawn)["compare"] == pair
    # Only what was drawn: no compare, timeline or county image, no section for it.
    assert sr.maps_example(out, 3, 2027, set()) == {"clazz": 3, "season": 2027}


def test_seasons_in_a_row_that_look_the_same_are_one_map_on_a_timeline():
    """merge_cycles joins a run of cycles its key calls the same, the newest's data covering all their seasons."""
    a = {"seasons": [2025], "schools": [{"school": "Raleigh", "region": 6}], "v": "old"}
    b = {"seasons": [2026], "schools": [{"school": "Raleigh", "region": 6}], "v": "new"}
    c = {"seasons": [2027, 2028], "schools": [{"school": "Raleigh", "region": 5}], "v": "moved"}
    key = lambda cy: [(r["school"], r["region"]) for r in cy["schools"]]  # noqa: E731
    merged = sr.merge_cycles([a, b, c], key)
    assert [(m["seasons"], m["v"]) for m in merged] == [([2025, 2026], "new"), ([2027, 2028], "moved")]
    # Back to how it was after a change: a map of its own, not merged with the one before the change.
    assert len(sr.merge_cycles([a, c, b], key)) == 3


def _r(school: str, clazz: int, region: int | None, county: str = "Lee") -> dict:
    """A school's row in a season of regions."""
    return {"school": school, "class": clazz, "region": region, "county": county}


def test_a_comparison_is_drawn_only_where_something_changed():
    """A class whose schools and regions are the same as the season before, or a team in the same region
    with the same schools, has no comparison: the Timeline shows those seasons as one map."""
    from backend.prefect.share_regions import class_unchanged, image_jobs, region_unchanged

    prior = [_r("Amory", 3, 1), _r("Booneville", 3, 1), _r("Corinth", 3, 2), _r("Dexter", 3, 2)]
    same = [dict(r) for r in prior]
    moved = [_r("Amory", 3, 1), _r("Booneville", 3, 2), _r("Corinth", 3, 2), _r("Dexter", 3, 2)]
    assert class_unchanged(same, prior, 3) and not class_unchanged(moved, prior, 3)
    # Amory: Region 1 both seasons, but Booneville left it in *moved*; Corinth's Region 2 gained Booneville.
    assert region_unchanged(same[0], same, prior)
    assert not region_unchanged(moved[0], moved, prior) and not region_unchanged(moved[2], moved, prior)
    # New: nothing to compare against. An independent the same both seasons: unchanged.
    assert not region_unchanged(_r("Eupora", 3, 1), same, prior)
    alone = [_r("Faith", 1, None)]
    assert region_unchanged(alone[0], alone, [_r("Faith", 1, None)])
    assert not region_unchanged(alone[0], alone, [_r("Faith", 2, None)])

    option = {"season": 2027, "seasons": [2027, 2028], "label": "2027 and 2028"}
    paths = {j.path for j in image_jobs(option, same, prior, [], previews=False)}
    assert not any("/compare/" in p for p in paths)
    paths = {j.path for j in image_jobs(option, moved, prior, [], previews=False)}
    assert {"regions/2027/compare/3a-light.png", "regions/2027/compare/amory-light.png"} <= paths
    assert "regions/2027/compare/dexter-light.png" in paths  # Region 2 gained Booneville


def test_a_county_is_compared_only_when_its_schools_classes_or_regions_changed():
    """Lee: the same both seasons, no comparison; Hinds: a school moved region, compared."""
    from backend.prefect.share_regions import county_jobs

    options = [
        {"season": 2025, "seasons": [2025], "label": "2025"},
        {"season": 2026, "seasons": [2026], "label": "2026"},
    ]
    seasons = {
        2025: [_r("Tupelo", 7, 1, "Lee"), _r("Clinton", 6, 2, "Hinds"), _r("Raymond", 4, 3, "Hinds")],
        2026: [_r("Tupelo", 7, 1, "Lee"), _r("Clinton", 6, 2, "Hinds"), _r("Raymond", 4, 4, "Hinds")],
    }
    paths = {j.path for j in county_jobs(options, seasons)}
    assert "regions/2026/county-compare/hinds-light.png" in paths
    assert "regions/2026/county-compare/lee-light.png" not in paths


def test_compare_and_the_timeline_have_their_own_previews(written):
    """Compare's preview names the two maps it opens on and what changed; the Timeline's, every season, and
    each school followed on it its own (under its newest name, from its first season to its last)."""
    out, *_ = written
    compare = (out / "meta" / "regions-5-compare.html").read_text()
    assert "<title>Class 5A Regions: 2026 vs. 2027 and 2028</title>" in compare
    assert (
        "How Class 5A&#x27;s regions change from 2026 to 2027 and 2028: 3 schools move into 5A and 1 keeps its region."
        in compare
    )
    assert '<link rel="canonical" href="https://example.com/maps/regions/5a/compare">' in compare
    timeline = (out / "meta" / "regions-5-timeline.html").read_text()
    assert "<title>Class 5A Regions, 2026 to 2028</title>" in timeline
    assert "Every Class 5A region alignment from 2026 to 2028" in timeline
    tippah = (out / "meta" / "regions-3-timeline" / "north-tippah.html").read_text()
    assert "<title>North Tippah’s Regions, 2026 to 2028</title>" in tippah  # Walnut's 2026 is its own
    assert (out / "meta" / "regions-4-timeline" / "greenwood.html").exists()  # in 4A in 2026
    assert not (out / "meta" / "regions-1-timeline").exists() or not any(
        (out / "meta" / "regions-1-timeline").iterdir()
    )
    county = (out / "meta" / "counties-leflore-compare.html").read_text()
    assert "<title>Leflore County: 2026 vs. 2027 and 2028</title>" in county
    assert "Leflore County&#x27;s MHSAA schools change from 2026 to 2027 and 2028" in county
    assert (
        "<title>Leflore County, 2026 to 2028</title>" in (out / "meta" / "counties-leflore-timeline.html").read_text()
    )
