"""Move the images still stored on Cloudinary to R2, and point their rows at the new paths.

Run it on the server, from the repository's root, first as a dry run (it lists what it would move, by
table, and changes nothing), then for real:

    docker compose --env-file .env.local exec -T api python -m backend.tools.move_images_to_r2 --dry-run
    docker compose --env-file .env.local exec -T api python -m backend.tools.move_images_to_r2

Every stored image path that isn't already on R2 (``engine/`` or ``archive/``) or a full URL is moved:
helmet drawings (helmet_design_shells) and photos (helmet_designs.photo), logos (team_logos.image_url),
the schools' cached and overridden logos (schools.logo_*, overrides' logo_*), and submissions' images
(their payload). Each is downloaded from Cloudinary (CLOUDINARY_BASE_URL) and stored the way a new upload
is (image_helpers): a drawing, photo or logo as original.png and its sizes under ``engine/…/{hash}/``, a
submission's image as it is. A path used in more than one place is moved once and the same new path used
everywhere, so the schools' cached logos match their team_logos rows. Each row is updated in its own
transaction, so a run that stops leaves every row either moved or as it was; running again moves only
what's left. Nothing is deleted from Cloudinary.
"""

import argparse
import json
import os
import re
import sys
import tempfile
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

import requests

from backend.helpers.database_helpers import get_database_connection
from backend.helpers.image_helpers import (
    ENGINE_USER_AGENT,
    is_r2_path,
    logo_url,
    sniff_image,
    store_image,
    store_original,
)

_LOGO_KINDS = ("primary", "secondary", "tertiary")


def needs_moving(path: object) -> bool:
    """Whether a stored image value is an older Cloudinary path (not empty, not on R2, not a full URL)."""
    return isinstance(path, str) and bool(path) and not is_r2_path(path) and not path.startswith("http")


def slug(name: str) -> str:
    """A school's name as a key segment: lowercase, apostrophes and periods dropped, spaces to underscores,
    anything else outside a-z0-9_ dropped (the uniform archive's rule)."""
    s = re.sub(r"['.’]", "", name.lower()).replace(" ", "_")
    return re.sub(r"[^a-z0-9_]", "", s)


@dataclass
class Image:
    """One stored image to move: where it is in its row (*where*, for the report), its Cloudinary path,
    the key base it goes under, and whether it's kept as uploaded (a submission's) or made into sizes."""

    where: str
    old: str
    key_base: str
    as_uploaded: bool = False


@dataclass
class Row:
    """A row with images to move: its table, how to name it, its images, and *write*, which stores the new
    paths (``{old path: new path}``) in it."""

    table: str
    label: str
    images: list[Image]
    write: Callable = field(repr=False)


def _shell_rows(cur) -> list[Row]:
    """helmet_design_shells: each shell's two drawings."""
    cur.execute("SELECT design_id, shell, image_left, image_right FROM helmet_design_shells ORDER BY design_id, shell")
    rows = []
    for design_id, shell, left, right in cur.fetchall():
        images = [
            Image(f"{view} drawing", old, f"engine/helmets/{design_id}/{shell}/{view}")
            for view, old in (("left", left), ("right", right))
            if needs_moving(old)
        ]
        if images:

            def write(cur, new, design_id=design_id, shell=shell, left=left, right=right):
                """Store the shell's new drawing paths."""
                cur.execute(
                    "UPDATE helmet_design_shells SET image_left = %s, image_right = %s WHERE design_id = %s AND shell = %s",
                    (new.get(left, left), new.get(right, right), design_id, shell),
                )

            rows.append(Row("helmet_design_shells", f"design {design_id} {shell}", images, write))
    return rows


