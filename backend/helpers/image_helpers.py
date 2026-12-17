"""Image upload helpers: images stored on Cloudflare R2.

Uploads go to the R2 bucket shared with the uniform archive (jps531/uniform-database), under ``engine/``;
the archive writes ``archive/``, and the engine never writes or deletes there. A stored image is a key
prefix ending in ``/`` (a moderator's drawing, photo or logo: ``original.png`` and smaller WebP copies under
it) or a full key (a submission's reference image, kept as uploaded).
"""

import asyncio
import hashlib
import io
import logging
import os
import tempfile
from collections.abc import Callable
from functools import lru_cache
from typing import Literal

import boto3
from fastapi import HTTPException, UploadFile, status
from PIL import Image, ImageOps, UnidentifiedImageError

_log = logging.getLogger(__name__)

LogoType = Literal["primary", "secondary", "tertiary"]
# Whose mark a logo is (the school-wide one, or one program's) and which version: the programs and treatments
# the uniform archive (jps531/uniform-database) files logos under, as lowercase codes (team_logos' CHECKs).
LogoProgram = Literal[
    "athletics", "football", "baseball", "softball", "mens_basketball", "womens_basketball", "soccer", "volleyball"
]
LogoTreatment = Literal["standard", "inverse"]
# The logos the site shows (and the schools.logo_* cache holds): the school-wide mark, for light backgrounds.
SITE_LOGO_PROGRAM: LogoProgram = "athletics"
SITE_LOGO_TREATMENT: LogoTreatment = "standard"
HelmetImageType = Literal["photo"]
# Helmet shells (models), oldest first: the uniform archive's (jps531/uniform-database) keys, as in
# the helmet_shells table. A design's drawings are per shell, facing left and right.
HelmetShell = Literal["leather", "plastic", "double_bar", "classic", "speed", "speedflex"]
HelmetView = Literal["left", "right"]

ALLOWED_UPLOAD_MIME_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
MAX_UPLOAD_FILE_BYTES = 10 * 1024 * 1024  # 10 MB
# What a file really is (read from its bytes, not the type the client declared) and its extension.
_SNIFFED_TYPES = {
    "JPEG": ("image/jpeg", ".jpg"),
    "PNG": ("image/png", ".png"),
    "WEBP": ("image/webp", ".webp"),
    "GIF": ("image/gif", ".gif"),
}
MAX_UPLOAD_PIXELS = 40_000_000  # far past any photo; refuses decompression bombs


def validate_upload(content_type: str | None, size: int) -> None:
    """Raise HTTP 422 if *content_type*/*size* describe a disallowed image upload."""
    if size > MAX_UPLOAD_FILE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"File exceeds maximum allowed size of {MAX_UPLOAD_FILE_BYTES // 1024 // 1024} MB",
        )
    if content_type not in ALLOWED_UPLOAD_MIME_TYPES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unsupported file type '{content_type}'. Allowed: {sorted(ALLOWED_UPLOAD_MIME_TYPES)}",
        )


def sniff_image(contents: bytes) -> tuple[str, str]:
    """Return ``(mime_type, extension)`` for what *contents* actually is; HTTP 422 unless it's an allowed image.

    The client's declared content type is only a claim: this opens the bytes, so a script or an
    HTML page renamed ``.png`` is refused, as is an image too large in pixels to be a real photo.
    """
    try:
        with Image.open(io.BytesIO(contents)) as img:
            fmt = img.format
            width, height = img.size
            img.verify()
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        fmt = None
        width = height = 0
    if fmt not in _SNIFFED_TYPES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"The file isn't a supported image. Allowed: {sorted(ALLOWED_UPLOAD_MIME_TYPES)}",
        )
    if width * height > MAX_UPLOAD_PIXELS:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Image dimensions are too large")
    return _SNIFFED_TYPES[fmt]


def save_temp(filename: str | None, contents: bytes, suffix: str | None = None) -> str:
    """Write upload contents to a named temp file (mode 0600) and return its path.

    *suffix* defaults to *filename*'s extension (or ``.png``).
    """
    suffix = suffix or os.path.splitext(filename or "")[1] or ".png"
    tmp = tempfile.NamedTemporaryFile(mode="wb", delete=False, suffix=suffix)
    tmp.write(contents)
    tmp.close()
    return tmp.name


async def check_upload(file: UploadFile) -> None:
    """Refuse *file* (HTTP 422) unless it's an allowed image within the size limits, by what its bytes
    are (:func:`sniff_image`); leave it ready to be read again.

    Call it before storing anything about a submission, so a refused file doesn't leave a submission
    with no image behind it. :func:`save_and_upload` checks again as it uploads.
    """
    contents = await file.read()
    validate_upload(file.content_type, len(contents))
    sniff_image(contents)
    await file.seek(0)


