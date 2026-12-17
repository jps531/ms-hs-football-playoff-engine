"""What every image to share draws a team with: its helmet artwork when it has some, else a helmet in its
colors (or its initials), in the site's two themes.

Kept apart from the pages' and images' own code (``static_pages``, ``bracket_image``), which import
from here, so that an image is redrawn only when the code it draws with changes
(``image_jobs.code_fingerprint``): a change to the page wording doesn't redraw the region maps.
"""

from __future__ import annotations

import hashlib
import io
import logging
import os
import re
import tempfile
import time
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFilter

from backend.helpers.color_contrast import contrast_ratio
from backend.helpers.image_helpers import ENGINE_USER_AGENT, sized_file
from backend.helpers.share_cards import BG, ODDS_BG, ODDS_TEXT, RULE, TEXT, TEXT_2, smooth_draw

_log = logging.getLogger(__name__)
DROPPED_WORDS = {"county", "high", "school", "academy"}  # as format.js's initials()
_HEX = re.compile(r"^#?[0-9a-fA-F]{6}$")


def initials(name: str) -> str:
    """Fallback initials, as the app makes them: first letters of up to two significant words."""
    words = [w for w in re.split(r"[\s\-/]+", name) if w]
    significant = [w for w in words if w.lower() not in DROPPED_WORDS]
    return "".join(w[0].upper() for w in (significant or words)[:2])


def team_colors(team: dict | None) -> tuple[str, str] | None:
    """(shell, stripe) for a team's generic helmet, as format.js's ``teamRawColors``; None without a primary."""
    variants = (team or {}).get("color_variants") or {}
    shell = (variants.get("primary") or {}).get("raw")
    if not shell or not _HEX.match(shell):
        return None
    secondary = ((variants.get("secondary") or [{}])[0] or {}).get("raw") or str(
        (team or {}).get("secondary_color_hex") or ""
    ).split(",")[0].strip()
    return shell.upper(), (secondary.upper() if _HEX.match(secondary or "") else "#FFFFFF")


@dataclass(frozen=True)
class Theme:
    """The site's color tokens for one theme (nginx/html/static/css/app.css)."""

    bg: str  # --surface-page
    card: str  # --surface-card
    edge: str | None  # a card's border, where the page and the card are the same color
    text: str  # --text-primary
    text_2: str  # --text-secondary
    rule: str  # --border
    line: str  # --connector
    odds: dict[int, str]  # --odds-1..5
    odds_text: str  # --odds-text
    pale_edge: str  # a pale helmet's outline (.mark--pale)


THEMES = {
    "dark": Theme(BG, "#272727", None, TEXT, TEXT_2, RULE, "#7B7A7B", ODDS_BG, ODDS_TEXT, "#FFFFFF"),
    "light": Theme(
        "#FFFFFF",
        "#FFFFFF",
        "#DFDEDF",
        "#272727",
        "#5C5B5C",
        "#DFDEDF",
        "#A4A3A4",
        {1: "#F7F7F7", 2: "#E1F7EF", 3: "#C2EFDF", 4: "#9BE6CD", 5: "#66DDB5"},
        "#272727",
        "#A4A3A4",
    ),
}


# ------------------------------------------------------------- helmets
# The site's generic helmet (components.js genericHelmet, static_pages.generic_helmet) in its 32x28
# viewBox: the shell, its stripe, the facemask and the ear hole.


def _curve(p0, p1, p2, p3, steps: int = 20) -> list[tuple[float, float]]:
    """A cubic Bezier from *p0* to *p3* as points (without *p0*)."""
    out = []
    for i in range(1, steps + 1):
        t = i / steps
        u = 1 - t
        out.append(
            (
                u**3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t**3 * p3[0],
                u**3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t**3 * p3[1],
            )
        )
    return out


