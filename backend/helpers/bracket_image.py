"""The whole bracket as one image, to share: one half as a square, or both halves side by side.

Two versions. **Projected odds**: every open spot shows the team the bracket page shows there
(``static_pages.round_picks``: no team in two spots of one round) with its Projected chance of being
there. **Blank**: only what's settled, locked-in teams and results; an open first-round spot shows
the seed that goes there, a later one stays empty. A season that's over is the same either way.

Each in the site's two themes: dark, and light (for print). Teams carry their helmets, drawn in
their colors as the site's ``genericHelmet`` SVG draws them (Pillow can't read SVG, so its shapes
are traced here). A team with an uploaded helmet image would still get the drawn one; none has one
yet.

Pure, like ``share_cards``: it takes the API's ``/bracket/matchups`` games and played results and
returns a Pillow image. ``backend/prefect/share_assets_pipeline.py`` writes the files. The image
says what it shows (the class, the half, the version) and where its numbers are from (the stamp), so
a copy passed around stays honest.
"""

from __future__ import annotations

from functools import cache

from PIL import Image

from backend.helpers.marks import THEMES, Theme, _curve, helmet, helmet_art, team_icon  # noqa: F401 (re-exported: the images import them from here too)
from backend.helpers.share_cards import (
    _inter,
    _nippo,
    _tracked,
    _tracked_width,
    brand_footer,
    fit,
    format_pct,
    odds_bucket,
    smooth_draw,
    theme_name,
)
from backend.helpers.static_pages import (
    HALF_NAMES,
    _game_order,
    initials,
    locked_team,
    occupants,
    position_name,
    projected_champion,
    round_picks,
    settled_host,
    team_in_game,
    tree_columns,
    venue_name,
)

SQUARE = (2000, 2000)  # one half
PORTRAIT = (2160, 2700)  # both halves, one over the other, 4:5: the image to share
MODE = "projected"  # the odds version is Projected only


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


def is_final(games: list[dict], results: dict) -> bool:
    """Every game, the championship included, has been played."""
    return bool(games) and all(g["id"] in results for g in games)


def picks_for(games: list[dict], results: dict) -> dict[str, str]:
    """The team each open spot shows, the bracket page's way (``round_picks`` over every round)."""
    picks: dict[str, str] = {}
    for col in tree_columns(games):
        picks.update(round_picks(col, MODE, results))
    return picks


def slot(game: dict, key: str, results: dict, seeds: dict, picks: dict, blank: bool) -> dict:
    """What one side of a game shows: {"name", "sub", "pct", "score", "kind"}.

    ``kind`` is "won" or "lost" (a played game, with its score and the team's seed), "locked" (a team sure to be there,
    with its seed), "bye", "pick" (Projected: a team that could be there, with its chance), "open"
    (blank: the seed that goes there in the first round, else nothing) or "empty" (no team can).
    """
    side = game[f"side_{key}"]
    view = {"name": "", "sub": "", "pct": None, "score": None, "kind": "open"}
    result = results.get(game["id"])
    if result:
        team = locked_team(side) or (result["winner"] if key == "a" else result["loser"])
        won = team == result["winner"]
        score = result.get("winner_score") if won else result.get("loser_score")
        seed = seeds.get(team)  # the seed it played as
        sub = position_name(*seed) if seed else ""
        return {**view, "name": team or "", "sub": sub, "score": score, "kind": "won" if won else "lost"}
    locked = locked_team(side)
    if locked:
        seed = seeds.get(locked)
        return {**view, "name": locked, "sub": position_name(*seed) if seed else "", "kind": "locked"}
    if side.get("bye"):
        return {**view, "name": "BYE", "kind": "bye"}
    feeders = side.get("feeders") or []
    first = len(feeders) == 1
    if blank:
        return {**view, "name": position_name(feeders[0]["region"], feeders[0]["seed"]) if first else ""}
    listed = occupants(side, MODE)
    if not listed:
        return {**view, "name": "No team can get here", "kind": "empty"}
    pick = picks.get(f"{game['id']}:{key}")
    shown = next((o for o in listed if o["team"] == pick), listed[0])
    if first:
        sub = position_name(feeders[0]["region"], feeders[0]["seed"])
    else:
        sub = f"+{len(listed) - 1} more" if len(listed) > 1 else ""
    return {**view, "name": shown["team"], "sub": sub, "pct": shown["p"], "kind": "pick"}


