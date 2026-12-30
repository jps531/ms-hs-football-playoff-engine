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
_HIGHLIGHT = [(12.6, 8.8), *_curve((12.6, 8.8), (11.5, 11.8), (11.3, 16), (12.3, 19.8))]
_LACES = [
    ((x, y), (40 - x, y))
    for x, y in ((18.2, 3.7), (18, 5.9), (18, 8.1), (18, 10.3), (18, 12.51), (18, 14.71), (18, 16.91), (18.2, 19.11))
]
# The plaque's lettering, set in Nippo and kept as shapes (components.js has the same): the first line for each
# class (None for none), then the second.
_PLAQUE_STATE = {
    None: "M17.46 45.43 17.72 45.17V44.66L17.46 44.4H16.89V44.13H17.24V44.29H17.7V44.01L17.44 43.75H16.69L16.43 44.01V44.52L16.69 44.78H17.26V45.05H16.89V44.89H16.42V45.17L16.68 45.43ZM17.89 44.18H18.3V45.43H18.78V44.18H19.19V43.75H17.89ZM19.76 45.43V45.16L19.78 45.1H20.3L20.31 45.16V45.43H20.79V45.1L20.37 43.75H19.7L19.28 45.1V45.43ZM20.04 44.13 20.21 44.71H19.86ZM20.89 44.18H21.3V45.43H21.78V44.18H22.19V43.75H20.89ZM23.6 45.43V45H22.91V44.77H23.41V44.41H22.91V44.18H23.59V43.75H22.43V45.43Z",
    1: "M15.76 45.43V45.02H15.52V43.75H15.18L14.78 44V44.23H15.06V45.02H14.79V45.43ZM16.35 45.43V45.16L16.36 45.1H16.89L16.9 45.16V45.43H17.38V45.1L16.96 43.75H16.29L15.87 45.1V45.43ZM16.63 44.13 16.8 44.71H16.45ZM19.07 45.43 19.33 45.17V44.66L19.07 44.4H18.5V44.13H18.84V44.29H19.31V44.01L19.05 43.75H18.29L18.03 44.01V44.52L18.29 44.78H18.86V45.05H18.5V44.89H18.03V45.17L18.29 45.43ZM19.5 44.18H19.9V45.43H20.38V44.18H20.79V43.75H19.5ZM21.37 45.43V45.16L21.38 45.1H21.91L21.92 45.16V45.43H22.4V45.1L21.98 43.75H21.31L20.89 45.1V45.43ZM21.64 44.13 21.82 44.71H21.47ZM22.5 44.18H22.9V45.43H23.38V44.18H23.79V43.75H22.5ZM25.21 45.43V45H24.51V44.77H25.02V44.41H24.51V44.18H25.19V43.75H24.03V45.43Z",
    2: "M15.89 45.43V45.03H15.09V44.86H15.62L15.88 44.59V44.01L15.62 43.75H14.9L14.63 44.01V44.33H15.1V44.15H15.42V44.47H14.89L14.63 44.73V45.43ZM16.55 45.43V45.16L16.57 45.1H17.09L17.1 45.16V45.43H17.58V45.1L17.16 43.75H16.49L16.07 45.1V45.43ZM16.83 44.13 17.01 44.71H16.65ZM19.27 45.43 19.53 45.17V44.66L19.27 44.4H18.7V44.13H19.05V44.29H19.51V44.01L19.25 43.75H18.5L18.23 44.01V44.52L18.5 44.78H19.07V45.05H18.7V44.89H18.23V45.17L18.49 45.43ZM19.7 44.18H20.11V45.43H20.59V44.18H20.99V43.75H19.7ZM21.57 45.43V45.16L21.59 45.1H22.11L22.12 45.16V45.43H22.6V45.1L22.18 43.75H21.51L21.09 45.1V45.43ZM21.85 44.13 22.02 44.71H21.67ZM22.7 44.18H23.11V45.43H23.59V44.18H23.99V43.75H22.7ZM25.41 45.43V45H24.71V44.77H25.22V44.41H24.71V44.18H25.4V43.75H24.23V45.43Z",
    3: "M15.87 44.01 15.61 43.75H14.86L14.6 44.01V44.27H15.06V44.13H15.41V44.36L15.35 44.41H15.01V44.75H15.37L15.42 44.8V45.05H15.06V44.91H14.6V45.17L14.86 45.43H15.62L15.89 45.17V44.76L15.7 44.58L15.87 44.41ZM16.55 45.43V45.16L16.56 45.1H17.08L17.1 45.16V45.43H17.58V45.1L17.15 43.75H16.49L16.07 45.1V45.43ZM16.82 44.13 17 44.71H16.64ZM19.26 45.43 19.52 45.17V44.66L19.26 44.4H18.69V44.13H19.04V44.29H19.5V44.01L19.24 43.75H18.49L18.23 44.01V44.52L18.49 44.78H19.06V45.05H18.69V44.89H18.23V45.17L18.49 45.43ZM19.69 44.18H20.1V45.43H20.58V44.18H20.99V43.75H19.69ZM21.56 45.43V45.16L21.58 45.1H22.1L22.12 45.16V45.43H22.6V45.1L22.17 43.75H21.51L21.08 45.1V45.43ZM21.84 44.13 22.02 44.71H21.66ZM22.69 44.18H23.1V45.43H23.58V44.18H23.99V43.75H22.69ZM25.4 45.43V45H24.71V44.77H25.21V44.41H24.71V44.18H25.39V43.75H24.23V45.43Z",
    4: "M15.29 45.14V45.43H15.76V45.14H15.98V44.78H15.76V44.46H15.3V44.78H15.04L15.47 44.04V43.75H14.99V43.99L14.54 44.78V45.14ZM16.55 45.43V45.16L16.57 45.1H17.09L17.11 45.16V45.43H17.59V45.1L17.16 43.75H16.5L16.07 45.1V45.43ZM16.83 44.13 17.01 44.71H16.65ZM19.27 45.43 19.53 45.17V44.66L19.27 44.4H18.7V44.13H19.05V44.29H19.51V44.01L19.25 43.75H18.5L18.24 44.01V44.52L18.5 44.78H19.07V45.05H18.7V44.89H18.23V45.17L18.5 45.43ZM19.7 44.18H20.11V45.43H20.59V44.18H21V43.75H19.7ZM21.57 45.43V45.16L21.59 45.1H22.11L22.13 45.16V45.43H22.61V45.1L22.18 43.75H21.52L21.09 45.1V45.43ZM21.85 44.13 22.03 44.71H21.67ZM22.7 44.18H23.11V45.43H23.59V44.18H24V43.75H22.7ZM25.41 45.43V45H24.72V44.77H25.22V44.41H24.72V44.18H25.4V43.75H24.24V45.43Z",
    5: "M14.63 44.45 14.9 44.71H15.42V45.03H15.1V44.85H14.63V45.17L14.9 45.43H15.62L15.88 45.17V44.59L15.62 44.32H15.1V44.15H15.86V43.75H14.63ZM16.54 45.43V45.16L16.56 45.1H17.08L17.09 45.16V45.43H17.57V45.1L17.15 43.75H16.49L16.06 45.1V45.43ZM16.82 44.13 17 44.71H16.64ZM19.26 45.43 19.52 45.17V44.66L19.26 44.4H18.69V44.13H19.04V44.29H19.5V44.01L19.24 43.75H18.49L18.23 44.01V44.52L18.49 44.78H19.06V45.05H18.69V44.89H18.22V45.17L18.48 45.43ZM19.69 44.18H20.1V45.43H20.58V44.18H20.99V43.75H19.69ZM21.56 45.43V45.16L21.58 45.1H22.1L22.11 45.16V45.43H22.59V45.1L22.17 43.75H21.5L21.08 45.1V45.43ZM21.84 44.13 22.01 44.71H21.66ZM22.69 44.18H23.1V45.43H23.58V44.18H23.99V43.75H22.69ZM25.4 45.43V45H24.71V44.77H25.21V44.41H24.71V44.18H25.39V43.75H24.23V45.43Z",
    6: "M15.63 45.43 15.89 45.17V44.66L15.63 44.4H15.09V44.13H15.4V44.26H15.87V44.01L15.61 43.75H14.89L14.63 44.01V45.17L14.89 45.43ZM15.09 44.76H15.43V45.05H15.09ZM16.55 45.43V45.16L16.57 45.1H17.09L17.1 45.16V45.43H17.58V45.1L17.16 43.75H16.49L16.07 45.1V45.43ZM16.83 44.13 17.01 44.71H16.65ZM19.27 45.43 19.53 45.17V44.66L19.27 44.4H18.7V44.13H19.05V44.29H19.51V44.01L19.25 43.75H18.5L18.23 44.01V44.52L18.5 44.78H19.07V45.05H18.7V44.89H18.23V45.17L18.49 45.43ZM19.7 44.18H20.11V45.43H20.59V44.18H20.99V43.75H19.7ZM21.57 45.43V45.16L21.59 45.1H22.11L22.12 45.16V45.43H22.6V45.1L22.18 43.75H21.51L21.09 45.1V45.43ZM21.85 44.13 22.02 44.71H21.67ZM22.7 44.18H23.11V45.43H23.59V44.18H23.99V43.75H22.7ZM25.41 45.43V45H24.71V44.77H25.22V44.41H24.71V44.18H25.4V43.75H24.23V45.43Z",
    7: "M15.46 45.43V45.08L15.9 44.29V43.75H14.88L14.62 44.01V44.34H15.09V44.16H15.43V44.21L14.98 45.02V45.43ZM16.5 45.43V45.16L16.51 45.1H17.03L17.05 45.16V45.43H17.53V45.1L17.11 43.75H16.44L16.02 45.1V45.43ZM16.77 44.13 16.95 44.71H16.59ZM19.21 45.43 19.47 45.17V44.66L19.21 44.4H18.64V44.13H18.99V44.29H19.46V44.01L19.19 43.75H18.44L18.18 44.01V44.52L18.44 44.78H19.01V45.05H18.64V44.89H18.18V45.17L18.44 45.43ZM19.64 44.18H20.05V45.43H20.53V44.18H20.94V43.75H19.64ZM21.51 45.43V45.16L21.53 45.1H22.05L22.07 45.16V45.43H22.55V45.1L22.12 43.75H21.46L21.03 45.1V45.43ZM21.79 44.13 21.97 44.71H21.61ZM22.64 44.18H23.05V45.43H23.53V44.18H23.94V43.75H22.64ZM25.35 45.43V45H24.66V44.77H25.16V44.41H24.66V44.18H25.34V43.75H24.18V45.43Z",
}
_PLAQUE_CHAMPIONS = "M13.72 48.05 13.98 47.79V47.39H13.5V47.62H13.1V46.8H13.5V47.03H13.98V46.63L13.72 46.37H12.88L12.62 46.63V47.79L12.88 48.05ZM14.28 48.05H14.76V47.41H15.26V48.05H15.74V46.37H15.26V47H14.76V46.37H14.28ZM16.46 48.05V47.78L16.48 47.72H17L17.02 47.78V48.05H17.5V47.72L17.07 46.37H16.41L15.98 47.72V48.05ZM16.74 46.75 16.92 47.33H16.56ZM18.21 48.05V47.5C18.21 47.4 18.2 47.25 18.18 47.13L18.5 47.45V47.76H18.95V47.45L19.27 47.13C19.26 47.25 19.25 47.4 19.25 47.5V48.05H19.72V46.37H19.25V46.55L18.73 47.07L18.21 46.55V46.37H17.74V48.05ZM20.58 48.05V47.57H21.13L21.45 47.25V46.63L21.19 46.37H20.1V48.05ZM20.58 47.16V46.8H20.97V47.11L20.92 47.16ZM21.74 48.05H22.22V46.37H21.74ZM23.7 48.05 23.96 47.79V46.63L23.7 46.37H22.8L22.54 46.63V47.79L22.8 48.05ZM23.02 46.8H23.48V47.62H23.02ZM24.75 48.05V47.55C24.75 47.45 24.74 47.29 24.73 47.18L25.31 47.84V48.05H25.78V46.37H25.31V46.87C25.31 46.97 25.32 47.13 25.34 47.24L24.75 46.58V46.37H24.28V48.05ZM27.13 48.05 27.39 47.79V47.28L27.13 47.02H26.56V46.75H26.91V46.91H27.37V46.63L27.11 46.37H26.36L26.09 46.63V47.14L26.36 47.4H26.93V47.67H26.56V47.51H26.09V47.79L26.35 48.05Z"


