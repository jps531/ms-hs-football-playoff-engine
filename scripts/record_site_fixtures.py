"""Record the API responses the browser checks need, from the live site.

    uv run python scripts/record_site_fixtures.py

Visits each page in nginx/tests/browser/site_fixtures.py (GET only, at each size the checks use, with
analytics blocked so the visits aren't counted) and saves every response the pages ask for that the server makes rather than the repository
(the API's, the Maps' data, the front page's content; not images) in
nginx/tests/browser/fixtures/api.json.gz. Set PLAYWRIGHT_CHROMIUM to use a Chromium other than
Playwright's own.
"""

from __future__ import annotations

import re
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "nginx" / "tests" / "browser"))

import site_fixtures as browser_site  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

LIVE = "https://mshsfootball.com"
BLOCKED = re.compile(r"posthog|/relay/")


def main() -> None:
    responses: dict[str, dict] = {}

    def keep(response) -> None:
        url = response.url
        if not url.startswith(LIVE) or response.request.method != "GET":
            return
        key = url[len(LIVE) :]
        if not key.startswith(browser_site.RECORDED) or key.split("?")[0].endswith((".png", ".webp", ".jpg")):
            return
        try:
            body = response.text()
        except Exception:  # a response with no body (a redirect)
            return
        responses[key] = {"status": response.status, "type": response.headers.get("content-type", ""), "body": body}

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=browser_site.chromium_path())
        for width, height in browser_site.VIEWPORTS.values():
            page = browser.new_page(viewport={"width": width, "height": height})
            # Nothing but GETs, and nothing to analytics.
            page.route(
                re.compile(r".*"),
                lambda route: (
                    route.abort()
                    if route.request.method != "GET" or BLOCKED.search(route.request.url)
                    else route.continue_()
                ),
            )
            page.on("response", keep)
            for path in browser_site.PAGES:
                page.goto(LIVE + path, wait_until="networkidle")
                page.wait_for_timeout(500)
            page.close()
        # The front page's content, which nginx includes in "/" rather than the page asking for it.
        page = browser.new_page()
        page.route(
            re.compile(r".*"),
            lambda route: (
                route.abort()
                if route.request.method != "GET" or BLOCKED.search(route.request.url)
                else route.continue_()
            ),
        )
        page.on("response", keep)
        page.goto(LIVE + "/share/front.html")
        page.close()
        browser.close()
    recorded = datetime.now(UTC).replace(microsecond=0).isoformat()
    browser_site.save({"recorded_at": recorded, "responses": responses})
    print(f"{len(responses)} responses, recorded {recorded}")


if __name__ == "__main__":
    main()