def _half_rounds(games: list[dict], half: str) -> list[list[dict]]:
    """One half's rounds, first to last, each its games in bracket order (ids "{half}-{round}-{game}")."""
    rounds: dict[int, list[tuple[int, dict]]] = {}
    for g in games:
        parts = g["id"].split("-")
        if parts[0] == half and len(parts) == 3:
            rounds.setdefault(int(parts[1]), []).append((int(parts[2]), g))
    return [[g for _, g in sorted(rounds[k], key=lambda x: x[0])] for k in sorted(rounds)]


def _centers(rounds: list[list[dict]], top: float, height: float) -> list[list[float]]:
    """Each game's vertical center: the first round evenly spaced, each later game between the two feeding it."""
    if not rounds:
        return []
    pitch = height / len(rounds[0])
    centers = [[top + pitch * (i + 0.5) for i in range(len(rounds[0]))]]
    for k in range(1, len(rounds)):
        prev = centers[-1]
        centers.append([(prev[2 * i] + prev[min(2 * i + 1, len(prev) - 1)]) / 2 for i in range(len(rounds[k]))])
    return centers


class _Painter:
    """Draws cards and lines at one scale, in one theme."""

    def __init__(self, img: Image.Image, card_w: float, row_h: float, theme: Theme, teams: dict):
        self.img = img
        self.draw = smooth_draw(img)
        self.theme = theme
        self.teams = teams
        self.mark = round(row_h * 0.62)
        self.w = card_w
        self.row_h = row_h
        self.h = 2 * row_h + 6
        self.name = _inter(round(row_h * 0.44), 600)
        self.name_light = _inter(round(row_h * 0.44), 400)
        self.sub = _inter(round(row_h * 0.3), 400)
        self.pill = _inter(round(row_h * 0.34), 600)

    def card(self, game: dict, x: float, cy: float, rows: list[dict]) -> None:
        """A game's card, its left edge at *x*, centered on *cy*: one row per side, home team last."""
        top = cy - self.h / 2
        t = self.theme
        self.draw.rounded_rectangle((x, top, x + self.w, top + self.h), radius=10, fill=t.card, outline=t.edge, width=2)
        self.draw.line((x + 12, cy, x + self.w - 12, cy), fill=t.rule, width=2)
        for i, view in enumerate(rows):
            self._row(view, x, top + 3 + i * self.row_h)

    def _mark(self, team: str, x: float, mid: float, opponent: str | None = None) -> None:
        """A team's helmet (the one set for its game against *opponent*, if any) or one in its colors; its
        initials when it has no colors."""
        _mark(self.img, self.draw, self.theme, self.teams, team, x, mid, self.mark, opponent)

    def _row(self, view: dict, x: float, top: float) -> None:
        """One side: its helmet and name (and seed or position under it), then its score or chance on the right."""
        t = self.theme
        pad = 16
        right = x + self.w - pad
        mid = top + self.row_h / 2
        value_w = 0.0
        if view["kind"] in ("won", "lost", "locked", "pick") and view["name"]:
            self._mark(view["name"], x + pad, mid, view.get("vs"))
            x += self.mark + 10
        if view["score"] is not None:
            font = self.name if view["kind"] == "won" else self.name_light
            text = str(view["score"])
            self.draw.text(
                (right, mid), text, font=font, fill=t.text if view["kind"] == "won" else t.text_2, anchor="rm"
            )
            value_w = self.draw.textlength(text, font=font) + 12
        elif view["pct"] is not None:
            pill_w = self.row_h * 1.35
            pill_h = self.row_h * 0.62
            box = (right - pill_w, mid - pill_h / 2, right, mid + pill_h / 2)
            self.draw.rounded_rectangle(box, radius=6, fill=t.odds[odds_bucket(view["pct"])])
            self.draw.text((right - 10, mid), format_pct(view["pct"]), font=self.pill, fill=t.odds_text, anchor="rm")
            value_w = pill_w + 12
        width = right - (x + pad) - value_w
        muted = view["kind"] in ("open", "empty", "bye", "lost")
        font = self.name_light if view["kind"] in ("open", "empty", "lost") else self.name
        # A long name steps down in size (twice at most) before it's ever cut short.
        weight = 400 if font is self.name_light else 600
        for scale in (0.86, 0.74):
            if self.draw.textlength(view["name"], font=font) <= width:
                break
            font = _inter(round(self.name.size * scale), weight)
        if view["sub"]:
            self.draw.text(
                (x + pad, mid - 2),
                fit(self.draw, view["name"], font, width),
                font=font,
                fill=t.text_2 if muted else t.text,
                anchor="ls",
            )
            self.draw.text(
                (x + pad, mid + 4),
                fit(self.draw, view["sub"], self.sub, width),
                font=self.sub,
                fill=t.text_2,
                anchor="lt",
            )
        elif view["name"]:
            self.draw.text(
                (x + pad, mid),
                fit(self.draw, view["name"], font, width),
                font=font,
                fill=t.text_2 if muted else t.text,
                anchor="lm",
            )

    def join(self, x_from: float, y_from: float, x_to: float, y_to: float) -> None:
        """An elbow from one card's edge to the next round's card: across, up or down, across."""
        mid = (x_from + x_to) / 2
        self.draw.line(
            [(x_from, y_from), (mid, y_from), (mid, y_to), (x_to, y_to)], fill=self.theme.line, width=3, joint="curve"
        )