_SHELL = [
    (2.5, 16.2),
    *_curve((2.5, 16.2), (2.5, 8.2), (8.8, 2.6), (16.4, 2.6)),
    *_curve((16.4, 2.6), (22.4, 2.6), (26.6, 6.2), (27.8, 11.3)),
    (20.2, 12.2),
    (19.2, 19.4),
    (21.4, 22.9),
    *_curve((21.4, 22.9), (18.8, 25.2), (14.6, 26), (10.6, 25.2)),
    *_curve((10.6, 25.2), (5.6, 24.2), (2.5, 20.9), (2.5, 16.2)),
]
_STRIPE = [(5.2, 11.8), *_curve((5.2, 11.8), (7.2, 7.4), (11, 5), (15.6, 4.6))]
_MASK = [[(20, 13), (30.2, 13), (30.2, 22.4), (21.6, 22.4)], [(19.6, 17.8), (30.2, 17.8)], [(25, 13), (25, 22.4)]]
_GREY = "#8C8C8C"


@cache
def helmet(shell: str, stripe: str, size: int, pale_edge: str) -> Image.Image:
    """A team's helmet in its colors, *size* px square (RGBA), drawn 4x and scaled down for smooth edges.

    The shell is outlined in white, or in *pale_edge* when it's too pale to show against white.
    """
    big = size * 4
    k = big / 32
    dy = (big - 28 * k) / 2
    pt = lambda p: (p[0] * k, p[1] * k + dy)  # noqa: E731
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    def stroke(points, color, width):
        """A line with round ends and joints, as the SVG's stroke-linecap/linejoin round."""
        pts = [pt(p) for p in points]
        draw.line(pts, fill=color, width=round(width * k), joint="curve")
        r = width * k / 2
        for x, y in (pts[0], pts[-1]):
            draw.ellipse((x - r, y - r, x + r, y + r), fill=color)

    for part in _MASK:
        stroke(part, _GREY, 1.7)
    edge = pale_edge if contrast_ratio(shell, "#FFFFFF") < 1.6 else "#FFFFFF"
    shape = [pt(p) for p in _SHELL]
    draw.line(
        [*shape, shape[0]], fill=edge, width=round(1.5 * k), joint="curve"
    )  # under the fill: its outer half shows
    draw.polygon(shape, fill=shell)
    stroke(_STRIPE, stripe, 1.8)
    cx, cy = pt((12.4, 16.4))
    r = 1.6 * k
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=_GREY)
    return img.resize((size, size), Image.LANCZOS)


# ------------------------------------------------------------- helmet artwork
# A team's uploaded helmet (``/teams``'s ``helmet_url``, an image facing right) drawn in place of the
# generic one. The uploads are large (2000+ px), so a copy no bigger than ART_WIDTH is downloaded (R2's
# 512.webp), kept on disk (HELMET_ART_DIR) for ART_MAX_AGE so a run's many images, in several worker
# processes, download each helmet once. An image's job carries the URL, so a new design redraws it.

ART_WIDTH = 512
ART_MAX_AGE = 6 * 3600  # seconds: a design re-uploaded at the same URL shows within a day's runs


def art_dir() -> Path:
    """Where downloaded helmet artwork is kept between images and runs."""
    return Path(os.environ.get("HELMET_ART_DIR") or Path(tempfile.gettempdir()) / "helmet-art")


def sized_url(url: str, width: int = ART_WIDTH) -> str:
    """*url* at most *width* px across: an R2 image (a URL ending in ``/original.png``) as the smallest copy
    made that's at least that big (512.webp, lossless, for ART_WIDTH); any other URL as it is."""
    if url.endswith("/original.png"):
        return url.removesuffix("original.png") + sized_file(width)
    return url


def _art_file(url: str) -> Path:
    """The file *url*'s artwork is kept in."""
    return art_dir() / f"{hashlib.sha256(url.encode()).hexdigest()[:24]}.png"


