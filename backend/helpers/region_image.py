"""A region as images to share: its overview (standings and remaining games), and its scenarios.

Each is a 4:5 portrait page (1080x1350, drawn at twice that), in the site's two themes, with the
odds in one mode (Projected or Toss-up). An image whose content runs past one page continues on
more, "1 of 3", each page standing on its own (title, stamp, a short standings strip); past
``SHOW_ALL_PAGES`` it stops at ``CAPPED_PAGES`` and points to the region page for the rest.

Every sentence comes from the region page's own builders in ``static_pages`` (which mirror its
JavaScript and are tested against it), so an image says what the page says. Like ``bracket_image``
it's pure: it takes the API's payloads and returns Pillow images; the share-assets pipeline writes
the files. The stamp says what the numbers are from, so a copy passed around stays honest.
"""

from __future__ import annotations

from dataclasses import dataclass

from PIL import Image, ImageDraw

from backend.helpers.bracket_image import THEMES, Theme, team_icon, trophy
from backend.helpers.certainty import CERTAIN_EPS
from backend.helpers.marks import facing_helmet
from backend.helpers.share_cards import (
    SITE_HOST,
    _inter,
    _nippo,
    _tracked,
    _tracked_width,
    brand_footer,
    display_order,
    fit,
    format_pct,
    mode_odds,
    odds_bucket,
    page_status,
    position_labels,
    record_text,
    seeds_settled,
    settled_seed,
    slugify,
    smooth_draw,
    standing_positions,
    theme_name,
)
from backend.helpers.static_pages import (
    complete_scenario_cards,
    initials,
    insight_cards,
    locked_team,
    margin_text,
    region_path,
    remaining_games,
    team_in_game,
    tie_heading,
)

SIZE = (2160, 2700)  # 1080x1350 at 2x
PAD = 104
SHOW_ALL_PAGES = 5  # a list that fits in this many pages is shown in full
LINK_H = 56  # the line over a scenarios page's footer with the region page's address
STANDINGS_W = 1080  # the scenarios' standings column; the games left beside it
MAX_GAMES_SHOWN = 10  # the games left listed beside the standings; more than that, "+N more"
CAPPED_PAGES = 4  # a longer one stops here, and its last page points to the region page for the rest
CLINCHED_BG = "#137252"  # --state-clinched (brand-700), both themes
ELIMINATED_BG = "#B91C1C"  # --state-eliminated
COINFLIP_BG = "#FBBF24"  # --state-coinflip


# ----------------------------------------------------------------- drawing helpers


@dataclass
class _Page:
    """One page being drawn: its image, the theme, and the teams (for helmets)."""

    img: Image.Image
    draw: ImageDraw.ImageDraw
    t: Theme
    teams: dict

    @classmethod
    def new(cls, theme: str, teams: dict, size: tuple[int, int] = SIZE) -> _Page:
        """A blank page in *theme*, *size* pixels (a share image's, unless said)."""
        t = THEMES[theme]
        img = Image.new("RGB", size, t.bg)
        return cls(img, smooth_draw(img), t, teams)

    def helmet(self, school: str, opponent: str, cx: float, top: float, w: int, h: int, facing: str) -> None:
        """*school*'s helmet in its game against *opponent*, facing *facing*, *w* by *h* centered on *cx*
        (``matchupHelmets``); its initials in a circle when it has no helmet."""
        icon = facing_helmet(team_in_game(self.teams, school, opponent), w, h, facing, self.t.pale_edge)
        if icon is not None:
            self.img.paste(icon, (round(cx - w / 2), round(top)), icon)
            return
        size = min(w, h) * 0.8
        mid = top + h / 2
        self.draw.ellipse((cx - size / 2, mid - size / 2, cx + size / 2, mid + size / 2), fill=self.t.rule)
        font = _inter(round(size * 0.4), 600)
        self.draw.text((cx, mid), initials(school), font=font, fill=self.t.text_2, anchor="mm")

    def mark(self, school: str, x: float, mid: float, size: int) -> None:
        """A team's helmet (its artwork, else one in its colors), or its initials in a circle when it has neither."""
        top = round(mid - size / 2)
        icon = team_icon(self.teams.get(school), size, self.t.pale_edge)
        if icon is not None:
            self.img.paste(icon, (round(x), top), icon)
            return
        self.draw.rounded_rectangle((x, top, x + size, top + size), radius=size / 2, fill=self.t.rule)
        font = _inter(round(size * 0.4), 600)
        self.draw.text((x + size / 2, mid), initials(school), font=font, fill=self.t.text_2, anchor="mm")

    def pill(self, right: float, mid: float, p: float | None, w: float, h: float, size: int) -> None:
        """An odds pill, its right edge at *right*, in the odds ramp."""
        box = (right - w, mid - h / 2, right, mid + h / 2)
        self.draw.rounded_rectangle(box, radius=h * 0.2, fill=self.t.odds[odds_bucket(p)])
        self.draw.text((right - 16, mid), format_pct(p), font=_inter(size, 600), fill=self.t.odds_text, anchor="rm")

    def badge(self, x: float, mid: float, kind: str, label: str, size: int = 24) -> float:
        """A status badge (Clinched #1, Eliminated, Coin flip, Semifinalist) at *x*; returns its width. A run
        that's over ("ended") is neutral, as ``.badge--ended`` is: the raised surface, outlined."""
        font = _inter(size, 600)
        w = self.draw.textlength(label, font=font) + size
        if kind == "ended":
            bg, fg = self.t.odds[1], self.t.text  # --odds-1 is --surface-raised in both themes
        else:
            bg = {"eliminated": ELIMINATED_BG, "coinflip": COINFLIP_BG}.get(kind, CLINCHED_BG)
            fg = "#272727" if kind == "coinflip" else "#FFFFFF"
        h = size * 1.55
        box = (x, mid - h / 2, x + w, mid + h / 2)
        self.draw.rounded_rectangle(box, radius=size * 0.35, fill=bg, outline=self.t.rule if kind == "ended" else None)
        self.draw.text((x + size / 2, mid), label, font=font, fill=fg, anchor="lm")
        return w

    def label(self, x: float, base: float, text: str, size: int = 24, color: str | None = None, anchor="ls") -> None:
        """A small letter-spaced label ("REMAINING GAMES")."""
        _tracked(self.draw, (x, base), text.upper(), _nippo(size), color or self.t.text_2, 2, anchor=anchor)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, width: float) -> list[str]:
    """*text* in lines no wider than *width*, broken at spaces (a single overlong word is cut to fit)."""
    lines: list[str] = []
    line = ""
    for word in text.split(" "):
        trial = f"{line} {word}" if line else word
        if draw.textlength(trial, font=font) <= width:
            line = trial
            continue
        if line:
            lines.append(line)
        line = word if draw.textlength(word, font=font) <= width else fit(draw, word, font, width)
    if line:
        lines.append(line)
    return lines