def _mark(
    img: Image.Image, draw, t: Theme, teams: dict, team: str, x: float, mid: float, size: int, opponent: str | None = None
) -> None:
    """*team*'s helmet (its artwork, the one set for its game against *opponent* when *teams* has one, else
    one in its colors), *size* px, its left at *x* and centered on *mid*; its initials in a circle when it
    has neither."""
    top = round(mid - size / 2)
    icon = team_icon(team_in_game(teams, team, opponent), size, t.pale_edge)
    if icon is not None:
        img.paste(icon, (round(x), top), icon)
        return
    draw.rounded_rectangle((x, top, x + size, top + size), radius=size / 2, fill=t.rule)
    draw.text((x + size / 2, mid), initials(team), font=_inter(round(size * 0.4), 600), fill=t.text_2, anchor="mm")


def _rows(game: dict, results: dict, seeds: dict, picks: dict, blank: bool, season: int | None = None) -> list[dict]:
    """Both sides of a game, top to bottom as the bracket page orders them (home team last; the championship's
    designated home team, in *season*)."""
    order, _ = _game_order(game, settled_host(game, MODE), season)
    views = [slot(game, k, results, seeds, picks, blank) for k in order]
    # Both teams known (played or locked in): each is drawn in the helmet set for this game, if any.
    if all(v["kind"] in ("won", "lost", "locked") and v["name"] for v in views):
        views[0]["vs"], views[1]["vs"] = views[1]["name"], views[0]["name"]
    return views


def _header(draw, t: Theme, pad: int, title: str, subtitle: str) -> float:
    """Title and subtitle (none when it's ""); returns where the bracket may start."""
    draw.text((pad, pad + 70), title, font=_nippo(88), fill=t.text, anchor="ls")
    if not subtitle:
        return pad + 132
    draw.text((pad, pad + 128), subtitle, font=_inter(36, 500), fill=t.text_2, anchor="ls")
    return pad + 190


def _footer(draw, t: Theme, size: tuple[int, int], pad: int, stamp: str) -> float:
    """The stamp and the site's address along the bottom; returns where the bracket must end."""
    return brand_footer(draw._img, theme_name(t), pad - 8, stamp, 40, 30, t.text_2)


def _label(draw, t: Theme, name: str, x: float, width: float, base: float, font) -> None:
    """A round's name over its column, letter-spaced and centered."""
    text = name.upper()
    _tracked(draw, (x + (width - _tracked_width(draw, text, font, 1.5)) / 2, base), text, font, t.text_2, 1.5)


def _subtitle(final: bool, blank: bool, open_spots: bool) -> str:
    """What the image shows, where it needs saying: that the Projected odds pick one team for each open
    spot, when there's one. The footer says which odds; a blank or finished bracket needs nothing."""
    if final or blank or not open_spots:
        return ""
    return "Each open spot shows one team that could be there, and their chance"


