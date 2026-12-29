"""What every image to share draws a team with: its helmet artwork when it has some, else the default
helmet in its colors (or its initials), in the site's two themes.

Kept apart from the pages' and images' own code (``static_pages``, ``bracket_image``), which import
from here, so that an image is redrawn only when the code it draws with changes
(``image_jobs.code_fingerprint``): a change to the page wording doesn't redraw the region maps.
"""

from __future__ import annotations

import hashlib
import io
import logging
import math
import os
import re
import tempfile
import time
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import requests
from PIL import Image, ImageChops, ImageDraw

from backend.helpers.color_contrast import contrast_ratio
from backend.helpers.image_helpers import ENGINE_USER_AGENT, sized_file
from backend.helpers.share_cards import BG, ODDS_BG, ODDS_TEXT, RULE, TEXT, TEXT_2, outlined, smooth_draw

_log = logging.getLogger(__name__)
DROPPED_WORDS = {"county", "high", "school", "academy"}  # as format.js's initials()
INITIALS = {"St. Stanislaus": "S"}  # not the rule's: "SS" has connotations no school wants (format.js's INITIALS)
_HEX = re.compile(r"^#?[0-9a-fA-F]{6}$")


def initials(name: str) -> str:
    """A team's initials, as format.js's ``initials`` makes them: first letters of up to two significant words;
    "Greene County", with one left, is "GC". A few are set by hand (INITIALS)."""
    if name in INITIALS:
        return INITIALS[name]
    words = [w for w in re.split(r"[\s\-/]+", name) if w]
    significant = [w for w in words if w.lower() not in DROPPED_WORDS]
    letters = "".join(w[0].upper() for w in (significant or words)[:2])
    return f"{letters}C" if len(letters) == 1 and significant and "county" in map(str.lower, words) else letters


def team_colors(team: dict | None) -> tuple[str, str] | None:
    """(shell, second color) for a team's default helmet, as format.js's ``teamRawColors``; None without a primary."""
    variants = (team or {}).get("color_variants") or {}
    shell = (variants.get("primary") or {}).get("raw")
    if not shell or not _HEX.match(shell):
        return None
    secondary = ((variants.get("secondary") or [{}])[0] or {}).get("raw") or str(
        (team or {}).get("secondary_color_hex") or ""
    ).split(",")[0].strip()
    return tuple(f"#{c.lstrip('#').upper()}" for c in (shell, secondary if _HEX.match(secondary or "") else "#FFFFFF"))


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
    pale_edge: str  # ON_DARK where helmets are outlined in white (app.css)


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
# The default helmet, for a team whose own helmet hasn't been drawn (components.js's genericHelmet,
# static_pages.generic_helmet): the same file as the site's, a copy, since the worker's image has no nginx/.

HELMET_DRAWING = Path(__file__).resolve().parents[1] / "assets" / "helmet-default.svg"
_VIEW = (-3, -2, 206, 174)  # its viewBox
_WHITE, _BLACK, _LINE, _GREY = "#FFFFFF", "#000000", "#5C5C5C", "#8C8C8C"


def helmet_decal(shell: str, second: str) -> tuple[str, str, str | None]:
    """The default helmet's (oval, letters, ring) colors, ring None for none, as format.js's ``helmetDecal``.

    The oval is the second color, with white or black letters (white where it reads, at 3:1) and a ring around
    it, the letters' color where that shows on the shell. A white oval (or one the shell's own color, which
    becomes white) has no ring, and letters in the shell's color, or near-black when that's too pale."""

    def on_shell(color: str) -> bool:
        """Whether *color* shows on the shell."""
        return contrast_ratio(color, shell) >= 2.4

    if contrast_ratio(second, _WHITE) < 1.15 or contrast_ratio(second, shell) < 1.15:
        if on_shell(_WHITE):
            return _WHITE, shell, None
        return _WHITE, "#272727", _LINE if contrast_ratio(shell, _WHITE) < 1.15 else None
    letters = _WHITE if contrast_ratio(second, _WHITE) >= 3 else _BLACK
    return second, letters, letters if on_shell(letters) else (_WHITE if on_shell(_WHITE) else _BLACK)


def letter_shapes(school: str) -> list[str]:
    """The drawing's shapes for *school*'s initials: one letter's ("L"), or a pair's halves ("N1", "P2")."""
    letters = [c for c in initials(school) if "A" <= c <= "Z"]
    return [f"{c}{i}" for i, c in enumerate(letters, 1)] if len(letters) == 2 else letters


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


@cache
def _drawing() -> dict[str, list[list[tuple[float, float]]]]:
    """The default helmet's shapes by id, each its outlines as points. Its paths use only M, L, C and Z."""
    shapes = {}
    for name, d in re.findall(r'<path id="(\w+)"[^>]* d="([^"]+)"', HELMET_DRAWING.read_text(encoding="utf-8")):
        outlines: list[list[tuple[float, float]]] = []
        for command, numbers in re.findall(r"([MLCZ])([^MLCZ]*)", d):
            flat = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", numbers)]
            points = list(zip(flat[::2], flat[1::2], strict=True))
            if command == "M":
                outlines.append(points)
            elif command == "L":
                outlines[-1] += points
            elif command == "C":
                for i in range(0, len(points), 3):
                    outlines[-1] += _curve(outlines[-1][-1], *points[i : i + 3], steps=8)
        shapes[name] = outlines
    return shapes