def _header(page: _Page, title: str, subtitle: str, right: list[str]) -> float:
    """Title (and a line under it), with up to two small labels at the right; returns where content starts."""
    d, t = page.draw, page.t
    right_w = max((_tracked_width(d, r.upper(), _nippo(26), 2) for r in right), default=0)
    font = _nippo(124)
    d.text((PAD, PAD + 104), fit(d, title, font, SIZE[0] - 2 * PAD - right_w - 40), font=font, fill=t.text, anchor="ls")
    for i, r in enumerate(right):
        page.label(SIZE[0] - PAD, PAD + 40 + i * 44, r, 26, anchor="rs")
    top = PAD + 104 + 12  # clear of the title's descenders ("Region")
    if subtitle:
        f = _inter(42, 500)
        for line in _wrap(d, subtitle, f, SIZE[0] - 2 * PAD)[:3]:
            top += 62
            d.text((PAD, top), line, font=f, fill=t.text_2, anchor="ls")
    return top + 56


def _footer(page: _Page, stamp: str) -> float:
    """The stamp and the site's address along the bottom; returns where content must end."""
    return brand_footer(page.img, theme_name(page.t), PAD - 16, stamp, 40, 30, page.t.text_2)


def _rule(page: _Page, y: float, x0: float = PAD, x1: float = SIZE[0] - PAD) -> None:
    """A hairline across."""
    page.draw.line((x0, y, x1, y), fill=page.t.rule, width=2)


def _records(team: dict) -> tuple[str, str]:
    """(region, overall) records as the page writes them."""
    r = team["record"]
    return (
        record_text(r["region_wins"], r["region_losses"], r.get("region_ties") or 0),
        record_text(r["wins"], r["losses"], r.get("ties") or 0),
    )


def _badges(team: dict, clazz: int, complete: bool) -> list[tuple[str, str]]:
    """The team's status badges as the page draws them (``statusBadges``)."""
    out = []
    status = page_status(team, clazz, complete)
    if status:
        out.append(status)
    if complete and team.get("coin_flip_needed"):
        out.append(("coinflip", "Coin flip"))
    return out


def _position(page: _Page, x: float, mid: float, team: dict, pos: str, size: int, raised: bool = False) -> None:
    """A row's place, or its seed boxed once nothing can change it (app.js's ``positionCell``). On a *raised*
    row (a team's own, marked), whose fill is the box's, the box is the page's color, outlined."""
    seed = settled_seed(team)
    if not seed:
        page.draw.text((x, mid), pos, font=_inter(size, 600), fill=page.t.text_2, anchor="lm")
        return
    font = _inter(round(size * 0.8), 600)
    h = round(size * 1.4)
    w = max(h, page.draw.textlength(str(seed), font=font) + size * 0.6)
    fill, edge = (page.t.bg, page.t.rule) if raised else (page.t.odds[1], None)
    page.draw.rounded_rectangle((x, mid - h / 2, x + w, mid + h / 2), radius=h * 0.27, fill=fill, outline=edge)
    page.draw.text((x + w / 2, mid), str(seed), font=font, fill=page.t.text, anchor="mm")


# ----------------------------------------------------------------- the overview

ODDS_KEYS = (("p1", "1st"), ("p2", "2nd"), ("p3", "3rd"), ("p4", "4th"), ("p_playoffs", "Playoffs"))


def _standings_table(page: _Page, top: float, clazz: int, payload: dict, mode: str, row_h: float = 112) -> float:
    """The region page's standings table; returns its bottom. Once every seed is settled its odds can't
    change, so they're left out, as the page leaves them out, and the seeds show boxed."""
    d, t = page.draw, page.t
    ordered = display_order(payload["teams"])
    positions = position_labels(standing_positions(ordered))
    complete = not payload.get("remaining_games")
    keys = () if seeds_settled(ordered) else ODDS_KEYS
    right = SIZE[0] - PAD
    pill_w, gap = 150, 14
    pill_rights = [right - (len(keys) - 1 - i) * (pill_w + gap) for i in range(len(keys))]
    overall_right = pill_rights[0] - pill_w - 40 if keys else right
    region_right = overall_right - 140 - (60 if not keys else 0)
    head = top + 30
    page.label(PAD, head, "Standings", 26)
    for (_, name), r in zip(keys, pill_rights, strict=True):
        page.label(r - 16, head, name, 22, anchor="rs")
    page.label(region_right, head, "Region", 22, anchor="rs")
    page.label(overall_right, head, "Overall", 22, anchor="rs")
    y = head + 22
    name_x = PAD + 76 + 76
    for pos, team in zip(positions, ordered, strict=True):
        _rule(page, y)
        mid = y + row_h / 2
        out = team.get("eliminated")
        _position(page, PAD, mid, team, pos, 36)
        page.mark(team["school"], PAD + 70, mid, 64)
        badges = _badges(team, clazz, complete)
        name_font = _inter(42, 600)
        name = fit(d, team["school"], name_font, region_right - 150 - name_x)
        d.text(
            (name_x, mid - (14 if badges else 0)), name, font=name_font, fill=t.text_2 if out else t.text, anchor="lm"
        )
        bx = name_x
        for kind, label in badges:
            bx += page.badge(bx, mid + 30, kind, label, 22) + 10
        reg, ovr = _records(team)
        d.text((region_right, mid), reg, font=_inter(38, 600), fill=t.text_2 if out else t.text, anchor="rm")
        d.text((overall_right, mid), ovr, font=_inter(38, 500), fill=t.text_2, anchor="rm")
        for (key, _), r in zip(keys, pill_rights, strict=True):
            page.pill(r, mid, mode_odds(team, key, mode), pill_w, 64, 34)
        y += row_h
    _rule(page, y)
    return y