def plaque(clazz: int | None = None) -> str:
    """The trophy's plaque as an SVG path: "3A STATE CHAMPIONS", or "STATE CHAMPIONS" without *clazz*."""
    return _PLAQUE_STATE.get(clazz, _PLAQUE_STATE[None]) + _PLAQUE_CHAMPIONS


def _plaque_outlines(clazz: int | None) -> list[list[tuple[float, float]]]:
    """``plaque()``'s outlines as points. Its path uses only M, L, H, V, C and Z, a pair after M or L being a line."""
    outlines: list[list[tuple[float, float]]] = []
    for command, numbers in re.findall(r"([MLHVCZ])([^MLHVCZ]*)", plaque(clazz)):
        flat = [float(n) for n in numbers.split()]
        points = list(zip(flat[::2], flat[1::2], strict=True)) if command in "MLC" else []
        if command == "M":
            outlines.append(points)
        elif command == "L":
            outlines[-1] += points
        elif command == "H":
            outlines[-1] += [(x, outlines[-1][-1][1]) for x in flat]
        elif command == "V":
            outlines[-1] += [(outlines[-1][-1][0], y) for y in flat]
        elif command == "C":
            for i in range(0, len(points), 3):
                outlines[-1] += _curve(outlines[-1][-1], *points[i : i + 3], steps=8)
    return outlines


