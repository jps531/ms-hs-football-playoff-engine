"""What the browser checks (test_pages.py) visit, and the recorded API they get.

The checks serve nginx/html through the real nginx.conf, with this module's stand-in for the API
behind it, answering from recorded responses (fixtures/api.json). scripts/record_site_fixtures.py
records them from the live site; record again when the API's responses change shape, or when a page
here starts asking for something not recorded (the stand-in answers that with a 404 and the checks
fail, naming it).

Standard library only, apart from Playwright, which is in pyproject.toml.
"""

from __future__ import annotations

import gzip
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures" / "api.json.gz"

# The addresses checked: one of each kind of page, and a region and its bracket mid-season (week 9),
# when the odds and scenarios are still open.
PAGES = [
    "/",
    "/standings/3a",
    "/standings/3a/4",
    "/standings/3a/4?team=winona",
    "/standings/3a/4?week=9",
    "/brackets/3a",
    "/brackets/3a?week=9",
    "/maps/regions/3a",
    "/maps/regions/3a/compare",
    "/maps/regions/3a/timeline",
    "/maps/counties",
    "/maps/counties/hinds",
    "/feedback",
    "/about",
    "/no-such-page",
]

# What's recorded: the API's responses, and what the server writes rather than the repository holds
# (nginx.conf's /static/regions/ and /share/front.html), apart from images.
RECORDED = ("/api/v1/", "/static/regions/", "/share/front.html")

# Sizes: a phone (the narrowest the site supports, and a common one) and a computer.
VIEWPORTS = {"phone-320": (320, 640), "phone": (390, 844), "desktop": (1280, 900)}


# The time the fixtures were recorded (fixtures/api.json.gz says it too): the pages' clock is set to it,
# so "today" is the day they were recorded on, whatever day the checks run.
def recorded_at() -> str:
    return load()["recorded_at"]


def chromium_path() -> str | None:
    """A Chromium to use instead of Playwright's own download (set PLAYWRIGHT_CHROMIUM), or None."""
    return os.environ.get("PLAYWRIGHT_CHROMIUM") or None


_cache: dict | None = None


def load() -> dict:
    """The recording: {"recorded_at", "responses": {"/api/v1/...?...": {"status", "type", "body"}}}."""
    global _cache
    if _cache is None:
        _cache = json.loads(gzip.decompress(FIXTURES.read_bytes()))
    return _cache


def save(recording: dict) -> None:
    """Write *recording* sorted, so a re-recording's diff shows only what changed."""
    FIXTURES.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(recording, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    FIXTURES.write_bytes(gzip.compress(text.encode(), mtime=0))


# What the stand-in answers at LOCAL_CHECK, for the checks to confirm the browser reached this
# machine's nginx and not the live site (a proxy in the environment would take it there).
LOCAL_CHECK = "/api/v1/__browser-checks__"
LOCAL_MARK = "stand-in API"


class _Handler(BaseHTTPRequestHandler):
    misses: list[str]  # set on the class by serve_api

    def do_GET(self) -> None:  # noqa: N802 (http.server's name)
        if self.path == LOCAL_CHECK:
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(LOCAL_MARK.encode())
            return
        hit = load()["responses"].get(self.path)
        if hit is None:
            self.misses.append(self.path)
            self.send_response(404)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"detail":"not recorded"}')
            return
        body = hit["body"].encode()
        self.send_response(hit["status"])
        self.send_header("Content-Type", hit["type"])
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802
        self.misses.append(f"POST {self.path}")
        self.send_response(405)
        self.end_headers()

    def log_message(self, *args) -> None:  # quiet
        pass


def write_share(directory: Path) -> int:
    """Write the recorded server-made files where nginx.conf looks for them (/usr/share/nginx/share):
    /static/regions/X as regions/X, /share/front.html as body/site.html. Returns how many."""
    written = 0
    for key, hit in load()["responses"].items():
        path = key.split("?")[0]
        if path.startswith("/static/regions/"):
            target = directory / "regions" / path.removeprefix("/static/regions/")
        elif path == "/share/front.html":
            target = directory / "body" / "site.html"
        else:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(hit["body"])
        written += 1
    return written


def serve_api(port: int = 8000) -> tuple[ThreadingHTTPServer, list[str]]:
    """Start the stand-in API on 127.0.0.1:*port* (nginx.conf's `api:8000`); returns it and its misses."""
    misses: list[str] = []
    handler = type("Handler", (_Handler,), {"misses": misses})
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, misses


if __name__ == "__main__":
    # python site_fixtures.py share DIR: write the server-made files for nginx to serve from DIR.
    import sys

    if sys.argv[1:2] == ["share"] and len(sys.argv) == 3:
        print(f"{write_share(Path(sys.argv[2]))} files written to {sys.argv[2]}")
    else:
        sys.exit("usage: python site_fixtures.py share DIR")
