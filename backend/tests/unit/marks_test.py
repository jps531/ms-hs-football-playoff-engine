"""Unit tests for helmet artwork in the share images (backend.helpers.marks)."""

import io
import os
import time
from pathlib import Path

import pytest
import requests
from PIL import Image, ImageChops, ImageStat

from backend.helpers import marks

URL = "https://images.unisdatabase.com/engine/helmets/1/right/aaaa1111/original.png"
COLORS = {"color_variants": {"primary": {"raw": "#1A3B8C"}}, "secondary_color_hex": "#FFD100"}


def _png(size=(40, 30), color=(200, 20, 20, 255)) -> bytes:
    """A PNG of a red block on a transparent margin (so cropping to what's drawn shows)."""
    img = Image.new("RGBA", (size[0] + 20, size[1] + 20), (0, 0, 0, 0))
    img.paste(Image.new("RGBA", size, color), (10, 10))
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


class _Res:
    """A requests response with *content*."""

    def __init__(self, content: bytes, status: int = 200):
        """Hold the body and status."""
        self.content = content
        self.status_code = status

    def raise_for_status(self):
        """Raise for an error status, as requests does."""
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))


@pytest.fixture
def online(monkeypatch, tmp_path):
    """The real fetch_art and _art (conftest stubs them), caching in *tmp_path*; returns the URLs fetched."""
    monkeypatch.setattr(marks, "fetch_art", _real_fetch)
    monkeypatch.setattr(marks, "_art", _real_art)
    monkeypatch.setenv("HELMET_ART_DIR", str(tmp_path))
    _real_art.cache_clear()
    marks.helmet_art.cache_clear()
    fetched = []

    def get(url, timeout, headers):
        """Serve the test PNG, noting the URL; the engine names itself."""
        assert headers == {"User-Agent": "mshsfootball-engine (+https://mshsfootball.com)"}
        fetched.append(url)
        return _Res(_png())

    monkeypatch.setattr(marks.requests, "get", get)
    yield fetched
    _real_art.cache_clear()
    marks.helmet_art.cache_clear()


# The module's own functions, before conftest's autouse fixture replaces them for each test.
_real_fetch = marks.fetch_art
_real_art = marks._art


def test_sized_url_leaves_other_urls_alone():
    """A URL that isn't an R2 image's original is fetched as it is."""
    assert marks.sized_url("https://example.com/h.png") == "https://example.com/h.png"


def test_sized_url_takes_r2s_lossless_512():
    """An R2 image's share-image copy is its 512.webp (lossless)."""
    url = "https://images.unisdatabase.com/archive/marks/football/raleigh/x/852b9527/original.png"
    assert marks.sized_url(url) == url.replace("original.png", "512.webp")


def test_artwork_is_downloaded_once_and_kept(online):
    """A second image (or a worker process) reads the cached copy, not R2."""
    assert marks.fetch_art(URL)
    assert marks.fetch_art(URL)
    assert online == [marks.sized_url(URL)]


def test_a_stale_copy_is_downloaded_again(online, tmp_path):
    """A copy older than ART_MAX_AGE is fetched again (a design re-uploaded at the same URL)."""
    marks.fetch_art(URL)
    old = time.time() - marks.ART_MAX_AGE - 10
    for f in tmp_path.iterdir():
        os.utime(f, (old, old))
    marks.fetch_art(URL)
    assert len(online) == 2


def test_a_failed_download_falls_back(monkeypatch, online):
    """No artwork when R2 fails (or sends something that isn't a picture): the generic helmet is drawn."""
    monkeypatch.setattr(marks.requests, "get", lambda url, timeout, headers: _Res(b"<html>nope</html>"))
    assert not marks.fetch_art(URL)
    team = {"school": "Tupelo", "helmet_url": URL, **COLORS}
    assert marks.helmet_art(URL, 40) is None
    assert marks.team_icon(team, 40, "#FFFFFF").tobytes() == _outlined_default("Tupelo")


def _outlined_default(school):
    """The default helmet in COLORS as a dark image draws it, 40px, as bytes."""
    return marks.outlined(marks.helmet("#1A3B8C", "#FFD100", school, 40)).tobytes()