@cache
def trophy(height: int, clazz: int | None = None) -> Image.Image:
    """The state championship trophy, *height* px tall (RGBA), with *clazz* on its plaque, drawn 4x and scaled
    down for smooth edges."""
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

    rect(5.5, 50, 29, 4.5, 0.1, "#6B4426")
    rect(8, 40.5, 24, 10.5, 0.1, "#8A5A33")
    rect(10.5, 42.6, 19, 6.6, 0.06, "#1F1F1F")
    draw.polygon([pt(p) for p in _FOOT], fill="#C8961C")
    rect(18.3, 31, 3.4, 6, 0, "#C8961C")
    draw.polygon([pt(p) for p in [(15, 28), (25, 28), (23, 31.8), (17, 31.8)]], fill="#D9A520")
    ellipse(20, 28, 5, 1, "#A87A12")
    ellipse(20, 15, 11, 13.6, "#D9A520")
    stroke(_HIGHLIGHT, "#F3D27A", 1)
    rect(19.925, 1.475, 0.15, 27.055, 0, "#A87A12")  # the seam, and under the laces a wider one
    rect(19.55, 3.172, 0.9, 16.507, 0, "#A87A12")
    for line in _LACES:
        stroke(line, "#A87A12", 1.2)
    letters = Image.new("L", img.size, 0)
    for points in _plaque_outlines(clazz):  # a hole's outline (in an A or an O) clears what its letter filled
        one = Image.new("L", img.size, 0)
        ImageDraw.Draw(one).polygon([pt(p) for p in points], fill=255)
        letters = ImageChops.difference(letters, one)
    img.paste("#C9A33A", (0, 0), letters)
    return img.resize((round(img.width / 4), height), Image.LANCZOS)