def has_open_spots(games: list[dict], results: dict, seeds: dict, view: str = "all") -> bool:
    """Whether any spot in *view*'s games ("all", or a half: "N", "S") shows one team that could
    be there rather than a team sure to be."""
    picks = picks_for(games, results)
    half = "" if view == "all" else view
    shown = [g for g in games if not half or g["id"].startswith(f"{half}-")]
    return any(r["kind"] == "pick" for g in shown for r in _rows(g, results, seeds, picks, False))


# The trophy over a finished season's championship game, in px, and under it (over the card) the champion's
# helmet artwork when it has some: at most CHAMP_HELMET px wide, CHAMP_HELMET_H tall, CROWN_GAP under the trophy.
TROPHY_H = 260
CHAMP_HELMET = 250
CHAMP_HELMET_H = 214
CROWN_GAP = 20


def _champion_art(results: dict, teams: dict) -> Image.Image | None:
    """The champion's helmet artwork for over its championship game, or None (not played, or no artwork)."""
    final = results.get("final") or {}
    champion = final.get("winner")
    # The helmet it wore in the championship game, when one was set for it.
    url = (team_in_game(teams, champion, final.get("loser")) or {}).get("helmet_url") if champion else None
    return helmet_art(url, CHAMP_HELMET, CHAMP_HELMET_H) if url else None


def crown_height(results: dict, teams: dict) -> int:
    """How far over the championship card its trophy and the champion's helmet reach (0 before it's played)."""
    if not (results.get("final") or {}).get("winner"):
        return 0
    art = _champion_art(results, teams)
    return 32 + TROPHY_H + (CROWN_GAP + CHAMP_HELMET_H if art is not None else 0)


def _projected_champion(draw, t: Theme, champ: dict, x: float, room: float, y: float, card_w: float) -> None:
    """The projected champion, centered under the championship card at baseline *y*: "Projected champion"
    over "Winona · 22%"."""
    label_font, team_font = _inter(24, 500), _inter(30, 600)
    label = "Projected champion"
    draw.text(
        (x + (card_w - draw.textlength(label, font=label_font)) / 2, y),
        label,
        font=label_font,
        fill=t.text_2,
        anchor="ls",
    )
    pct = f" · {format_pct(champ['p'])}"
    name = fit(draw, champ["team"], team_font, room - draw.textlength(pct, font=team_font))
    width = draw.textlength(name + pct, font=team_font)
    left = x + (card_w - width) / 2
    draw.text((left, y + 40), name, font=team_font, fill=t.text, anchor="ls")
    draw.text((left + draw.textlength(name, font=team_font), y + 40), pct, font=team_font, fill=t.text_2, anchor="ls")


def render_bracket_image(
    clazz: int,
    season: int,
    games: list[dict],
    results: dict,
    seeds: dict,
    view: str,
    blank: bool,
    stamp: str,
    teams: dict | None = None,
    theme: str = "dark",
    venue: dict | None = None,
) -> Image.Image:
    """The bracket image: *view* "N" or "S" (that half, square) or "all" (both halves, wide), in
    *theme* "dark" or "light".

    *results* are played games by id (``static_pages.layout_results``); *seeds* each locked-in team's
    (region, seed) (``static_pages.locked_seeds``); *stamp* where the numbers are from; *teams* the
    API's teams by school, for their helmets; *venue* the class's championship venue (the API's
    ``/championships`` location), named under the championship game when it's on record.
    """
    t = THEMES[theme]
    final = is_final(games, results)
    blank = blank or final
    size = PORTRAIT if view == "all" else SQUARE
    pad = 72
    img = Image.new("RGB", size, t.bg)
    draw = smooth_draw(img)
    title = f"{season} Class {clazz}A Bracket" + ("" if view == "all" else f" · {HALF_NAMES.get(view, view)}")
    top = _header(draw, t, pad, title, _subtitle(final, blank, has_open_spots(games, results, seeds, view)))
    bottom = _footer(draw, t, size, pad, stamp)
    if view == "all":
        _portrait_body(img, t, pad, top + 20, bottom, games, results, seeds, blank, teams, venue, season)
    else:
        _body(
            img,
            t,
            pad,
            top,
            bottom,
            games,
            results,
            seeds,
            view,
            blank,
            teams,
            venue,
            projected_line=True,
            season=season,
        )
    return img