def _games_list(page: _Page, top: float, bottom: float, rows: list[dict]) -> tuple[float, int]:
    """The remaining games, in two columns when one won't hold them; returns (bottom, how many didn't fit)."""
    d, t = page.draw, page.t
    page.label(PAD, top + 30, "Remaining games", 26)
    y0 = top + 56
    row_h = 84
    per_col = max(0, int((bottom - y0) // row_h))
    cols = 1 if len(rows) <= per_col else 2
    col_w = (SIZE[0] - 2 * PAD - (60 if cols == 2 else 0)) / cols
    shown = rows[: per_col * cols]
    date_w = max((d.textlength(r["date"], font=_inter(32, 500)) for r in shown), default=0) + 28
    for i, g in enumerate(shown):
        c, r = divmod(i, per_col) if cols == 2 else (0, i)
        x = PAD + c * (col_w + 60)
        mid = y0 + r * row_h + row_h / 2
        d.text((x, mid), g["date"], font=_inter(32, 500), fill=t.text_2, anchor="lm")
        x += date_w
        room = col_w - date_w
        font, joiner_font = _inter(36, 600), _inter(32, 500)
        joiner = f" {g['joiner']} "
        jw = d.textlength(joiner, font=joiner_font)
        each = (room - jw - 2 * 52) / 2
        page.mark(g["first"], x, mid, 42)
        first = fit(d, g["first"], font, each)
        d.text((x + 52, mid), first, font=font, fill=t.text, anchor="lm")
        x += 52 + d.textlength(first, font=font)
        d.text((x, mid), joiner, font=joiner_font, fill=t.text_2, anchor="lm")
        x += jw
        page.mark(g["second"], x, mid, 42)
        d.text((x + 52, mid), fit(d, g["second"], font, each), font=font, fill=t.text, anchor="lm")
    used = (per_col if cols == 2 else len(shown)) if shown else 0
    return y0 + used * row_h, len(rows) - len(shown)


def _ties(page: _Page, top: float, bottom: float, ties: list[dict]) -> bool:
    """How a finished region's ties were broken, step by step, when it all fits; False when it doesn't."""
    d, t = page.draw, page.t
    width = SIZE[0] - 2 * PAD
    step_font, head_font, teams_font = _inter(30, 400), _inter(36, 600), _inter(32, 500)
    blocks = []
    for tie in ties:
        title, names = tie_heading(tie)
        steps = [_wrap(d, f"{i}. {s}", step_font, width - 30) for i, s in enumerate(tie["steps"], start=1)]
        blocks.append((title, _wrap(d, names, teams_font, width), steps))
    need = 56 + sum(48 + 44 * len(n) + sum(42 * len(s) + 8 for s in steps) + 24 for _, n, steps in blocks)
    if top + need > bottom:
        return False
    page.label(PAD, top + 30, "How the ties were broken", 26)
    y = top + 56
    for title, names, steps in blocks:
        y += 44
        d.text((PAD, y), title, font=head_font, fill=t.text, anchor="ls")
        for line in names:
            y += 44
            d.text((PAD, y), line, font=teams_font, fill=t.text_2, anchor="ls")
        for lines in steps:
            for j, line in enumerate(lines):
                y += 42
                d.text((PAD + (30 if j else 0), y), line, font=step_font, fill=t.text, anchor="ls")
            y += 8
        y += 24
    return True


# ----------------------------------------------------------------- a finished region's playoffs


CHAMPION_STEP = "Won the state championship"


def _round_index(game: dict) -> int:
    """A bracket game's round, first round 0 (the championship game last)."""
    return 99 if game["id"] == "final" else int(game["id"].split("-")[1])


def _opponent(game: dict, side: str, results: dict, games: list[dict]) -> str:
    """Who *side*'s team plays in *game*: the locked team, the region seed that goes there, or the
    winner of the game that feeds it."""
    other = game["side_b" if side == "side_a" else "side_a"]
    team = locked_team(other)
    if team:
        return team
    feeders = other.get("feeders") or []
    if len(feeders) == 1:
        return f"the Region {feeders[0]['region']} #{feeders[0]['seed']} seed"
    return "an opponent not yet set"


def _hosts(game: dict, team: str, opponent: str) -> str | None:
    """ "home", "away" or "neutral" for *team* against a known *opponent*; None when it isn't certain."""
    for m in game.get("matchups") or []:
        if {m["team_a"], m["team_b"]} == {team, opponent}:
            host_a = m.get("p_host_a")
            if host_a is None:
                return "neutral"
            p = host_a if m["team_a"] == team else 1 - host_a
            return "home" if p >= 1 else "away" if p <= 0 else None
    return None


def region_seeds(payload: dict) -> dict[str, int]:
    """A finished region's playoff teams and their seeds (each certain of its seed); {} while games remain."""
    if payload.get("remaining_games"):
        return {}
    return {
        t["school"]: k
        for t in payload["teams"]
        for k in (1, 2, 3, 4)
        if (t["odds"].get(f"p{k}") or 0) >= 1 - CERTAIN_EPS
    }


def playoff_road(team: str, games: list[dict], results: dict) -> list[dict]:
    """A team's playoff games, played then the next while it's still in: [{round, kind, opponent,
    score_for, score_against, where, side}], kind "won", "lost" or "next"; *where* is "home", "away" or
    "neutral" when it's certain who hosts (or hosted), else None; *side* is the team's side of the game,
    "a" or "b" (for the championship's designated home team, ``static_pages.championship_home``). A won
    "Championship Game" is the title. *games* are the class's ``/bracket/matchups`` games, *results* the
    played ones (``static_pages.layout_results``)."""
    road = []
    for g in sorted(games, key=lambda g: (_round_index(g), g["id"])):
        res = results.get(g["id"])
        if res and team in (res["winner"], res["loser"]):
            won = res["winner"] == team
            mine, theirs = (
                (res.get("winner_score"), res.get("loser_score"))
                if won
                else (res.get("loser_score"), res.get("winner_score"))
            )
            opponent = res["loser"] if won else res["winner"]
            played_side = next((k for k in ("a", "b") if locked_team(g[f"side_{k}"]) == team), None)
            road.append(
                {
                    "round": g["round"],
                    "kind": "won" if won else "lost",
                    "opponent": opponent,
                    "score_for": mine,
                    "score_against": theirs,
                    "where": _hosts(g, team, opponent) if opponent else None,
                    "side": played_side,
                }
            )
            if not won:
                break
            continue
        side = next((k for k in ("side_a", "side_b") if locked_team(g[k]) == team), None)
        if side and not res:
            opponent = _opponent(g, side, results, games)
            road.append(
                {
                    "round": g["round"],
                    "kind": "next",
                    "opponent": opponent,
                    "score_for": None,
                    "score_against": None,
                    "where": _hosts(g, team, opponent),
                    "side": side.removeprefix("side_"),
                }
            )
            break
    return road


def road_steps(road: list[dict]) -> list[tuple[str, str]]:
    """A playoff road as lines: ("First Round", "Beat Holly Springs 49–8"), ("Quarterfinals", "Lost to
    Noxubee County 33–34"), ("Second Round", "Next: at Hazlehurst" / "Next: vs Kossuth, at home" / "Next:
    vs the Region 5 #4 seed"), and ("", "Won the state championship") after a won final."""
    steps = []
    for r in road:
        if r["kind"] == "next":
            text = f"at {r['opponent']}" if r["where"] == "away" else f"vs {r['opponent']}"
            steps.append((r["round"], f"Next: {text}{', at home' if r['where'] == 'home' else ''}"))
            continue
        score = (
            f" {r['score_for']}\u2013{r['score_against']}"
            if r["score_for"] is not None and r["score_against"] is not None
            else ""
        )
        steps.append((r["round"], f"{'Beat' if r['kind'] == 'won' else 'Lost to'} {r['opponent']}{score}"))
        if r["kind"] == "won" and r["round"] == "Championship Game":
            steps.append(("", CHAMPION_STEP))
    return steps


def region_playoffs(seeds: dict[str, int], games: list[dict], results: dict) -> list[dict]:
    """Each of the region's playoff teams on its road: [{seed, team, steps: [(round, text)]}], seed order
    (``playoff_road`` as ``road_steps``' lines). *seeds* maps the region's seeded teams to their seed."""
    return [
        {"seed": seed, "team": team, "steps": road_steps(playoff_road(team, games, results))}
        for team, seed in sorted(seeds.items(), key=lambda kv: kv[1])
    ]


def _playoffs(page: _Page, top: float, bottom: float, paths: list[dict]) -> bool:
    """The region's playoff teams and their road, when it fits; False when it doesn't."""
    d, t = page.draw, page.t
    round_font, text_font = _inter(30, 600), _inter(34, 500)
    round_w = max((d.textlength(r, font=round_font) for p in paths for r, _ in p["steps"]), default=0) + 36
    need = 56 + sum(76 + 50 * max(1, len(p["steps"])) + 20 for p in paths)
    if not paths or top + need > bottom:
        return False
    page.label(PAD, top + 30, "Playoffs", 26)
    y = top + 56
    for p in paths:
        _rule(page, y)
        mid = y + 40
        d.text((PAD, mid), str(p["seed"]), font=_inter(36, 600), fill=t.text_2, anchor="lm")
        page.mark(p["team"], PAD + 70, mid, 56)
        d.text((PAD + 146, mid), p["team"], font=_inter(40, 600), fill=t.text, anchor="lm")
        block_top = y
        y += 76
        for rnd, text in p["steps"] or [("", "Not yet set")]:
            y += 50
            d.text((PAD + 146, y), rnd, font=round_font, fill=t.text_2, anchor="ls")
            d.text((PAD + 146 + round_w, y), text, font=text_font, fill=t.text, anchor="ls")
        if any(text == CHAMPION_STEP for _, text in p["steps"]):
            # The state champion gets the trophy, at the right of its road.
            cup = trophy(min(240, round(y - block_top - 16)))
            page.img.paste(
                cup, (round(SIZE[0] - PAD - cup.width - 40), round((block_top + y) / 2 - cup.height / 2 + 10)), cup
            )
        y += 20
    return True


def render_region_overview(
    clazz: int,
    region: int,
    season: int,
    payload: dict,
    games: list[dict] | None,
    stamp: str,
    mode: str,
    theme: str = "dark",
    teams: dict | None = None,
    playoffs: list[dict] | None = None,
) -> list[Image.Image]:
    """The region at a glance: its headline, standings with the odds of each seed and the playoffs (in
    *mode*), and the remaining games; once every region game is played, its playoff teams' road
    (*playoffs*, from ``region_playoffs``) and how its ties were broken, as far as they fit. One page;
    what doesn't fit is pointed to on the region page."""
    page = _Page.new(theme, teams or {})
    top = _header(page, f"{season} Region {region}-{clazz}A", payload.get("headline") or "", [])
    bottom = _footer(page, stamp)
    rows = remaining_games(payload.get("remaining_games") or [], games)
    paths = [] if rows else (playoffs or [])
    # The table's rows take the room the rest leaves, from 100px up to 150px each.
    rest_h = (100 + 84 * len(rows)) if rows else (96 + sum(96 + 50 * max(1, len(p["steps"])) for p in paths))
    spare = bottom - top - 52 - rest_h - 40
    row_h = max(100, min(150, spare / max(1, len(payload["teams"]))))
    y = _standings_table(page, top, clazz, payload, mode, row_h)
    if rows:
        y, left_out = _games_list(page, y + 40, bottom, rows)
        if left_out:
            page.draw.text(
                (PAD, y + 40),
                f"+{left_out} more at {SITE_HOST}{region_path(clazz, region)}",
                font=_inter(32, 500),
                fill=page.t.text_2,
                anchor="ls",
            )
        return [page.img]
    notes = []
    if paths and _playoffs(page, y + 40, bottom, paths):
        y += 40 + 56 + sum(76 + 50 * max(1, len(p["steps"])) + 20 for p in paths)
    elif paths:
        notes.append("The playoff teams' road")
    if payload.get("tiebreaks") and not _ties(page, y + 40, bottom - 60 * (len(notes) + 1), payload["tiebreaks"]):
        notes.append("How the ties were broken")
    for i, note in enumerate(notes):
        page.draw.text(
            (PAD, bottom - 20 - 50 * (len(notes) - 1 - i)),
            f"{note}: {SITE_HOST}{region_path(clazz, region)}",
            font=_inter(32, 500),
            fill=page.t.text_2,
            anchor="ls",
        )
    return [page.img]


# ----------------------------------------------------------------- the scenarios

COL_GAP = 40
COL_W = (SIZE[0] - 2 * PAD - COL_GAP) / 2
CARD_PAD = 36


def _strip(page: _Page, top: float, payload: dict, mode: str, team: str | None = None) -> float:
    """A short standings strip in two columns: position, team, region record, playoff odds; *team*'s row
    marked (no rule touches it)."""
    d, t = page.draw, page.t
    ordered = display_order(payload["teams"])
    positions = position_labels(standing_positions(ordered))
    page.label(PAD, top + 30, "Standings", 24)
    page.label(SIZE[0] - PAD, top + 30, "Playoffs", 22, anchor="rs")
    page.label(PAD + COL_W, top + 30, "Playoffs", 22, anchor="rs")
    per_col = (len(ordered) + 1) // 2
    row_h = 70
    y0 = top + 48
    marked = next((i for i, row in enumerate(ordered) if row["school"] == team), None)
    for i, (pos, row) in enumerate(zip(positions, ordered, strict=True)):
        c, r = divmod(i, per_col)
        x = PAD + c * (COL_W + COL_GAP)
        mid = y0 + r * row_h + row_h / 2
        if i == marked:
            fill = t.card if t.edge is None else t.odds[1]  # the light theme's card is the page's own white
            d.rounded_rectangle((x - 12, mid - row_h / 2 + 3, x + COL_W + 12, mid + row_h / 2 - 3), radius=10, fill=fill)
        elif marked is None or not (i == marked + 1 and r):  # the row under the marked one has no rule on top
            _rule(page, mid - row_h / 2, x, x + COL_W)
        out = row.get("eliminated")
        d.text((x, mid), pos, font=_inter(30, 600), fill=t.text_2, anchor="lm")
        page.mark(row["school"], x + 56, mid, 44)
        reg, _ = _records(row)
        right = x + COL_W
        d.text((right - 150, mid), reg, font=_inter(32, 600), fill=t.text_2 if out else t.text, anchor="rm")
        name = fit(d, row["school"], _inter(34, 600), right - 150 - 90 - (x + 112))
        d.text((x + 112, mid), name, font=_inter(34, 600), fill=t.text_2 if out else t.text, anchor="lm")
        page.pill(right, mid, mode_odds(row, "p_playoffs", mode), 124, 50, 28)
    bottom = y0 + per_col * row_h
    for c in (0, 1):
        last = min(len(ordered), (c + 1) * per_col) - 1  # the column's last row
        if last != marked:
            _rule(page, bottom, PAD + c * (COL_W + COL_GAP), PAD + c * (COL_W + COL_GAP) + COL_W)
    return bottom


# A card is drawn twice: once to measure, once on the page. Each piece is a function of (page, x, y,
# draw?) that returns its height, so measuring and drawing can't disagree.


def _cond_text(cond: dict) -> tuple[str | None, str]:
    """A condition as (bold subject, the rest): ("Ridgeland", "beats Greenville by 1–6"), or (None, text)."""
    if cond["type"] == "game_result":
        verb = "loses to" if cond.get("required_result") == "loss" else "beats"
        return cond[
            "school"
        ], f" {verb} {cond['opponent']}{margin_text(cond.get('min_margin'), cond.get('max_margin'))}"
    return None, cond.get("description") or ""


def _conditions(page: _Page, x: float, y: float, width: float, groups: list[list[dict]], draw: bool) -> float:
    """OR-of-AND conditions, one condition a line: AND before each after the first in a way, an OR rule
    between ways. Returns the height."""
    d, t = page.draw, page.t
    bold, plain, small = _inter(32, 600), _inter(32, 400), _inter(22, 600)
    line_h, and_w = 46, 64
    h = 0.0
    for gi, group in enumerate(g for g in groups if g):
        if gi:
            if draw:
                mid = y + h + 30
                d.line((x, mid, x + width, mid), fill=t.rule, width=2)
                tw = _tracked_width(d, "OR", small, 2)
                d.rectangle((x + width / 2 - tw / 2 - 14, mid - 16, x + width / 2 + tw / 2 + 14, mid + 16), fill=t.card)
                _tracked(d, (x + width / 2 - tw / 2, mid + 8), "OR", small, t.text_2, 2)
            h += 60
        for ci, cond in enumerate(group):
            subject, rest = _cond_text(cond)
            left = x + and_w
            room = width - and_w
            if subject:
                room -= 46
            sw = d.textlength(subject, font=bold) if subject else 0
            lines = _wrap(d, rest.strip(), plain, room - sw - 10) if subject else _wrap(d, rest, plain, room)
            if draw:
                base = y + h + 34
                if ci:
                    _tracked(d, (x, base), "AND", small, t.text_2, 2)
                cx = left
                if subject:
                    page.mark(subject, cx, base - 11, 36)
                    cx += 46
                    d.text((cx, base), subject, font=bold, fill=t.text, anchor="ls")
                    cx += sw + 10
                for li, line in enumerate(lines):
                    d.text(
                        (cx if li == 0 else left + (46 if subject else 0), base + li * line_h),
                        line,
                        font=plain,
                        fill=t.text,
                        anchor="ls",
                    )
            h += line_h * max(1, len(lines))
    return h + 8


def _why(page: _Page, x: float, y: float, width: float, why: list[dict], draw: bool) -> float:
    """A scenario's "why this order": each tie, the results that pick it out, and the steps. Returns the height."""
    d, t = page.draw, page.t
    head, body = _inter(30, 600), _inter(28, 400)
    h = 46.0
    if draw:
        _tracked(d, (x, y + 34), "WHY THIS ORDER", _nippo(22), t.text_2, 2)
    for w in why:
        lines = [(head, t.text, s) for s in _wrap(d, w["title"], head, width)]
        if w["when"]:
            lines += [(body, t.text_2, s) for s in _wrap(d, f"{w['when']}:", body, width)]
        for i, step in enumerate(w["steps"], start=1):
            lines += [(body, t.text, s) for s in _wrap(d, f"{i}. {step}", body, width)]
        for font, color, s in lines:
            h += 40
            if draw:
                d.text((x, y + h), s, font=font, fill=color, anchor="ls")
        h += 14
    return h


def _scenario_card(page: _Page, x: float, y: float, card: dict, mode: str, explain: bool, draw: bool) -> float:
    """One way the region can finish: its chance, its seeds, who's out, the results, and (when *explain*)
    why the tied teams are in this order. Returns its height."""
    d, t = page.draw, page.t
    inner = COL_W - 2 * CARD_PAD
    left = x + CARD_PAD
    h = CARD_PAD + 8
    p = card["p_weighted"] if mode == "projected" else card["p"]
    if draw:
        d.text((left, y + h + 34), card["label"], font=_nippo(40), fill=t.text, anchor="ls")
        if p is not None:
            page.pill(x + COL_W - CARD_PAD, y + h + 20, p, 136, 56, 30)
    h += 70
    seed_font, note_font = _inter(32, 600), _inter(26, 400)
    for s in card["seeds"]:
        names = s["teams"] if "teams" in s else [s["team"]]
        text = ", ".join(names)
        lines = _wrap(d, text, seed_font, inner - 60 - 46)
        notes = _wrap(d, s["note"], note_font, inner - 60) if "note" in s else []
        if draw:
            base = y + h + 32
            d.text((left, base), str(s["seed"]), font=_inter(30, 600), fill=t.text_2, anchor="ls")
            page.mark(names[0], left + 60, base - 11, 36)
            for i, line in enumerate(lines):
                d.text((left + 106, base + i * 44), line, font=seed_font, fill=t.text, anchor="ls")
            for i, line in enumerate(notes):
                d.text((left + 60, base + len(lines) * 44 + i * 36), line, font=note_font, fill=t.text_2, anchor="ls")
        h += 44 * len(lines) + 36 * len(notes) + 4
    if card["out"]:
        lines = _wrap(d, ", ".join(card["out"]), _inter(28, 500), inner - 84)
        if draw:
            _tracked(d, (left, y + h + 34), "OUT", _inter(22, 600), t.text_2, 2)
            for i, line in enumerate(lines):
                d.text((left + 84, y + h + 34 + i * 40), line, font=_inter(28, 500), fill=t.text_2, anchor="ls")
        h += 40 * len(lines) + 10
    common = card.get("common") or []
    if card["groups"] or common:
        h += 12
        if draw:
            d.line((left, y + h, left + inner, y + h), fill=t.rule, width=2)
            _tracked(d, (left, y + h + 40), "IF", _inter(22, 600), t.text_2, 2)
        h += 48
        if common:
            h += _conditions(page, left, y + h, inner, [common], draw)
            box_top = y + h + 6
            inner_h = _conditions(page, left + 24, box_top + 44, inner - 48, card["groups"], False)
            if draw:
                d.rounded_rectangle(
                    (left, box_top, left + inner, box_top + inner_h + 56), radius=12, outline=t.rule, width=2
                )
                _tracked(d, (left + 24, box_top + 34), "AND ONE OF", _inter(22, 600), t.text_2, 2)
                _conditions(page, left + 24, box_top + 44, inner - 48, card["groups"], True)
            h += inner_h + 70
        else:
            h += _conditions(page, left, y + h, inner, card["groups"], draw)
    if card.get("why"):
        # Without its explanation, the line over the footer says where it is (``more_line``).
        if explain:
            h += _why(page, left, y + h, inner, card["why"], draw)
    if card.get("more_ways"):
        n = card["more_ways"]
        if draw:
            d.text(
                (left, y + h + 34),
                f"OR {n} more {'way' if n == 1 else 'ways'}: at the address below",
                font=_inter(28, 600),
                fill=t.text_2,
                anchor="ls",
            )
        h += 50
    return h + CARD_PAD


def _insight_card(page: _Page, x: float, y: float, card: dict, draw: bool) -> float:
    """A "settles a spot no matter what else happens" card: the outcome and the results. Returns its height."""
    d, t = page.draw, page.t
    inner = COL_W - 2 * CARD_PAD
    left = x + CARD_PAD
    h = CARD_PAD + 8
    lines = _wrap(d, f"{card['title']} IF", _nippo(36), inner)
    if draw:
        for i, line in enumerate(lines):
            d.text((left, y + h + 34 + i * 48), line, font=_nippo(36), fill=t.text, anchor="ls")
    h += 48 * len(lines) + 20
    h += _conditions(page, left, y + h, inner, card["groups"], draw)
    if card.get("more_ways"):
        n = card["more_ways"]
        if draw:
            d.text(
                (left, y + h + 34),
                f"OR {n} more {'way' if n == 1 else 'ways'}: at the address below",
                font=_inter(28, 600),
                fill=t.text_2,
                anchor="ls",
            )
        h += 50
    return h + CARD_PAD


def _boxed(page: _Page, x: float, y: float, h: float, paint) -> None:
    """A card's box at (x, y), *h* tall, then its content (*paint*)."""
    t = page.t
    page.draw.rounded_rectangle(
        (x, y, x + COL_W, y + h), radius=20, fill=t.card, outline=t.edge, width=2 if t.edge else 0
    )
    paint()


def render_region_scenarios(
    clazz: int,
    region: int,
    season: int,
    payload: dict,
    stamp: str,
    mode: str,
    theme: str = "dark",
    teams: dict | None = None,
    show_all: int = SHOW_ALL_PAGES,
    capped: int = CAPPED_PAGES,
) -> list[Image.Image]:
    """The region's scenarios, page after page: every way the region can finish (with its chance in
    *mode*, and why tied teams are in their order when that fits), or, before there are full
    scenarios, the results that settle a spot. [] when nothing is left to decide."""
    if not payload.get("remaining_games"):
        return []
    teams = teams or {}
    name = f"{season} Region {region}-{clazz}A"
    cards, kind, subtitle, intro = _scenario_cards(payload)
    if not cards:  # nothing to show (no insight settles a spot yet): no image
        return []

    # Measuring draws nothing, so one scratch page serves every card.
    scratch = _Page.new(theme, teams)

    def measure(card: dict, explain: bool) -> float:
        """A card's height."""
        if kind == "scenarios":
            return _scenario_card(scratch, 0, 0, card, mode, explain, False)
        return _insight_card(scratch, 0, 0, card, False)

    # The first page has the standings (in one column, beside the games left) and the intro; the
    # others, the title alone, so their cards have the room.
    head = _header(scratch, name, subtitle, ["1 of 2"])
    first_top = _intro(scratch, _standings_column(scratch, head, payload, mode), intro, False) + 36
    rest_top = head + 36
    bottom = _footer(scratch, stamp) - 20 - LINK_H
    rooms = (bottom - first_top, bottom - rest_top)

    # Every card at a height that fits a page: a card taller than a page keeps its first ways and says how
    # many more there are (nothing is cut mid-way). Each with its height with and without its explanation.
    items = []
    for card in cards:
        h = measure(card, False)
        while h > rooms[0] and len(card["groups"]) > 1:  # (cut to the first page's room: it can start there)
            card = {**card, "groups": card["groups"][:-1], "more_ways": card.get("more_ways", 0) + 1}
            h = measure(card, False)
        h_why = measure(card, True) if kind == "scenarios" and card.get("why") else None
        items.append((card, h, h_why if h_why is not None and h_why <= rooms[1] else None))

    def pack(explain: list[bool]) -> list[list[list[tuple[dict, bool, float]]]]:
        """Cards in order onto pages of two columns, each into the shorter column it fits, else a new page
        (the first page's columns shorter, under the standings)."""
        pages: list[list[list[tuple[dict, bool, float]]]] = [[[], []]]
        used = [0.0, 0.0]
        for (card, h, h_why), why in zip(items, explain, strict=True):
            height = h_why if why else h
            room = rooms[0 if len(pages) == 1 else 1]
            fits = [c for c in (0, 1) if used[c] + height <= room]
            if not fits:
                pages.append([[], []])
                used = [0.0, 0.0]
                fits = [0, 1]
            col = min(fits, key=lambda c: used[c])
            pages[-1][col].append((card, why, height))
            used[col] += height + COL_GAP
        return pages

    # Explanations go in where they fit without adding a page.
    explain = [False] * len(items)
    count = len(pack(explain))
    for i, (_, _, h_why) in enumerate(items):
        if h_why is not None:
            explain[i] = True
            if len(pack(explain)) > count:
                explain[i] = False
    pages = pack(explain)

    # Up to *show_all* pages, all of them; more than that, the first *capped*, with room at the end of the
    # last for where to see the rest (never a page short of the whole list: then it's shown in full).
    limit = len(pages) if len(pages) <= show_all else capped
    shown_pages = pages[:limit]
    more = sum(len(c) for p in pages[limit:] for c in p)
    if more:
        last = shown_pages[-1]
        room = rooms[0 if len(shown_pages) == 1 else 1]
        while max(sum(h + COL_GAP for _, _, h in col) for col in last) + 90 > room:
            longer = max(last, key=lambda col: sum(h for _, _, h in col))
            longer.pop()
            more += 1
    images = []
    for n, cols in enumerate(shown_pages, start=1):
        page = _Page.new(theme, teams)
        total = len(shown_pages)
        top = _header(page, name, subtitle, [f"{n} of {total}"] if total > 1 else [])
        top = (_intro(page, _standings_column(page, top, payload, mode), intro, True) if n == 1 else top) + 36
        bottom = _footer(page, stamp)
        for c, column in enumerate(cols):
            x = PAD + c * (COL_W + COL_GAP)
            y = top
            for card, explain, h in column:
                _draw_card(page, kind, x, y, card, h, mode, explain)
                y += h + COL_GAP
        page.draw.text(
            (PAD, bottom - 10),
            more_line(clazz, region, more if n == len(shown_pages) else 0),
            font=_inter(32, 600),
            fill=page.t.text,
            anchor="ls",
        )
        images.append(page.img)
    return images


ALL_COLUMNS = 4  # the all-in-one image's columns of cards, each as wide as a page's: twice a page wide


def all_width(cards: int) -> int:
    """The all-in-one image's width for *cards* cards: ALL_COLUMNS columns, or one for each card when fewer."""
    n = max(1, min(ALL_COLUMNS, cards))
    return round(2 * PAD + n * COL_W + (n - 1) * COL_GAP)


def render_region_scenarios_all(
    clazz: int,
    region: int,
    season: int,
    payload: dict,
    stamp: str,
    mode: str,
    theme: str = "dark",
    teams: dict | None = None,
) -> list[Image.Image]:
    """The region's scenarios on one image, for opening whole rather than paging through: its standings
    (one column, beside the games left), then every card, in reading order down ALL_COLUMNS columns, as
    tall as they need (no explanations: the line over the footer says where they are). [] when nothing
    is left to decide."""
    if not payload.get("remaining_games"):
        return []
    cards, kind, subtitle, intro = _scenario_cards(payload)
    if not cards:
        return []
    teams = teams or {}
    width = all_width(len(cards))
    scratch = _Page.new(theme, teams, (width, SIZE[1]))
    heights = [
        _scenario_card(scratch, 0, 0, c, mode, False, False)
        if kind == "scenarios"
        else _insight_card(scratch, 0, 0, c, False)
        for c in cards
    ]
    columns = balanced_columns(heights, min(ALL_COLUMNS, len(cards)), COL_GAP)
    name = f"{season} Region {region}-{clazz}A"
    top = (
        _intro(scratch, _standings_column(scratch, _header(scratch, name, subtitle, []), payload, mode), intro, False)
        + 36
    )
    tallest = max((sum(heights[i] + COL_GAP for i in col) for col in columns), default=0)
    page = _Page.new(theme, teams, (width, round(top + tallest + LINK_H + 20 + (SIZE[1] - _footer(scratch, stamp)))))
    _intro(page, _standings_column(page, _header(page, name, subtitle, []), payload, mode), intro, True)
    bottom = _footer(page, stamp)
    for c, col in enumerate(columns):
        x, y = PAD + c * (COL_W + COL_GAP), top
        for i in col:
            _draw_card(page, kind, x, y, cards[i], heights[i], mode, False)
            y += heights[i] + COL_GAP
    page.draw.text((PAD, bottom - 10), more_line(clazz, region, 0), font=_inter(32, 600), fill=page.t.text, anchor="ls")
    return [page.img]


def balanced_columns(heights: list[float], n: int, gap: float) -> list[list[int]]:
    """Items (by *heights*, in order) down *n* columns, each column a run of them in order, as even in height
    as the order allows: the shortest tallest column (by its search, as the cards are few)."""
    total = sum(h + gap for h in heights)
    lo, hi = max((h + gap for h in heights), default=0), total
    best = None
    while hi - lo > 1:
        cap = (lo + hi) / 2
        cols, used = [[]], 0.0
        for i, h in enumerate(heights):
            if cols[-1] and used + h + gap > cap:
                cols.append([])
                used = 0.0
            cols[-1].append(i)
            used += h + gap
        if len(cols) <= n:
            best, hi = cols, cap
        else:
            lo = cap
    best = best or [list(range(len(heights)))]
    return best + [[] for _ in range(n - len(best))]


def more_line(clazz: int, region: int, more: int, team: str | None = None) -> str:
    """The line over a scenarios image's footer: where every scenario is, with why ("+3 more" first when
    some didn't fit)."""
    where = f"{SITE_HOST}{region_path(clazz, region)}" + (f"?team={slugify(team)}" if team else "")
    lead = f"+{more} more. " if more else ""
    return f"{lead}View every scenario along with explanations for each at {where}"


def _scenario_cards(payload: dict) -> tuple[list[dict], str, str, str]:
    """The region's cards: every way it can finish (its scenarios), or, before there are full scenarios,
    the results that settle a spot; with the image's subtitle and intro."""
    if payload.get("scenarios"):
        cards = complete_scenario_cards(payload["scenarios"])
        return (
            cards,
            "scenarios",
            f"Scenarios · {len(cards)} {'way' if len(cards) == 1 else 'ways'} the region can finish",
            "",
        )
    left = len(payload["remaining_games"])
    intro = (
        f"Full scenarios appear once five or fewer region games remain; {left} are left. "
        "Until then, these are results that settle a spot no matter what else happens."
    )
    return insight_cards(payload.get("key_insights")), "insights", "What has to happen", intro


def _draw_card(page: _Page, kind: str, x: float, y: float, card: dict, h: float, mode: str, explain: bool) -> None:
    """A card, boxed, at (*x*, *y*), *h* tall."""
    if kind == "scenarios":
        _boxed(page, x, y, h, lambda: _scenario_card(page, x, y, card, mode, explain, True))
    else:
        _boxed(page, x, y, h, lambda: _insight_card(page, x, y, card, True))


def _intro(page: _Page, top: float, intro: str, draw: bool) -> float:
    """The intro's lines under *top* (none: *top*); returns their bottom."""
    if not intro:
        return top
    for line in _wrap(page.draw, intro, _inter(32, 500), page.img.width - 2 * PAD):
        top += 44
        if draw:
            page.draw.text((PAD, top + 20), line, font=_inter(32, 500), fill=page.t.text_2, anchor="ls")
    return top + 40


def _standings_column(page: _Page, top: float, payload: dict, mode: str, team: str | None = None) -> float:
    """The standings in one column (place, helmet, team, region record, chance of 1st and of the playoffs;
    *team*'s row marked), the games left beside them; returns the lower one's bottom."""
    d, t = page.draw, page.t
    ordered = display_order(payload["teams"])
    positions = position_labels(standing_positions(ordered))
    width = STANDINGS_W
    right = PAD + width
    page.label(PAD, top + 30, "Standings", 26)
    page.label(right - 150, top + 30, "1st", 22, anchor="rs")
    page.label(right, top + 30, "Playoffs", 22, anchor="rs")
    y = top + 50
    row_h = 74
    for pos, row in zip(positions, ordered, strict=True):
        if row["school"] == team:
            fill = t.card if t.edge is None else t.odds[1]  # the light theme's card is the page's own white
            d.rounded_rectangle((PAD - 12, y + 3, right + 12, y + row_h - 3), radius=10, fill=fill)
        else:
            _rule(page, y, PAD, right)
        mid = y + row_h / 2
        out = row.get("eliminated")
        d.text((PAD, mid), pos, font=_inter(30, 600), fill=t.text_2, anchor="lm")
        page.mark(row["school"], PAD + 62, mid, 46)
        name_font = _inter(36, 600)
        d.text(
            (PAD + 124, mid),
            fit(d, row["school"], name_font, width - 124 - 400),
            font=name_font,
            fill=t.text_2 if out else t.text,
            anchor="lm",
        )
        d.text(
            (right - 310, mid), _records(row)[0], font=_inter(34, 600), fill=t.text_2 if out else t.text, anchor="rm"
        )
        page.pill(right - 160, mid, mode_odds(row, "p1", mode), 120, 50, 28)
        page.pill(right, mid, mode_odds(row, "p_playoffs", mode), 130, 50, 28)
        y += row_h
    _rule(page, y, PAD, right)
    return max(y, _games_column(page, top, PAD + width + 90, payload.get("remaining_games") or []))


def _games_column(page: _Page, top: float, x0: float, games: list[dict]) -> float:
    """The region games left, one a row ("Byhalia vs Clarksdale"), from *x0* to the page's edge; returns
    the bottom. More than fit beside the standings: "+N more"."""
    d, t = page.draw, page.t
    right = page.img.width - PAD
    page.label(x0, top + 30, "Remaining games", 26)
    y = top + 50
    font = _inter(32, 600)
    shown = games if len(games) <= MAX_GAMES_SHOWN else games[: MAX_GAMES_SHOWN - 1]
    for g in shown:
        mid = y + 37
        _rule(page, y, x0, right)
        names = (g["team_a"], g["team_b"])
        room = (right - x0 - 2 * 50 - 46 - 20) / 2
        x = x0
        for j, school in enumerate(names):
            if j:
                d.text((x, mid), "vs", font=_inter(28, 500), fill=t.text_2, anchor="lm")
                x += 46
            page.mark(school, x, mid, 40)
            label = fit(d, school, font, room)
            d.text((x + 50, mid), label, font=font, fill=t.text, anchor="lm")
            x += 50 + d.textlength(label, font=font) + 20
        y += 74
    if len(shown) < len(games):
        _rule(page, y, x0, right)
        d.text((x0, y + 46), f"+{len(games) - len(shown)} more", font=_inter(30, 500), fill=t.text_2, anchor="ls")
        y += 74
    _rule(page, y, x0, right)
    return y
