"""Check that image storage works end to end: write a test image to R2, read it back from IMAGE_BASE_URL,
then delete it. Run it on the server after the R2 settings are in place, from the repository's root:

    docker compose --env-file .env.local exec -T api python -m backend.tools.check_r2

It writes only under ``engine/check/`` and deletes what it wrote. Exit status 0 when every step worked.
"""

import io
import os
import sys
import tempfile
import urllib.request

from PIL import Image

from backend.helpers.image_helpers import ENGINE_USER_AGENT, IMAGE_SIZES, _r2, delete_r2, logo_url, store_image


def _fetch(url: str) -> tuple[int, str]:
    """GET *url*, as the engine (ENGINE_USER_AGENT: Cloudflare refuses Python's default name): its HTTP status
    and content type."""
    request = urllib.request.Request(url, headers={"User-Agent": ENGINE_USER_AGENT})
    with urllib.request.urlopen(request, timeout=20) as res:  # noqa: S310 - our own image host
        return res.status, res.headers.get("Content-Type", "")


def main() -> int:
    """Run the check, printing each step; 0 when every step worked."""
    buf = io.BytesIO()
    Image.new("RGBA", (64, 80), (20, 90, 60, 255)).save(buf, format="PNG")
    fd, path = tempfile.mkstemp(suffix=".png")
    with os.fdopen(fd, "wb") as f:
        f.write(buf.getvalue())
    ok = True
    try:
        prefix = store_image(path, "engine/check")
        print(f"wrote {prefix} (original.png and {', '.join(f'{n}.webp' for n in IMAGE_SIZES)})")
        for url in (logo_url(prefix), logo_url(prefix).replace("original.png", "96.webp")):
            try:
                status, content_type = _fetch(url)
                print(f"read {url}: {status} {content_type}")
                ok = ok and status == 200
            except OSError as exc:
                print(f"couldn't read {url}: {exc}")
                ok = False
        delete_r2(prefix)
        client, bucket = _r2()
        left = client.list_objects_v2(Bucket=bucket, Prefix=prefix).get("Contents", [])
        print("deleted it" if not left else f"{len(left)} files left under {prefix}")
        ok = ok and not left
    except Exception as exc:  # noqa: BLE001 - report any failure, whatever it is
        print(f"failed: {exc}")
        ok = False
    finally:
        os.unlink(path)
    print("image storage works" if ok else "image storage isn't working")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
