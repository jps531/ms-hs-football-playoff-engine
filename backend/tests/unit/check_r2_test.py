"""Unit tests for backend.tools.check_r2: write, read back and delete a test image."""

from backend.helpers import image_helpers
from backend.tests.unit.image_helpers_test import FakeS3
from backend.tools import check_r2


def _setup(monkeypatch, fetch_status: int = 200, fail_fetch: bool = False) -> FakeS3:
    """Point R2 at a FakeS3 and the reads at a stub; return the fake."""
    fake = FakeS3()
    monkeypatch.setattr(image_helpers, "_r2", lambda: (fake, "bucket"))
    monkeypatch.setattr(check_r2, "_r2", lambda: (fake, "bucket"))
    monkeypatch.setenv("IMAGE_BASE_URL", "https://images.unisdatabase.com")
    fetched: list[str] = []

    def fetch(url: str) -> tuple[int, str]:
        """Record the URL; answer with *fetch_status*, or fail."""
        fetched.append(url)
        if fail_fetch:
            raise OSError("no route")
        return fetch_status, "image/png"

    monkeypatch.setattr(check_r2, "_fetch", fetch)
    fake.fetched = fetched  # type: ignore[attr-defined]
    return fake


def test_a_working_store_passes_and_leaves_nothing(monkeypatch, capsys):
    """Every step works: exit 0, the original and the 96px copy were read, nothing is left."""
    fake = _setup(monkeypatch)
    assert check_r2.main() == 0
    assert fake.objects == {}
    assert [u.rsplit("/", 1)[1] for u in fake.fetched] == ["original.png", "96.webp"]
    assert all(u.startswith("https://images.unisdatabase.com/engine/check/") for u in fake.fetched)
    assert "image storage works" in capsys.readouterr().out


def test_an_unreadable_image_fails(monkeypatch, capsys):
    """When the public address doesn't serve the image, the check fails, and still deletes what it wrote."""
    fake = _setup(monkeypatch, fail_fetch=True)
    assert check_r2.main() == 1
    assert fake.objects == {}
    assert "isn't working" in capsys.readouterr().out


def test_missing_settings_fail(monkeypatch, capsys):
    """Without the R2 settings, the check says so and fails."""
    for name in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET"):
        monkeypatch.delenv(name, raising=False)
    assert check_r2.main() == 1
    assert "Image storage isn't set up" in capsys.readouterr().out


def test_the_read_names_the_engine(monkeypatch):
    """_fetch sends the engine's own User-Agent: Cloudflare refuses urllib's default."""
    seen = {}

    class _Res:
        """A 200 image response, usable as a context manager."""

        status = 200
        headers = {"Content-Type": "image/webp"}

        def __enter__(self):
            """Enter."""
            return self

        def __exit__(self, *exc):
            """Exit."""
            return False

    def urlopen(request, timeout):
        """Record the request's User-Agent."""
        seen["ua"] = request.get_header("User-agent")
        return _Res()

    monkeypatch.setattr(check_r2.urllib.request, "urlopen", urlopen)
    assert check_r2._fetch("https://images.unisdatabase.com/x/96.webp") == (200, "image/webp")
    assert seen["ua"] == "mshsfootball-engine (+https://mshsfootball.com)"