def fetch_art(url: str) -> bool:
    """Download *url*'s artwork to the cache unless a fresh copy is there; whether it's there now."""
    path = _art_file(url)
    if path.exists() and time.time() - path.stat().st_mtime < ART_MAX_AGE:
        return True
    try:
        res = requests.get(sized_url(url), timeout=30, headers={"User-Agent": ENGINE_USER_AGENT})
        res.raise_for_status()
        Image.open(io.BytesIO(res.content)).verify()  # a picture, not an error page
    except (requests.RequestException, OSError, SyntaxError) as exc:
        _log.warning("Helmet artwork %s: %s", url, exc)
        return path.exists()  # an older copy still beats the generic helmet
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "wb") as f:
        f.write(res.content)
    os.replace(tmp, path)
    return True


def with_art(teams: list[dict]) -> list[dict]:
    """*teams* (``/teams`` entries) after fetching their helmet artwork, each one whose artwork couldn't be
    had without its ``helmet_url``: it's drawn with the generic helmet, and an image's content (and so its
    job's fingerprint) says so, so the image is drawn again once the artwork is back."""
    return [t if not t.get("helmet_url") or fetch_art(t["helmet_url"]) else {**t, "helmet_url": None} for t in teams]


@cache
def _art(url: str) -> Image.Image | None:
    """*url*'s artwork as RGBA, cropped to what's drawn; None when it can't be had."""
    if not fetch_art(url):
        return None
    try:
        img = Image.open(_art_file(url)).convert("RGBA")
    except OSError as exc:
        _log.warning("Helmet artwork %s: %s", url, exc)
        return None
    box = img.getbbox()
    return img.crop(box) if box else None