def _photo_rows(cur) -> list[Row]:
    """helmet_designs.photo."""
    cur.execute("SELECT id, photo FROM helmet_designs WHERE photo IS NOT NULL ORDER BY id")
    rows = []
    for design_id, photo in cur.fetchall():
        if needs_moving(photo):

            def write(cur, new, design_id=design_id, photo=photo):
                """Store the design's new photo path."""
                cur.execute("UPDATE helmet_designs SET photo = %s WHERE id = %s", (new[photo], design_id))

            rows.append(
                Row(
                    "helmet_designs",
                    f"design {design_id}",
                    [Image("photo", photo, f"engine/helmets/{design_id}/photo")],
                    write,
                )
            )
    return rows


def _logo_rows(cur) -> list[Row]:
    """team_logos.image_url."""
    cur.execute("SELECT id, image_url FROM team_logos WHERE image_url IS NOT NULL ORDER BY id")
    rows = []
    for logo_id, path in cur.fetchall():
        if needs_moving(path):

            def write(cur, new, logo_id=logo_id, path=path):
                """Store the logo's new path."""
                cur.execute(
                    "UPDATE team_logos SET image_url = %s, updated_at = NOW() WHERE id = %s", (new[path], logo_id)
                )

            rows.append(Row("team_logos", f"logo {logo_id}", [Image("image", path, f"engine/logos/{logo_id}")], write))
    return rows


def _school_rows(cur) -> list[Row]:
    """schools.logo_* (the cache, normally team_logos' paths, so moved once with them) and overrides' logo_*."""
    cur.execute("SELECT school, logo_primary, logo_secondary, logo_tertiary, overrides FROM schools ORDER BY school")
    rows = []
    for school, primary, secondary, tertiary, overrides in cur.fetchall():
        overrides = overrides or {}
        stored = dict(zip(_LOGO_KINDS, (primary, secondary, tertiary), strict=True))
        images = [
            Image(f"logo_{kind}", old, f"engine/schools/{slug(school)}/logo_{kind}")
            for kind, old in stored.items()
            if needs_moving(old)
        ] + [
            Image(
                f"override logo_{kind}",
                overrides[f"logo_{kind}"],
                f"engine/schools/{slug(school)}/override_logo_{kind}",
            )
            for kind in _LOGO_KINDS
            if needs_moving(overrides.get(f"logo_{kind}"))
        ]
        if images:

            def write(cur, new, school=school, stored=stored, overrides=overrides):
                """Store the school's new logo paths, in its columns and its overrides."""
                cols = {kind: new.get(old, old) for kind, old in stored.items()}
                over = {**overrides}
                for kind in _LOGO_KINDS:
                    if f"logo_{kind}" in over:
                        over[f"logo_{kind}"] = new.get(over[f"logo_{kind}"], over[f"logo_{kind}"])
                cur.execute(
                    "UPDATE schools SET logo_primary = %s, logo_secondary = %s, logo_tertiary = %s, overrides = %s::jsonb"
                    " WHERE school = %s",
                    (cols["primary"], cols["secondary"], cols["tertiary"], json.dumps(over), school),
                )

            rows.append(Row("schools", school, images, write))
    return rows


def _submission_rows(cur) -> list[Row]:
    """submissions.payload: a logo submission's ``cloudinary_path``, a helmet submission's ``image_paths`` and
    ``logo_image_path``, each kept as uploaded at ``engine/submissions/{id}/{n}/``."""
    cur.execute("SELECT id, type::text, payload FROM submissions WHERE type IN ('logo', 'helmet') ORDER BY id")
    rows = []
    for sub_id, stype, payload in cur.fetchall():
        payload = payload or {}
        base = f"engine/submissions/{sub_id}"
        images: list[Image] = []
        if stype == "logo" and needs_moving(payload.get("cloudinary_path")):
            images.append(Image("cloudinary_path", payload["cloudinary_path"], f"{base}/0", as_uploaded=True))
        if stype == "helmet":
            paths = list(payload.get("image_paths") or [])
            images += [
                Image(f"image_paths[{i}]", p, f"{base}/{i}", as_uploaded=True)
                for i, p in enumerate(paths)
                if needs_moving(p)
            ]
            if needs_moving(payload.get("logo_image_path")):
                images.append(
                    Image("logo_image_path", payload["logo_image_path"], f"{base}/{len(paths)}", as_uploaded=True)
                )
        if images:

            def write(cur, new, sub_id=sub_id, payload=payload):
                """Store the submission's new image paths in its payload."""
                out = {**payload}
                for key in ("cloudinary_path", "logo_image_path"):
                    if key in out:
                        out[key] = new.get(out[key], out[key])
                if "image_paths" in out:
                    out["image_paths"] = [new.get(p, p) for p in out["image_paths"] or []]
                cur.execute("UPDATE submissions SET payload = %s::jsonb WHERE id = %s", (json.dumps(out), sub_id))

            rows.append(Row("submissions", f"submission {sub_id}", images, write))
    return rows


