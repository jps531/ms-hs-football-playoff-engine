"""Browser checks: each page in site_fixtures.PAGES, through the real nginx.conf, with the recorded API.

Every page, at each size and in light and dark, fails on:
- an uncaught error in the page;
- a request for something not recorded (record again: scripts/record_site_fixtures.py);
- a serious or critical accessibility problem axe-core finds;
- a page wider than the screen (sideways scrolling), at every size;
- no team search in the header;
- a header that starts somewhere else than on the other pages, at the same size;
- a title another page has (or none).

Needs nginx serving nginx/html with nginx.conf on 127.0.0.1:443 (the CI job "browser" runs the
site's nginx image), the server-made files (`python site_fixtures.py share DIR`) where it serves
/usr/share/nginx/share from, and axe-core (`npm ci` here). The API stand-in is started here, on
127.0.0.1:8000, which nginx reaches as `api:8000`.

    uv run pytest nginx/tests/browser -p no:cacheprovider -o addopts=""
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import site_fixtures
from playwright.sync_api import sync_playwright

HOST = "https://mshsfootball.com"  # nginx.conf's server; the browser's DNS points it at 127.0.0.1
AXE = Path(__file__).resolve().parent / "node_modules" / "axe-core" / "axe.min.js"
# Analytics and anything off the site: not loaded (the header's helmets are images, which don't
# change what's checked here).
OFFSITE = re.compile(r"^(?!https://mshsfootball\.com/)|/relay/|posthog")

CASES = [
    (path, size, scheme)
    for path in site_fixtures.PAGES
    for size in site_fixtures.VIEWPORTS
    for scheme in ("light", "dark")
]


@pytest.fixture(scope="session")
def api():
    server, misses = site_fixtures.serve_api()
    yield misses
    server.shutdown()


@pytest.fixture(scope="session")
def browser(api):
    with sync_playwright() as p:
        b = p.chromium.launch(
            executable_path=site_fixtures.chromium_path(),
            # No proxy: one set in the environment would take the browser to the live site.
            args=["--host-resolver-rules=MAP mshsfootball.com 127.0.0.1", "--no-proxy-server"],
        )
        page = b.new_page(ignore_https_errors=True)
        try:
            page.goto(HOST + site_fixtures.LOCAL_CHECK)
            reached = page.text_content("body")
        except Exception as e:  # nothing listening on 443
            reached = str(e)
        page.close()
        if reached != site_fixtures.LOCAL_MARK:
            b.close()
            pytest.exit(
                f"Not this machine's nginx and stand-in API at {HOST} ({reached[:200]!r}); see the docstring.",
                returncode=1,
            )
        yield b
        b.close()


# Each page's title, for the check that pages don't share one.
_titles: dict[str, str] = {}
# The header's left edge on each page, per size and scheme, for the check that they all match.
_header_left: dict[tuple[str, str], dict[str, float]] = {}


def _visit(browser, api, path: str, size: str, scheme: str):
    width, height = site_fixtures.VIEWPORTS[size]
    context = browser.new_context(
        viewport={"width": width, "height": height}, color_scheme=scheme, ignore_https_errors=True
    )
    page = context.new_page()
    page.clock.set_fixed_time(site_fixtures.recorded_at())
    page.route(OFFSITE, lambda route: route.abort())
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    before = len(api)
    page.goto(HOST + path, wait_until="networkidle")
    page.wait_for_timeout(300)
    return context, page, errors, api[before:]


@pytest.mark.parametrize(("path", "size", "scheme"), CASES, ids=[f"{p} {s} {c}" for p, s, c in CASES])
def test_page(browser, api, path, size, scheme):
    context, page, errors, misses = _visit(browser, api, path, size, scheme)
    try:
        problems: list[str] = []
        problems += [f"page error: {e}" for e in errors]
        problems += [f"not recorded: {m}" for m in misses]

        # Evaluated, not added as a <script>: the site's CSP (rightly) refuses inline scripts.
        page.evaluate(AXE.read_text())
        found = page.evaluate("async () => (await axe.run(document, { resultTypes: ['violations'] })).violations")
        for v in found:
            if v["impact"] in ("serious", "critical"):
                where = "; ".join(
                    n["target"][0] if isinstance(n["target"][0], str) else str(n["target"][0]) for n in v["nodes"][:3]
                )
                problems.append(f"axe {v['impact']} {v['id']}: {v['help']} ({len(v['nodes'])}: {where})")

        wide = page.evaluate("() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]")
        if wide[0] > wide[1]:
            problems.append(f"sideways scroll: the page is {wide[0]}px wide on a {wide[1]}px screen")

        if not page.query_selector(".site-header form[role=search]"):
            problems.append("no team search in the header")
        _titles[path] = page.title()

        left = page.evaluate(
            "() => { const h = document.querySelector('.site-header'); return h ? h.firstElementChild.getBoundingClientRect().left : null; }"
        )
        if left is None:
            problems.append("no .site-header")
        else:
            _header_left.setdefault((size, scheme), {})[path] = left

        assert not problems, "\n".join(problems)
    finally:
        context.close()


def test_header_starts_in_the_same_place_on_every_page():
    """Runs after test_page (pytest keeps file order): every page's header starts at the same x."""
    assert _header_left, "no pages were checked"
    problems = []
    for (size, scheme), lefts in _header_left.items():
        if len(set(round(x) for x in lefts.values())) > 1:
            problems.append(
                f"{size} {scheme}: "
                + ", ".join(f"{p} {x:.0f}px" for p, x in sorted(lefts.items(), key=lambda kv: kv[1]))
            )
    assert not problems, "\n".join(problems)


def test_pages_have_their_own_title():
    """Runs after test_page: pages with different paths (not just a different ?team= or ?week=) don't
    share a title, for the tab, a bookmark and the browser's history. (Descriptions are in the
    server-made <head> tags nginx includes, which the site never serves on their own, so they
    can't be recorded here.)"""
    assert _titles, "no pages were checked"
    problems, seen = [], {}
    for path, title in sorted(_titles.items()):
        bare = path.split("?")[0]
        if not title:
            problems.append(f"{path}: no title")
        elif seen.setdefault(title, bare) != bare:
            problems.append(f"{path} and {seen[title]} share a title: {title!r}")
    assert not problems, "\n".join(problems)