@cache
def helmet_art(url: str, size: int, height: int | None = None) -> Image.Image | None:
    """*url*'s artwork fit inside *size* px square (or *size* wide by *height* tall), centered, RGBA; None when
    it can't be had."""
    art = _art(url)
    if art is None:
        return None
    w, h = size, height or size
    scale = min(w / art.width, h / art.height)
    fitted = art.resize((max(1, round(art.width * scale)), max(1, round(art.height * scale))), Image.LANCZOS)
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    out.alpha_composite(fitted, ((w - fitted.width) // 2, (h - fitted.height) // 2))
    return out


# A pale helmet's edge on a dark background (the dark theme's pale_edge): there, helmet artwork is outlined in
# it too, as the site does in dark mode (app.css), so a black or maroon helmet doesn't disappear.
ON_DARK = "#FFFFFF"


def outlined(art: Image.Image, color: str = ON_DARK) -> Image.Image:
    """*art* with a *color* outline traced around what's drawn (its transparent edge), about 1px in 64."""
    width = max(1, round(min(art.size) / 64))
    edge = Image.new("RGBA", art.size, color)
    edge.putalpha(art.getchannel("A").filter(ImageFilter.MaxFilter(2 * width + 1)))
    edge.alpha_composite(art)
    return edge


def facing_helmet(team: dict | None, width: int, height: int, facing: str, pale_edge: str) -> Image.Image | None:
    """*team*'s helmet facing *facing* ("right" or "left"), fit inside *width* by *height* (RGBA), as a game's
    pop-up draws its two teams (components.js's ``matchupHelmets``): its artwork for that side, else a
    helmet in its colors turned that way; None when it has neither (draw its initials)."""
    url = (team or {}).get(f"helmet_{facing}_url")
    if url and (art := helmet_art(url, width, height)) is not None:
        return outlined(art) if pale_edge == ON_DARK else art
    colors = team_colors(team)
    if not colors:
        return None
    # Cropped to its outline and fit to the same box as artwork, so it's drawn as large as the helmet it faces.
    icon = helmet(colors[0], colors[1], 2 * max(width, height), pale_edge)
    icon = icon.crop(icon.getbbox() or (0, 0, icon.width, icon.height))
    if facing == "left":
        icon = icon.transpose(Image.FLIP_LEFT_RIGHT)
    scale = min(width / icon.width, height / icon.height)
    icon = icon.resize((max(1, round(icon.width * scale)), max(1, round(icon.height * scale))), Image.LANCZOS)
    out = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    out.alpha_composite(icon, ((width - icon.width) // 2, (height - icon.height) // 2))
    return out


def team_icon(team: dict | None, size: int, pale_edge: str) -> Image.Image | None:
    """*team*'s mark, *size* px square (RGBA): its helmet artwork, else a helmet in its colors; None when
    it has neither (draw its initials)."""
    url = (team or {}).get("helmet_url")
    if url and (art := helmet_art(url, size)) is not None:
        return outlined(art) if pale_edge == ON_DARK else art
    colors = team_colors(team)
    return helmet(colors[0], colors[1], size, pale_edge) if colors else None


# ------------------------------------------------------------- the trophy
# The state championship trophy (components.js TROPHY_SHAPES, static_pages.TROPHY_SHAPES) in its
# 40x56 viewBox, shape for shape and in the same order.
_FOOT = [
    (12.5, 40.5),
    *_curve((12.5, 40.5), (13.5, 37.6), (16.6, 36.8), (18.4, 36.6)),
    (21.6, 36.6),
    *_curve((21.6, 36.6), (23.4, 36.8), (26.5, 37.6), (27.5, 40.5)),
]
_HIGHLIGHT = [(12.6, 8.5), *_curve((12.6, 8.5), (11.4, 11.6), (11.2, 16.4), (12.4, 20.4))]
_LACES = [((18.2, 5.4), (21.8, 5.4)), ((18, 7.6), (22, 7.6)), ((18, 9.8), (22, 9.8)), ((18.2, 12), (21.8, 12))]
_PLAQUE_LINES = [((15, 44.6), (25, 44.6)), ((13.5, 46), (26.5, 46)), ((16, 47.4), (24, 47.4))]


@cache
def trophy(height: int) -> Image.Image:
    """The state championship trophy, *height* px tall (RGBA), drawn 4x and scaled down for smooth edges."""
    k = height * 4 / 56
    img = Image.new("RGBA", (round(40 * k), round(56 * k)), (0, 0, 0, 0))
    draw = smooth_draw(img)
    pt = lambda p: (p[0] * k, p[1] * k)  # noqa: E731

    def rect(x, y, w, h, r, color):
        draw.rounded_rectangle((x * k, y * k, (x + w) * k, (y + h) * k), radius=r * k, fill=color)

    def ellipse(cx, cy, rx, ry, color):
        draw.ellipse(((cx - rx) * k, (cy - ry) * k, (cx + rx) * k, (cy + ry) * k), fill=color)

    def stroke(points, color, width):
        """A line with round ends, as the SVG's stroke-linecap round."""
        pts = [pt(p) for p in points]
        draw.line(pts, fill=color, width=round(width * k), joint="curve")
        r = width * k / 2
        for x, y in (pts[0], pts[-1]):
            draw.ellipse((x - r, y - r, x + r, y + r), fill=color)

    rect(5.5, 50, 29, 4.5, 1, "#6B4426")
    rect(8, 40.5, 24, 10.5, 1, "#8A5A33")
    rect(10.5, 42.6, 19, 6.6, 0.6, "#1F1F1F")
    for line in _PLAQUE_LINES:
        stroke(line, "#C9A33A", 0.7)
    draw.polygon([pt(p) for p in _FOOT], fill="#C8961C")
    rect(18.3, 31, 3.4, 6, 0, "#C8961C")
    draw.polygon([pt(p) for p in [(15, 27.6), (25, 27.6), (23, 31.4), (17, 31.4)]], fill="#D9A520")
    ellipse(20, 28, 5, 1, "#A87A12")
    ellipse(20, 15, 11, 13.6, "#D9A520")
    stroke(_HIGHLIGHT, "#F3D27A", 1.6)
    stroke([(20, 2.6), (20, 27.4)], "#A87A12", 0.9)
    for line in _LACES:
        stroke(line, "#A87A12", 1.2)
    return img.resize((round(img.width / 4), height), Image.LANCZOS)