def plan(cur) -> list[Row]:
    """Every row with an image to move. team_logos come before schools, so a school's cached logo, the same
    path as its team_logos row's, gets that row's new path rather than a second copy."""
    return _shell_rows(cur) + _photo_rows(cur) + _logo_rows(cur) + _school_rows(cur) + _submission_rows(cur)


def download(path: str) -> bytes:
    """A stored Cloudinary path's original, as the engine names itself."""
    res = requests.get(logo_url(path), timeout=60, headers={"User-Agent": ENGINE_USER_AGENT})
    res.raise_for_status()
    return res.content


def store(image: Image, contents: bytes) -> str:
    """Store *contents* where *image* goes and return the new path: sizes under a hashed prefix, or the
    file as uploaded (a submission's). HTTP 422 from sniff_image when it isn't an image."""
    _, ext = sniff_image(contents)
    fd, tmp = tempfile.mkstemp(suffix=ext)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(contents)
        return store_original(tmp, image.key_base) if image.as_uploaded else store_image(tmp, image.key_base)
    finally:
        os.unlink(tmp)


def run(conn, dry_run: bool, fetch: Callable[[str], bytes] = download, put: Callable = store, out=print) -> int:
    """Move every image *plan* finds, one row per transaction; with *dry_run*, list them and change nothing.
    Returns how many rows couldn't be moved."""
    with conn.cursor() as cur:
        rows = plan(cur)
    conn.rollback()
    images = [i for r in rows for i in r.images]
    by_table = Counter(r.table for r in rows for _ in r.images)
    out(f"{len(images)} images to move ({len({i.old for i in images})} different), in {len(rows)} rows:")
    for table, count in by_table.items():
        out(f"  {table}: {count}")
    if dry_run:
        for row in rows:
            for image in row.images:
                out(f"  {row.table} {row.label} {image.where}: {image.old} -> {image.key_base}/…")
        out("Dry run: nothing changed.")
        return 0
    moved: dict[str, str] = {}
    failed = 0
    for row in rows:
        try:
            new = {}
            for image in row.images:
                if image.old not in moved:
                    moved[image.old] = put(image, fetch(image.old))
                new[image.old] = moved[image.old]
            with conn.cursor() as cur:
                row.write(cur, new)
            conn.commit()
            out(f"moved {row.table} {row.label}: " + ", ".join(f"{i.where} -> {new[i.old]}" for i in row.images))
        except Exception as exc:  # noqa: BLE001 - report the row and carry on with the rest
            conn.rollback()
            failed += 1
            out(f"couldn't move {row.table} {row.label}: {exc}")
    out(
        f"Done: {len(rows) - failed} rows moved, {failed} couldn't be."
        + (" Run again to retry them." if failed else "")
    )
    return failed


def main(argv: list[str] | None = None) -> int:
    """Parse the arguments and run; exit status 0 when every row was moved (or it was a dry run)."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="list what would move; change nothing")
    args = parser.parse_args(argv)
    conn = get_database_connection()
    try:
        return 1 if run(conn, args.dry_run) else 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