async def save_and_upload(file: UploadFile, upload_fn: Callable[[str], str]) -> str:
    """Read, validate, and temp-save *file*, call ``upload_fn(tmp_path)``, then clean up.

    *upload_fn* should be a closure/partial with all upload-specific arguments
    (school, logo_type, submission_id, etc.) already bound except the local file path.
    The file must really be an allowed image (see :func:`sniff_image`), whatever it claims to be;
    the temp file gets the extension of what it is. The upload runs in a worker thread so it
    doesn't stall other requests. The temp file is removed whether or not the upload succeeds.
    """
    contents = await file.read()
    validate_upload(file.content_type, len(contents))
    _, extension = sniff_image(contents)
    tmp_path = save_temp(file.filename, contents, suffix=extension)
    try:
        return await asyncio.to_thread(upload_fn, tmp_path)
    except ImageStorageNotConfigured as exc:
        _log.error("%s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Image storage isn't set up"
        ) from exc
    finally:
        os.unlink(tmp_path)


def delete_images(paths: list[str]) -> None:
    """Delete stored images (best effort: a failure is logged, not raised), only the engine's under
    ``engine/`` (never the archive's; anything else is left alone)."""
    for path in paths:
        if is_r2_path(path):
            delete_r2(path)


# ------------------------------------------------------------------ Cloudflare R2
# The sizes the site uses, each the image's longest side (a smaller image isn't enlarged), as WebP: 512
# lossless (the share images are drawn from it), the rest lossy. The uniform archive makes the same set.
IMAGE_SIZES = (96, 160, 192, 320, 512)
_LOSSLESS_SIZE = 512
_WEBP_QUALITY = 90
R2_PREFIXES = ("engine/", "archive/")
# The name the engine's own image downloads send (the share-image worker's helmets, check_r2). Cloudflare's
# bot protection on images.unisdatabase.com refuses Python's default "Python-urllib/3.x".
ENGINE_USER_AGENT = "mshsfootball-engine (+https://mshsfootball.com)"
_ENGINE_PREFIX = "engine/"
_IMMUTABLE = "public, max-age=31536000, immutable"  # a changed image gets a new key (its hash)
_CONTENT_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}


def is_r2_path(path: str | None) -> bool:
    """Whether a stored image path is on R2 (the engine's or the archive's)."""
    return bool(path) and path.startswith(R2_PREFIXES)


def image_base_url() -> str:
    """Where R2 images are served from (``IMAGE_BASE_URL``, e.g. https://images.unisdatabase.com)."""
    return os.environ.get("IMAGE_BASE_URL", "").rstrip("/")


def sized_file(width: int) -> str:
    """The file under an R2 prefix for an image *width* px across: the smallest size made that's at least
    that big, else the original."""
    return next((f"{size}.webp" for size in IMAGE_SIZES if size >= width), "original.png")


class ImageStorageNotConfigured(RuntimeError):
    """The R2 settings aren't all set."""


@lru_cache(maxsize=1)
def _r2_client_for(account_id: str, key_id: str, secret: str):
    """An S3 client for R2 account *account_id* (cached: building one is slow)."""
    return boto3.client(
        "s3",
        endpoint_url=f"https://{account_id}.r2.cloudflarestorage.com",
        aws_access_key_id=key_id,
        aws_secret_access_key=secret,
        region_name="auto",
    )


def _r2() -> tuple:
    """``(client, bucket)`` from the R2 settings; ImageStorageNotConfigured when any is missing."""
    names = ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET")
    values = [os.environ.get(n, "") for n in names]
    missing = [n for n, v in zip(names, values, strict=True) if not v]
    if missing:
        raise ImageStorageNotConfigured(f"Image storage isn't set up: {', '.join(missing)} missing")
    return _r2_client_for(*values[:3]), values[3]


def content_hash(contents: bytes) -> str:
    """The first 8 hex characters of *contents*' sha256: the ``{hash}`` part of a key, so a changed image
    gets a new key and every file can be cached forever."""
    return hashlib.sha256(contents).hexdigest()[:8]