def test_with_art_drops_a_helmet_it_cannot_get(monkeypatch):
    """A team whose artwork can't be had loses its helmet_url, so the image's content says it's drawn generic."""
    monkeypatch.setattr(marks, "fetch_art", lambda url: url == URL)
    teams = [{"school": "A", "helmet_url": URL}, {"school": "B", "helmet_url": "https://x/b"}, {"school": "C"}]
    assert marks.with_art(teams) == [
        {"school": "A", "helmet_url": URL},
        {"school": "B", "helmet_url": None},
        {"school": "C"},
    ]


def test_artwork_fits_its_box_centered(online):
    """The artwork is cropped to what's drawn and fit inside the box, keeping its shape, centered."""
    art = marks.helmet_art(URL, 80)
    assert art.size == (80, 80) and art.mode == "RGBA"
    box = art.getbbox()
    assert box[0] == 0 and box[2] == 80  # 40x30 scaled to fill the width: 80x60
    assert (box[1], box[3]) == (10, 70)  # centered top to bottom
    assert marks.helmet_art(URL, 120, 60).getbbox() == (20, 0, 100, 60)  # fills the height


def test_team_icon_prefers_artwork_then_colors_then_nothing(online):
    """A team's mark: its artwork, else the generic helmet in its colors, else None (its initials)."""
    with_art = marks.team_icon({"helmet_url": URL, **COLORS}, 40, "#FFFFFF")
    assert with_art.getpixel((20, 20)) == (200, 20, 20, 255)
    plain = marks.team_icon(COLORS, 40, "#FFFFFF")
    assert plain.tobytes() == _outlined_default("")
    assert marks.team_icon({}, 40, "#FFFFFF") is None


def test_a_helmet_facing_left_without_artwork_is_its_generic_helmet_turned_and_fit_like_artwork():
    """A game's two helmets face each other (components.js's matchupHelmets): without artwork for that side,
    the team's colors, turned; cropped to its outline, so it's drawn as large as artwork in the same box."""
    team = {"school": "Leake", **COLORS}
    right = marks.facing_helmet(team, 160, 136, "right", "#A4A3A4")
    left = marks.facing_helmet(team, 160, 136, "left", "#A4A3A4")
    assert right.size == left.size == (160, 136)
    turned = right.transpose(Image.FLIP_LEFT_RIGHT)
    assert left.tobytes() != turned.tobytes()  # its L reads the right way round
    bare = [marks.helmet("#1A3B8C", "#FFD100", "", 256, facing) for facing in ("left", "right")]  # no letters
    off = ImageChops.difference(bare[0], bare[1].transpose(Image.FLIP_LEFT_RIGHT))
    assert max(ImageStat.Stat(off).mean) < 0.1  # the same helmet, turned
    box = right.getbbox()
    assert box[2] - box[0] >= 150 or box[3] - box[1] >= 126  # it fills the box one way or the other
    assert marks.facing_helmet({}, 160, 136, "left", "#A4A3A4") is None  # no colors: its initials instead


def test_artwork_on_a_dark_background_is_outlined_as_the_site_does():
    """In dark images (a pale helmet's edge is white there) the artwork gets a white outline around what's drawn;
    in light ones it's as drawn."""
    art = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    art.paste(Image.new("RGBA", (32, 32), (10, 10, 10, 255)), (16, 16))
    edge = marks.outlined(art)
    assert edge.getpixel((15, 30)) == (255, 255, 255, 255)  # just outside the drawing
    assert edge.getpixel((30, 30)) == (10, 10, 10, 255)  # the drawing itself
    assert edge.getpixel((2, 2))[3] == 0  # still transparent away from it


def test_the_outline_of_artwork_that_fills_its_box_isnt_cut_off():
    """Artwork fit edge to edge (as helmet_art fits it) keeps its whole outline: what's drawn is shrunk to
    leave room for it, so every edge of the image is outline, not drawing, and the size doesn't change."""
    art = Image.new("RGBA", (128, 64), (120, 0, 30, 255))
    edge = marks.outlined(art)
    assert edge.size == art.size
    maroon = [(x, y) for x in range(128) for y in range(64) if edge.getpixel((x, y))[:3] == (120, 0, 30)]
    left, right = min(x for x, _ in maroon), max(x for x, _ in maroon)
    top, bottom = min(y for _, y in maroon), max(y for _, y in maroon)
    assert left > 0 and top > 0 and right < 127 and bottom < 63  # the drawing no longer reaches the edges
    for xy in [(left - 1, 32), (right + 1, 32), (64, top - 1), (64, bottom + 1)]:
        assert edge.getpixel(xy) == (255, 255, 255, 255)  # outline all the way round