def _body(
    img: Image.Image,
    t: Theme,
    pad: int,
    top: float,
    bottom: float,
    games: list[dict],
    results: dict,
    seeds: dict,
    view: str,
    blank: bool,
    teams: dict | None,
    venue: dict | None,
    projected_line: bool,
    labels: bool = True,
    season: int | None = None,
) -> None:
    """The bracket itself between *top* and *bottom*: round labels (unless not *labels*: the room's kept),
    cards, connectors, and under the championship game its venue and the champion (or, when
    *projected_line*, the projected one)."""
    size = img.size
    draw = smooth_draw(img)
    picks = {} if blank else picks_for(games, results)
    labels_h = 44
    body_top, body_h = top + labels_h, bottom - top - labels_h

    halves = ["N", "S"] if view == "all" else [view]
    rounds = {h: _half_rounds(games, h) for h in halves}
    depth = max((len(r) for r in rounds.values()), default=0)
    if not depth:
        return
    final_game = next((g for g in games if g["id"] == "final"), None) if view == "all" else None
    cols = depth * len(halves) + (1 if final_game else 0)
    gap = 56
    card_w = (size[0] - 2 * pad - gap * (cols - 1)) / cols
    first = max(len(r[0]) for r in rounds.values() if r)
    row_h = min(64.0, body_h / first * 0.4)
    paint = _Painter(img, card_w, row_h, t, teams or {})
    label_font = _nippo(26)

    def column_x(h: str, k: int) -> float:
        """Left edge of round *k*'s column: the north half reads left to right, the south half (wide) right to left."""
        index = k if h == halves[0] else cols - 1 - k
        return pad + index * (card_w + gap)

    sf_centers = []
    for h in halves:
        rs = rounds[h]
        centers = _centers(rs, body_top, body_h)
        mirrored = view == "all" and h == "S"
        for k, games_k in enumerate(rs):
            x = column_x(h, k)
            if labels:
                _label(draw, t, games_k[0]["round"], x, card_w, top + 30, label_font)
            for i, g in enumerate(games_k):
                paint.card(g, x, centers[k][i], _rows(g, results, seeds, picks, blank))
                if k + 1 < len(rs):
                    target = centers[k + 1][i // 2]
                    if mirrored:
                        paint.join(x, centers[k][i], column_x(h, k + 1) + card_w, target)
                    else:
                        paint.join(x + card_w, centers[k][i], column_x(h, k + 1), target)
        if rs:
            sf_centers.append((h, column_x(h, len(rs) - 1), centers[-1][0]))
    if final_game:
        x = pad + depth * (card_w + gap)
        cy = sum(c for _, _, c in sf_centers) / len(sf_centers)
        _label(draw, t, final_game["round"], x, card_w, top + 30, label_font)
        paint.card(final_game, x, cy, _rows(final_game, results, seeds, picks, blank, season))
        for h, sx, sy in sf_centers:
            if h == "S":
                paint.join(sx, sy, x + card_w, cy)
            else:
                paint.join(sx + card_w, sy, x, cy)
        _under_final(img, draw, t, paint, final_game, results, x, cy, card_w, gap, venue, projected_line and not blank)


def _under_final(
    img,
    draw,
    t: Theme,
    paint,
    final_game: dict,
    results: dict,
    x: float,
    cy: float,
    card_w: float,
    gap: float,
    venue: dict | None,
    projected_line: bool,
) -> None:
    """Under the championship game's card at (*x*, *cy*): where it's played, then the champion (its trophy
    over the card, with its helmet artwork between them), or with *projected_line* the projected one, each line centered on the card."""
    base = cy + paint.h / 2
    where = venue_name(venue)
    if where:
        font = _inter(24, 500)
        text = fit(draw, where, font, card_w + gap)
        draw.text(
            (x + (card_w - draw.textlength(text, font=font)) / 2, base + 42),
            text,
            font=font,
            fill=t.text_2,
            anchor="ls",
        )
        base += 40
    champion = (results.get("final") or {}).get("winner")
    if champion:
        cup = trophy(TROPHY_H)
        art = _champion_art(results, paint.teams)
        card_top = cy - paint.h / 2
        cup_top = card_top - 32 - cup.height
        if art is not None:  # the champion's helmet over the card, the trophy over the helmet
            art_top = card_top - 32 - art.height
            cup_top = art_top - CROWN_GAP - cup.height
            img.paste(art, (round(x + (card_w - art.width) / 2), round(art_top)), art)
        img.paste(cup, (round(x + (card_w - cup.width) / 2), round(cup_top)), cup)
        font = _inter(30, 600)
        text = fit(draw, f"Champion: {champion}", font, card_w + gap)
        tw = draw.textlength(text, font=font)
        draw.text((x + (card_w - tw) / 2, base + 50), text, font=font, fill=t.text, anchor="ls")
    elif projected_line and (champ := projected_champion(final_game, None)):
        _projected_champion(draw, t, champ, x, card_w + gap, base + 50, card_w)


def _portrait_body(
    img: Image.Image,
    t: Theme,
    pad: int,
    top: float,
    bottom: float,
    games: list[dict],
    results: dict,
    seeds: dict,
    blank: bool,
    teams: dict | None,
    venue: dict | None,
    season: int | None = None,
) -> None:
    """The whole bracket upright, for a post: the north half over the south half, each reading left to
    right, one row of round names between them, and the championship game in a column of its own at
    the right, between the two halves' semifinals."""
    draw = smooth_draw(img)
    gap, mid = 56, 64  # between columns; the round names' row between the halves
    depth = max(len(_half_rounds(games, h)) for h in "NS")
    if not depth:
        return
    card_w = (img.width - 2 * pad - gap * depth) / (depth + 1)
    half_w = round(img.width - card_w - gap)
    labels_h = 44  # each half's own row of round names, left out: the halves keep its room, so less of it
    half_h = (bottom - top - mid + 2 * labels_h) / 2
    semis = []
    for i, h in enumerate("NS"):
        if not _half_rounds(games, h):
            continue
        part = Image.new("RGB", (half_w, round(half_h)), t.bg)
        _body(part, t, pad, 0, half_h, games, results, seeds, h, blank, teams, None, False, labels=False)
        y0 = round(top - labels_h + i * (half_h - labels_h + mid))
        img.paste(part.crop((0, labels_h, half_w, round(half_h))), (0, y0 + labels_h))
        semis.append(y0 + _centers(_half_rounds(games, h), labels_h, half_h - labels_h)[-1][0])
    label_font = _nippo(28)
    names_base = top - labels_h + half_h + mid / 2 + 10
    for k, games_k in enumerate(next((r for h in "NS" if (r := _half_rounds(games, h))), [])):
        _label(draw, t, games_k[0]["round"], pad + k * (card_w + gap), card_w, names_base, label_font)
    final_game = next((g for g in games if g["id"] == "final"), None)
    if not final_game:
        return
    first = max(len(r[0]) for h in "NS" if (r := _half_rounds(games, h)))
    paint = _Painter(img, card_w, min(64.0, (half_h - labels_h) / first * 0.4), t, teams or {})
    x = half_w - pad + gap
    cy = sum(semis) / len(semis)
    # The round's name over its card, or over the trophy once it has a champion (_under_final).
    crown = crown_height(results, teams or {})
    above = cy - paint.h / 2 - (crown + 24 if crown else 30)
    _label(draw, t, final_game["round"], x, card_w, above, _nippo(26))
    picks = {} if blank else picks_for(games, results)
    paint.card(final_game, x, cy, _rows(final_game, results, seeds, picks, blank, season))
    for sy in semis:
        paint.join(half_w - pad, sy, x, cy)
    _under_final(img, draw, t, paint, final_game, results, x, cy, card_w, gap, venue, not blank)


# ------------------------------------------------------------- link preview

# The link preview's shape (1200x630, share_cards.WIDTH/HEIGHT), drawn at three times that and scaled down.
CARD = (3600, 1890)
CARD_SCALE = 3


def title_contenders(game: dict | None, result: dict | None, n: int = 2) -> list[dict]:
    """The *n* teams likeliest to win the championship game in Projected odds, likeliest first, as
    [{team, p}]: each final occupant's ``p_champion_weighted`` (the team pages' chance to win it all).
    A team tied with the last one listed is listed too, so the list never picks between equals.
    [] once the game is played or without Projected odds."""
    if not game or game.get("id") != "final" or result:
        return []
    listed = sorted(
        (
            {"team": o["team"], "p": o["p_champion_weighted"]}
            for k in ("side_a", "side_b")
            for o in game[k]["occupants"]
            if (o.get("p_champion_weighted") or 0) > 0
        ),
        key=lambda c: (-c["p"], c["team"]),
    )
    if len(listed) <= n:
        return listed
    cut = listed[n - 1]["p"]
    return [c for c in listed if c["p"] >= cut]


def _card_header(
    draw, t: Theme, pad: int, title: str, subtitle: str, right: list[tuple[str, str]], label: str, teams: dict
) -> float:
    """The preview's title (and subtitle), with *label* over *right*'s rows (name, value) at the right;
    returns where the bracket may start."""
    width = CARD[0]
    right_w = 0.0
    if right:
        name_font, value_font, label_font = _inter(64, 600), _inter(64, 500), _nippo(36)
        _tracked(
            draw, (width - pad - _tracked_width(draw, label, label_font, 2), pad + 30), label, label_font, t.text_2, 2
        )
        for i, (name, value) in enumerate(right):
            base = pad + 110 + i * 78
            value_text = f"  {value}" if value else ""
            value_w = draw.textlength(value_text, font=value_font)
            name = fit(draw, name, name_font, width * 0.36 - value_w)
            name_w = draw.textlength(name, font=name_font)
            draw.text((width - pad, base), value_text, font=value_font, fill=t.text_2, anchor="rs")
            draw.text((width - pad - value_w, base), name, font=name_font, fill=t.text, anchor="rs")
            mark = 64
            _mark(draw._img, draw, t, teams, name, width - pad - value_w - name_w - 18 - mark, base - 24, mark)
            right_w = max(right_w, name_w + value_w + 18 + mark)
    title_font = _nippo(132)
    draw.text(
        (pad, pad + 104),
        fit(draw, title, title_font, width - 2 * pad - right_w - 80),
        font=title_font,
        fill=t.text,
        anchor="ls",
    )
    if subtitle:
        draw.text((pad, pad + 176), subtitle, font=_inter(50, 500), fill=t.text_2, anchor="ls")
    return pad + 70 + max(176, 110 + 78 * (len(right) - 1) if right else 0)


def _card_footer(draw, t: Theme, pad: int, stamp: str) -> float:
    """The stamp and the site's address, sized to read in a link preview; returns where the bracket must end."""
    return brand_footer(draw._img, theme_name(t), pad - 12, stamp, 64, 56, t.text_2)


def render_bracket_card_image(
    clazz: int,
    season: int,
    games: list[dict],
    results: dict,
    seeds: dict,
    blank: bool,
    stamp: str,
    teams: dict | None = None,
    venue: dict | None = None,
) -> Image.Image:
    """The bracket page's link preview (1200x630, dark): the whole bracket, as the image to share draws it,
    under "2026 Class 3A Bracket" and, at the right, the two teams likeliest to win it all (Projected), or
    once it's played, the champion. *blank* draws only what's settled (no Projected odds)."""
    t = THEMES["dark"]
    final = is_final(games, results)
    blank = blank or final
    pad = 72
    img = Image.new("RGB", CARD, t.bg)
    draw = smooth_draw(img)
    final_game = next((g for g in games if g["id"] == "final"), None)
    champion = (results.get("final") or {}).get("winner")
    if champion:
        right, label = [(champion, "")], "STATE CHAMPION"
    elif blank:
        right, label = [], ""
    else:
        right = [(c["team"], format_pct(c["p"])) for c in title_contenders(final_game, None)]
        label = "LIKELIEST TO WIN IT ALL"
    top = _card_header(draw, t, pad, f"{season} Class {clazz}A Bracket", "", right, label, teams or {})
    bottom = _card_footer(draw, t, pad, stamp)
    _body(
        img, t, pad, top, bottom, games, results, seeds, "all", blank, teams, venue, projected_line=False, season=season
    )
    return img.resize((CARD[0] // CARD_SCALE, CARD[1] // CARD_SCALE), Image.LANCZOS)