def renditions(contents: bytes) -> dict[str, tuple[bytes, str]]:
    """*contents* (an image already checked by :func:`sniff_image`) as the files stored for it:
    ``original.png`` (upright, transparency kept) and a WebP for each of IMAGE_SIZES, by its longest
    side, never enlarged. ``{file name: (bytes, content type)}``."""
    with Image.open(io.BytesIO(contents)) as opened:
        img = ImageOps.exif_transpose(opened)
        img.load()
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGBA")
    out: dict[str, tuple[bytes, str]] = {}
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    out["original.png"] = (buf.getvalue(), "image/png")
    for size in IMAGE_SIZES:
        copy = img.copy()
        copy.thumbnail((size, size), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        if size == _LOSSLESS_SIZE:
            copy.save(buf, format="WEBP", lossless=True)
        else:
            copy.save(buf, format="WEBP", quality=_WEBP_QUALITY)
        out[f"{size}.webp"] = (buf.getvalue(), "image/webp")
    return out


def _put(key: str, body: bytes, content_type: str) -> None:
    """Write one object to the bucket, cacheable forever."""
    client, bucket = _r2()
    client.put_object(Bucket=bucket, Key=key, Body=body, ContentType=content_type, CacheControl=_IMMUTABLE)


def store_image(local_path: str, key_base: str) -> str:
    """Store the image at *local_path* under ``{key_base}/{hash}/`` (its original and sizes) and return
    that prefix, the path to keep in the DB."""
    with open(local_path, "rb") as f:
        contents = f.read()
    prefix = f"{key_base}/{content_hash(contents)}/"
    for name, (body, content_type) in renditions(contents).items():
        _put(prefix + name, body, content_type)
    return prefix


def copy_r2(prefix: str, key_base: str) -> str:
    """Copy the image under R2 *prefix* (its original and sizes, as the uniform archive stores them too) to
    ``{key_base}/{hash}/``, server side, and return the new prefix. *hash* is the first 8 hex characters of the
    one in *prefix*, as a new upload's would be. Used to keep our own copy of a drawing the archive dropped."""
    hash8 = prefix.rstrip("/").rsplit("/", 1)[-1][:8]
    new = f"{key_base}/{hash8}/"
    client, bucket = _r2()
    for name in ("original.png", *(f"{n}.webp" for n in IMAGE_SIZES)):
        client.copy_object(
            Bucket=bucket,
            Key=new + name,
            CopySource={"Bucket": bucket, "Key": prefix + name},
            CacheControl=_IMMUTABLE,
            ContentType="image/png" if name.endswith(".png") else "image/webp",
            MetadataDirective="REPLACE",
        )
    return new


def store_original(local_path: str, key_base: str) -> str:
    """Store the file at *local_path* as it is, at ``{key_base}/original{ext}``, and return that key."""
    ext = os.path.splitext(local_path)[1].lower() or ".png"
    with open(local_path, "rb") as f:
        contents = f.read()
    key = f"{key_base}/original{ext}"
    _put(key, contents, _CONTENT_TYPES.get(ext, "application/octet-stream"))
    return key


def delete_r2(path: str) -> None:
    """Delete an engine image from R2: every file under a prefix, or one key (best effort). Never
    anything outside ``engine/``: the archive's images are the uniform archive's to delete."""
    if not path.startswith(_ENGINE_PREFIX):
        return
    try:
        client, bucket = _r2()
        if path.endswith("/"):
            listed = client.list_objects_v2(Bucket=bucket, Prefix=path)
            keys = [{"Key": o["Key"]} for o in listed.get("Contents", [])]
            if keys:
                client.delete_objects(Bucket=bucket, Delete={"Objects": keys, "Quiet": True})
        else:
            client.delete_object(Bucket=bucket, Key=path)
    except Exception as exc:  # noqa: BLE001 - a failed delete leaves a file behind, nothing worse
        _log.warning("r2: couldn't delete %s: %s", path, exc)


def delete_replaced(old: str | None, new: str | None) -> None:
    """Delete *old*, an image just replaced by *new*, when it's the engine's and not the same path."""
    if old and old != new and old.startswith(_ENGINE_PREFIX):
        delete_r2(old)


def upload_helmet(local_path: str, helmet_id: int, image_type: str, shell: str | None = None) -> str:
    """Store a helmet design's image and return the prefix to keep in the DB: one *shell*'s drawing facing
    *image_type* (``left``/``right``) at ``engine/helmets/{helmet_id}/{shell}/{view}/{hash}/``, or its
    ``photo`` at ``engine/helmets/{helmet_id}/photo/{hash}/``."""
    where = f"{shell}/{image_type}" if shell else image_type
    return store_image(local_path, f"engine/helmets/{helmet_id}/{where}")


def upload_team_logo(local_path: str, team_logo_id: int) -> str:
    """Store a published logo and return the prefix to keep in team_logos.image_url:
    ``engine/logos/{team_logo_id}/{hash}/``."""
    return store_image(local_path, f"engine/logos/{team_logo_id}")


def upload_submission_image(local_path: str, submission_id: int, index: int = 0) -> str:
    """Store one of a submission's reference images as it was uploaded and return its key:
    ``engine/submissions/{submission_id}/{index}/original.{ext}``. Only moderators see these, at full size;
    they're never published (a moderator makes the real asset)."""
    return store_original(local_path, f"engine/submissions/{submission_id}/{index}")


def logo_url(path: str) -> str:
    """The full URL of a stored image path: an R2 prefix's ``original.png``, or an R2 key as it is. A full URL
    passes through. Anything else (an empty value, or a path from before R2 that was never moved) gives "", so
    the site draws no image (a helmet in the team's colors) rather than a broken one."""
    if not path:
        return ""
    if path.startswith("http"):
        return path
    if is_r2_path(path):
        return f"{image_base_url()}/{path}" + ("original.png" if path.endswith("/") else "")
    _warn_not_on_r2(path)
    return ""


@lru_cache(maxsize=256)
def _warn_not_on_r2(path: str) -> None:
    """Log, once per path, a stored image path that isn't on R2 (and so isn't shown)."""
    _log.warning("Image path %r isn't on R2: not shown", path)