def test_team_icon_outlines_artwork_only_in_dark_images(monkeypatch):
    """The dark theme's pale edge (white) asks for the outline; the light theme's doesn't."""
    art = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
    art.paste(Image.new("RGBA", (20, 20), (10, 10, 10, 255)), (10, 10))
    monkeypatch.setattr(marks, "_art", lambda url: art)
    marks.helmet_art.cache_clear()
    team = {"helmet_url": "https://images.unisdatabase.com/engine/h/original.png"}
    dark = marks.team_icon(team, 40, marks.THEMES["dark"].pale_edge)
    light = marks.team_icon(team, 40, marks.THEMES["light"].pale_edge)
    assert dark.getpixel((9, 20)) == (255, 255, 255, 255)
    assert light.getpixel((9, 20))[3] == 0


def test_the_share_images_and_the_site_draw_the_same_default_helmet():
    """The site's drawing and the pipeline's copy are the same file, with every shape and letter in it."""
    site = Path(__file__).resolve().parents[3] / "nginx" / "html" / "static" / "helmet-default.svg"
    assert marks.HELMET_DRAWING.read_bytes() == site.read_bytes()
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    assert set(marks._drawing()) == {"shell", "mask", "oval", *(c + n for c in letters for n in ("", "1", "2"))}


@pytest.mark.parametrize(
    ("shell", "second", "decal"),
    [
        ("#4169E1", "#FFD700", ("#FFD700", "#000000", "#000000")),  # black on gold, ringed in black
        ("#001F5B", "#FF6600", ("#FF6600", "#000000", "#FFFFFF")),  # a black ring wouldn't show on navy
        ("#001F5B", "#CC0000", ("#CC0000", "#FFFFFF", "#FFFFFF")),
        ("#800000", "#FFFFFF", ("#FFFFFF", "#800000", None)),  # a white oval keeps the team's color
        ("#9BDDFF", "#FFFFFF", ("#FFFFFF", "#272727", None)),  # too pale to read on white
        ("#FFFFFF", "#FFFFFF", ("#FFFFFF", "#272727", "#5C5C5C")),  # white on white: the oval needs an edge
        ("#000000", "#000000", ("#FFFFFF", "#000000", None)),  # its second color is its first
    ],
)
def test_the_default_helmets_letters_and_oval_read(shell, second, decal):
    assert marks.helmet_decal(shell, second) == decal


def test_initials_are_one_letter_a_pairs_halves_or_nothing():
    assert marks.letter_shapes("Leake") == ["L"]
    assert marks.letter_shapes("North Pontotoc") == ["N1", "P2"]
    assert marks.letter_shapes("Greene County") == ["G1", "C2"]
    assert marks.letter_shapes("St. Stanislaus") == ["S"]  # set by hand: not "SS"
    assert marks.letter_shapes("") == []


def test_the_trophys_plaque_names_the_class():
    """Each class's plaque reads differently, inside the plaque and centered on it; a class without lettering
    of its own gets "STATE CHAMPIONS"."""
    assert len({marks.plaque(c) for c in (None, *range(1, 8))}) == 8
    assert marks.plaque(9) == marks.plaque()
    for c in (None, *range(1, 8)):
        xs, ys = zip(*(p for outline in marks._plaque_outlines(c) for p in outline), strict=True)
        assert min(xs) > 11 and max(xs) < 29 and min(ys) > 43 and max(ys) < 48.8, c
        first = [x for outline in marks._plaque_outlines(c) for x, y in outline if y < 45.6]
        assert abs((min(first) + max(first)) / 2 - 20) < 0.2, c


def test_the_drawn_trophy_shows_its_class_and_differs_nowhere_else():
    """A share image's trophy has the class in the plaque's first line, and is otherwise the same."""
    plain, three = marks.trophy(560), marks.trophy(560, 3)
    left, top, right, bottom = ImageChops.difference(plain.convert("RGB"), three.convert("RGB")).getbbox()
    assert 105 < left < right < 295 and 426 < top < bottom < 460