@cache
def helmet(shell: str, second: str, school: str, size: int, facing: str = "right") -> Image.Image:
    """*school*'s default helmet in its colors, *size* px square (RGBA), drawn 4x and scaled down for smooth
    edges. *facing* "left" turns the helmet, not its letters."""
    big = size * 4
    left, top, width, height = _VIEW
    k = big / width
    down = (big - height * k) / 2
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    mirrored = facing == "left"
    tilt = math.radians(8 if mirrored else -8)

    def on_helmet(p):
        """A point of the helmet, turned with it."""
        return (200 - p[0] if mirrored else p[0]), p[1]

    def on_decal(p):
        """A point of the decal: its front edge up, and on the other side of a helmet that's turned."""
        x, y = p[0] - 62, p[1] - 58
        cx = 138 if mirrored else 62
        return cx + x * math.cos(tilt) - y * math.sin(tilt), 58 + x * math.sin(tilt) + y * math.cos(tilt)

    def paint(names, place, color, stroke=0.0):
        """Fill the shapes *names* with *color* (even-odd, as the site does), and *stroke* them that wide."""
        for name in names:
            mask = Image.new("L", img.size, 0)
            outlines = [
                [((x - left) * k, (y - top) * k + down) for x, y in map(place, points)] for points in _drawing()[name]
            ]
            for points in outlines:
                one = Image.new("L", img.size, 0)
                ImageDraw.Draw(one).polygon(points, fill=255)
                mask = ImageChops.difference(mask, one)
            if stroke:
                pen = ImageDraw.Draw(mask)
                for points in outlines:
                    pen.line([*points, points[0], points[1]], fill=255, width=max(1, round(stroke * k)), joint="curve")
            img.paste(color, (0, 0), mask)

    paint(["shell", "mask"], on_helmet, _LINE, 2.6)
    paint(["shell"], on_helmet, shell)
    paint(["mask"], on_helmet, _GREY)
    letters = letter_shapes(school)
    if letters:
        oval, ink, ring = helmet_decal(shell, second)
        if ring:
            paint(["oval"], on_decal, ring, 7)
        paint(["oval"], on_decal, oval)
        paint(letters, on_decal, ink)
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
        return path.exists()  # an older copy still beats the default helmet
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "wb") as f:
        f.write(res.content)
    os.replace(tmp, path)
    return True


def with_art(teams: list[dict]) -> list[dict]:
    """*teams* (``/teams`` entries) after fetching their helmet artwork, each one whose artwork couldn't be
    had without its ``helmet_url``: it's drawn with the default helmet, and an image's content (and so its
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


# The dark theme's pale_edge: on a dark background every helmet is outlined in white, as the site does in dark
# mode (app.css), so a black or maroon one doesn't disappear.
ON_DARK = "#FFFFFF"


def facing_helmet(team: dict | None, width: int, height: int, facing: str, pale_edge: str) -> Image.Image | None:
    """*team*'s helmet facing *facing* ("right" or "left"), fit inside *width* by *height* (RGBA), as a game's
    pop-up draws its two teams (components.js's ``matchupHelmets``): its artwork for that side, else its
    default helmet turned that way; None when it has neither (draw its initials)."""
    url = (team or {}).get(f"helmet_{facing}_url")
    if url and (art := helmet_art(url, width, height)) is not None:
        return outlined(art) if pale_edge == ON_DARK else art
    colors = team_colors(team)
    if not colors:
        return None
    # Cropped to its outline and fit to the same box as artwork, so it's drawn as large as the helmet it faces.
    icon = helmet(*colors, (team or {}).get("school") or "", 2 * max(width, height), facing)
    icon = icon.crop(icon.getbbox() or (0, 0, icon.width, icon.height))
    scale = min(width / icon.width, height / icon.height)
    icon = icon.resize((max(1, round(icon.width * scale)), max(1, round(icon.height * scale))), Image.LANCZOS)
    out = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    out.alpha_composite(icon, ((width - icon.width) // 2, (height - icon.height) // 2))
    return outlined(out) if pale_edge == ON_DARK else out


def team_icon(team: dict | None, size: int, pale_edge: str) -> Image.Image | None:
    """*team*'s mark, *size* px square (RGBA): its helmet artwork, else a helmet in its colors; None when
    it has neither (draw its initials)."""
    url = (team or {}).get("helmet_url")
    if url and (art := helmet_art(url, size)) is not None:
        return outlined(art) if pale_edge == ON_DARK else art
    colors = team_colors(team)
    if not colors:
        return None
    icon = helmet(*colors, (team or {}).get("school") or "", size)
    return outlined(icon) if pale_edge == ON_DARK else icon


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
