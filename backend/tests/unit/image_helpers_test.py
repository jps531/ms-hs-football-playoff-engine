"""Tests for image URL assembly and the R2 upload helpers in image_helpers.py."""

import asyncio
import io
import os
from typing import cast
from unittest.mock import patch

import pytest
from fastapi import HTTPException, UploadFile
from PIL import Image

from backend.helpers import image_helpers
from backend.helpers.image_helpers import (
    IMAGE_SIZES,
    MAX_UPLOAD_FILE_BYTES,
    ImageStorageNotConfigured,
    _configure,
    content_hash,
    delete_images,
    delete_r2,
    delete_replaced,
    is_r2_path,
    logo_url,
    renditions,
    save_and_upload,
    save_temp,
    sized_file,
    sniff_image,
    upload_helmet,
    upload_submission_image,
    upload_team_logo,
    validate_upload,
)


def _image_bytes(fmt: str = "PNG", size: tuple[int, int] = (4, 4)) -> bytes:
    """A real, tiny image in *fmt*."""
    buf = io.BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(buf, format=fmt)
    return buf.getvalue()


PNG = _image_bytes()


class _FakeUploadFile:
    """Minimal stand-in for FastAPI's UploadFile, exposing only what save_and_upload reads."""

    def __init__(self, filename: str | None, content_type: str | None, contents: bytes):
        """Store the fields save_and_upload reads: filename, content_type, and raw bytes."""
        self.filename = filename
        self.content_type = content_type
        self._contents = contents

    async def read(self) -> bytes:
        """Return the fixed byte contents, mirroring UploadFile.read()."""
        return self._contents


def _fake_upload_file(filename: str | None, content_type: str | None, contents: bytes) -> UploadFile:
    """Build a _FakeUploadFile typed as UploadFile for passing to save_and_upload."""
    return cast(UploadFile, _FakeUploadFile(filename, content_type, contents))


@pytest.fixture
def cloudinary_env(monkeypatch):
    """Set required Cloudinary env vars for tests that call _configure."""
    monkeypatch.setenv("CLOUDINARY_CLOUD_NAME", "testcloud")
    monkeypatch.setenv("CLOUDINARY_API_KEY", "testkey")
    monkeypatch.setenv("CLOUDINARY_API_SECRET", "testsecret")


class TestConfigure:
    """_configure wires up the Cloudinary client from environment variables."""

    def test_calls_cloudinary_config_with_env_vars(self, cloudinary_env):
        """cloudinary.config is called with values read from the environment."""
        with patch("cloudinary.config") as mock_config:
            _configure()
        mock_config.assert_called_once_with(
            cloud_name="testcloud",
            api_key="testkey",
            api_secret="testsecret",
        )

    def test_missing_env_var_raises(self, monkeypatch):
        """KeyError is raised when a required env var is absent."""
        monkeypatch.delenv("CLOUDINARY_CLOUD_NAME", raising=False)
        monkeypatch.setenv("CLOUDINARY_API_KEY", "testkey")
        monkeypatch.setenv("CLOUDINARY_API_SECRET", "testsecret")
        with pytest.raises(KeyError):
            _configure()


class FakeS3:
    """An S3 client that keeps objects in memory and records calls (put, list, delete)."""

    def __init__(self, fail: bool = False):
        """Start empty; *fail* makes every call raise."""
        self.objects: dict[str, dict] = {}
        self.fail = fail

    def put_object(self, Bucket, Key, Body, ContentType, CacheControl):  # noqa: N803 - boto3's names
        """Keep the object."""
        if self.fail:
            raise RuntimeError("r2 down")
        self.objects[Key] = {"Bucket": Bucket, "Body": Body, "ContentType": ContentType, "CacheControl": CacheControl}

    def list_objects_v2(self, Bucket, Prefix):  # noqa: N803
        """The objects under *Prefix*."""
        if self.fail:
            raise RuntimeError("r2 down")
        return {"Contents": [{"Key": k} for k in self.objects if k.startswith(Prefix)]}

    def delete_objects(self, Bucket, Delete):  # noqa: N803
        """Drop the listed objects."""
        for o in Delete["Objects"]:
            self.objects.pop(o["Key"], None)

    def delete_object(self, Bucket, Key):  # noqa: N803
        """Drop one object."""
        if self.fail:
            raise RuntimeError("r2 down")
        self.objects.pop(Key, None)


@pytest.fixture
def s3(monkeypatch):
    """A FakeS3 standing in for R2, bucket "bucket"."""
    fake = FakeS3()
    monkeypatch.setattr(image_helpers, "_r2", lambda: (fake, "bucket"))
    return fake


def _write(tmp_path, contents: bytes, name: str = "up.png") -> str:
    """Write *contents* to a temp file and return its path."""
    path = tmp_path / name
    path.write_bytes(contents)
    return str(path)


def _rgba_png(size: tuple[int, int]) -> bytes:
    """A PNG with transparency, *size* px."""
    buf = io.BytesIO()
    Image.new("RGBA", size, (200, 30, 30, 128)).save(buf, format="PNG")
    return buf.getvalue()


class TestRenditions:
    """renditions: the original as PNG and a WebP per size, by the longest side, never enlarged."""

    def test_every_size_by_the_longest_side(self):
        """A tall 678x808 drawing: each WebP's height is its size; the width follows."""
        files = renditions(_rgba_png((678, 808)))
        assert list(files) == ["original.png", *(f"{n}.webp" for n in IMAGE_SIZES)]
        for n in IMAGE_SIZES:
            with Image.open(io.BytesIO(files[f"{n}.webp"][0])) as img:
                assert img.format == "WEBP" and max(img.size) == n
                assert img.mode == "RGBA"  # transparency kept
        with Image.open(io.BytesIO(files["original.png"][0])) as img:
            assert img.format == "PNG" and img.size == (678, 808)

    def test_a_small_image_is_never_enlarged(self):
        """A 100x80 image stays 100x80 in the 160, 192, 320 and 512 files."""
        files = renditions(_rgba_png((100, 80)))
        for n in (160, 192, 320, 512):
            with Image.open(io.BytesIO(files[f"{n}.webp"][0])) as img:
                assert img.size == (100, 80)
        with Image.open(io.BytesIO(files["96.webp"][0])) as img:
            assert max(img.size) == 96

    def test_512_is_lossless(self):
        """512.webp keeps every pixel of a 512px image; the smaller ones are lossy."""
        buf = io.BytesIO()
        noisy = Image.effect_noise((512, 512), 64).convert("RGB")
        noisy.save(buf, format="PNG")
        files = renditions(buf.getvalue())
        with Image.open(io.BytesIO(files["512.webp"][0])) as img:
            assert list(img.convert("RGB").getdata()) == list(noisy.getdata())

    def test_a_jpeg_becomes_a_png_original(self):
        """Whatever was uploaded, the original kept is a PNG."""
        files = renditions(_image_bytes("JPEG", (40, 30)))
        assert files["original.png"][1] == "image/png"
        assert files["96.webp"][1] == "image/webp"


class TestStoreUploads:
    """The upload functions write to engine/ keys, with the original's hash in the prefix."""

    def test_a_drawing_goes_under_its_design_shell_and_view(self, s3, tmp_path):
        """upload_helmet writes six files under engine/helmets/{id}/{shell}/{view}/{hash}/, cacheable forever."""
        contents = _rgba_png((60, 70))
        prefix = upload_helmet(_write(tmp_path, contents), helmet_id=33, image_type="right", shell="speedflex")
        assert prefix == f"engine/helmets/33/speedflex/right/{content_hash(contents)}/"
        assert sorted(s3.objects) == sorted(prefix + f for f in ["original.png", *(f"{n}.webp" for n in IMAGE_SIZES)])
        assert {o["CacheControl"] for o in s3.objects.values()} == {"public, max-age=31536000, immutable"}
        assert {o["Bucket"] for o in s3.objects.values()} == {"bucket"}

    def test_a_photo_has_no_shell(self, s3, tmp_path):
        """A design's photo goes under engine/helmets/{id}/photo/{hash}/."""
        contents = _rgba_png((20, 20))
        assert upload_helmet(_write(tmp_path, contents), helmet_id=33, image_type="photo") == (
            f"engine/helmets/33/photo/{content_hash(contents)}/"
        )

    def test_a_logo_goes_under_its_row(self, s3, tmp_path):
        """upload_team_logo writes under engine/logos/{id}/{hash}/."""
        contents = _rgba_png((20, 20))
        assert (
            upload_team_logo(_write(tmp_path, contents), team_logo_id=7) == f"engine/logos/7/{content_hash(contents)}/"
        )

    def test_a_changed_image_gets_a_new_prefix(self, s3, tmp_path):
        """Two different images for the same view get different prefixes, so a cached file is never stale."""
        a = upload_helmet(_write(tmp_path, _rgba_png((20, 20)), "a.png"), helmet_id=1, image_type="left", shell="speed")
        b = upload_helmet(_write(tmp_path, _rgba_png((21, 20)), "b.png"), helmet_id=1, image_type="left", shell="speed")
        assert a != b

    def test_a_submission_image_is_kept_as_uploaded(self, s3, tmp_path):
        """A submission's reference image is stored byte for byte, with its own extension."""
        contents = _image_bytes("JPEG", (30, 30))
        key = upload_submission_image(_write(tmp_path, contents, "ref.jpg"), submission_id=12, index=2)
        assert key == "engine/submissions/12/2/original.jpg"
        assert s3.objects[key]["Body"] == contents
        assert s3.objects[key]["ContentType"] == "image/jpeg"


class TestR2Settings:
    """Uploads need every R2 setting; without them they fail clearly."""

    def test_a_missing_setting_names_what_is_missing(self, monkeypatch):
        """_r2 raises ImageStorageNotConfigured naming the missing settings."""
        for name in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv("R2_BUCKET", "b")
        with pytest.raises(ImageStorageNotConfigured, match="R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY"):
            image_helpers._r2()

    def test_settings_build_a_client_on_the_account_endpoint(self, monkeypatch):
        """With every setting, the client points at the account's R2 endpoint, region auto."""
        for name, value in (
            ("R2_ACCOUNT_ID", "acct"),
            ("R2_ACCESS_KEY_ID", "k"),
            ("R2_SECRET_ACCESS_KEY", "s"),
            ("R2_BUCKET", "b"),
        ):
            monkeypatch.setenv(name, value)
        image_helpers._r2_client_for.cache_clear()
        with patch("boto3.client") as client:
            _, bucket = image_helpers._r2()
        assert bucket == "b"
        assert client.call_args.kwargs["endpoint_url"] == "https://acct.r2.cloudflarestorage.com"
        assert client.call_args.kwargs["region_name"] == "auto"
        image_helpers._r2_client_for.cache_clear()

    def test_an_upload_without_storage_is_a_503(self, monkeypatch):
        """save_and_upload turns missing storage settings into HTTP 503."""

        def unconfigured(_path):
            """Fail as an upload does without settings."""
            raise ImageStorageNotConfigured("R2_BUCKET missing")

        file = _fake_upload_file("x.png", "image/png", _image_bytes())
        with pytest.raises(HTTPException) as exc:
            asyncio.run(save_and_upload(file, unconfigured))
        assert exc.value.status_code == 503


class TestDeleting:
    """Only the engine's R2 images are deleted, never the archive's."""

    def test_a_prefix_deletes_every_file_under_it(self, s3, tmp_path):
        """delete_r2 on a prefix removes its original and sizes, and nothing else."""
        keep = upload_helmet(
            _write(tmp_path, _rgba_png((20, 20)), "k.png"), helmet_id=1, image_type="left", shell="speed"
        )
        gone = upload_helmet(
            _write(tmp_path, _rgba_png((22, 20)), "g.png"), helmet_id=1, image_type="right", shell="speed"
        )
        delete_r2(gone)
        assert not any(k.startswith(gone) for k in s3.objects)
        assert any(k.startswith(keep) for k in s3.objects)

    def test_a_key_deletes_that_file(self, s3, tmp_path):
        """delete_r2 on a full key removes that object."""
        key = upload_submission_image(_write(tmp_path, _image_bytes()), submission_id=3)
        delete_r2(key)
        assert key not in s3.objects

    def test_archive_and_cloudinary_paths_are_left_alone(self, s3):
        """The archive's images and older Cloudinary paths are never deleted from R2."""
        s3.objects["archive/marks/x/1/original.png"] = {}
        delete_r2("archive/marks/x/1/")
        delete_r2("helmets/left/Raleigh_2017_33")
        assert "archive/marks/x/1/original.png" in s3.objects

    def test_a_failed_delete_is_logged_not_raised(self, monkeypatch, caplog):
        """R2 being down leaves a file behind; it doesn't fail the request."""
        monkeypatch.setattr(image_helpers, "_r2", lambda: (FakeS3(fail=True), "bucket"))
        delete_r2("engine/logos/1/abcd1234/")
        assert "couldn't delete engine/logos/1/abcd1234/" in caplog.text

    def test_a_replaced_image_is_deleted_only_when_it_is_the_engines_and_different(self, monkeypatch):
        """delete_replaced deletes an old engine/ path, not the same path, an archive one or a Cloudinary one."""
        deleted = []
        monkeypatch.setattr(image_helpers, "delete_r2", deleted.append)
        delete_replaced("engine/logos/1/aaaa/", "engine/logos/1/bbbb/")
        delete_replaced("engine/logos/1/bbbb/", "engine/logos/1/bbbb/")
        delete_replaced("archive/marks/x/", "engine/logos/1/bbbb/")
        delete_replaced("logos/primary/Raleigh_1", "engine/logos/1/bbbb/")
        delete_replaced(None, "engine/logos/1/bbbb/")
        assert deleted == ["engine/logos/1/aaaa/"]

    def test_delete_images_sends_each_path_where_it_lives(self, monkeypatch):
        """R2 paths go to delete_r2; older paths to Cloudinary; full URLs nowhere."""
        r2, cloud = [], []
        monkeypatch.setattr(image_helpers, "delete_r2", r2.append)
        monkeypatch.setattr(image_helpers, "_delete_cloudinary", cloud.extend)
        delete_images(["engine/submissions/1/0/original.png", "logos/submissions/primary/X_1", "https://x/y.png", ""])
        assert r2 == ["engine/submissions/1/0/original.png"]
        assert cloud == ["logos/submissions/primary/X_1"]


class TestR2Paths:
    """Which stored paths are on R2, and which file a size asks for."""

    def test_is_r2_path(self):
        """engine/ and archive/ paths are R2; anything else isn't."""
        assert is_r2_path("engine/logos/1/aaaa/") and is_r2_path("archive/marks/x/")
        assert not is_r2_path("helmets/left/Raleigh_2017_33") and not is_r2_path("") and not is_r2_path(None)

    def test_sized_file_is_the_smallest_big_enough(self):
        """A width gets the smallest size made that's at least that big, else the original."""
        assert [sized_file(w) for w in (40, 96, 97, 160, 320, 512, 600)] == [
            "96.webp", "96.webp", "160.webp", "160.webp", "320.webp", "512.webp", "original.png",
        ]  # fmt: skip


class TestValidateUpload:
    """validate_upload rejects disallowed MIME types and oversized files."""

    def test_allowed_type_and_size_passes(self):
        """A recognised image type under the size limit raises nothing."""
        validate_upload("image/png", 1024)

    def test_oversized_file_raises_422(self):
        """A file over MAX_UPLOAD_FILE_BYTES raises HTTP 422."""
        with pytest.raises(HTTPException) as exc_info:
            validate_upload("image/png", MAX_UPLOAD_FILE_BYTES + 1)
        assert exc_info.value.status_code == 422

    def test_disallowed_mime_type_raises_422(self):
        """A MIME type outside the allowed set raises HTTP 422."""
        with pytest.raises(HTTPException) as exc_info:
            validate_upload("application/pdf", 1024)
        assert exc_info.value.status_code == 422

    def test_none_content_type_raises_422(self):
        """A missing content type (None) is treated as disallowed."""
        with pytest.raises(HTTPException):
            validate_upload(None, 1024)

    def test_size_exactly_at_limit_passes(self):
        """A file exactly at MAX_UPLOAD_FILE_BYTES is not considered oversized."""
        validate_upload("image/png", MAX_UPLOAD_FILE_BYTES)


class TestSaveTemp:
    """save_temp writes contents to a temp file and returns its path."""

    def test_writes_contents_to_returned_path(self):
        """The file at the returned path contains exactly the given bytes."""
        path = save_temp("photo.png", b"fake-image-bytes")
        try:
            with open(path, "rb") as f:
                assert f.read() == b"fake-image-bytes"
        finally:
            os.unlink(path)

    def test_suffix_derived_from_filename(self):
        """The temp file suffix matches the original filename's extension."""
        path = save_temp("helmet.webp", b"data")
        try:
            assert path.endswith(".webp")
        finally:
            os.unlink(path)

    def test_missing_filename_defaults_to_png_suffix(self):
        """A None/empty filename falls back to a .png suffix."""
        path = save_temp(None, b"data")
        try:
            assert path.endswith(".png")
        finally:
            os.unlink(path)


class TestSaveAndUpload:
    """save_and_upload reads, validates, temp-saves, uploads, and always cleans up."""

    def test_returns_upload_fn_result(self):
        """The return value is whatever upload_fn(tmp_path) returns."""
        file = _fake_upload_file("logo.png", "image/png", PNG)
        result = asyncio.run(save_and_upload(file, lambda path: "logos/primary/Taylorsville"))
        assert result == "logos/primary/Taylorsville"

    def test_upload_fn_receives_path_to_saved_contents(self):
        """upload_fn is called with a path whose contents match the uploaded file."""
        file = _fake_upload_file("logo.png", "image/png", PNG)
        seen_contents = {}

        def upload_fn(path: str) -> str:
            """Record the temp file's contents at upload time and return a fixed path."""
            with open(path, "rb") as f:
                seen_contents["data"] = f.read()
            return "ok"

        asyncio.run(save_and_upload(file, upload_fn))
        assert seen_contents["data"] == PNG

    def test_temp_file_removed_after_successful_upload(self):
        """The temp file no longer exists once save_and_upload returns."""
        file = _fake_upload_file("logo.png", "image/png", PNG)
        captured_path = {}

        def upload_fn(path: str) -> str:
            """Record the temp file path so the test can assert it's cleaned up."""
            captured_path["path"] = path
            return "ok"

        asyncio.run(save_and_upload(file, upload_fn))
        assert not os.path.exists(captured_path["path"])

    def test_temp_file_removed_even_when_upload_fn_raises(self):
        """The finally block cleans up the temp file even if upload_fn raises."""
        file = _fake_upload_file("logo.png", "image/png", PNG)
        captured_path = {}

        def upload_fn(path: str) -> str:
            """Record the temp file path, then raise to simulate an upload failure."""
            captured_path["path"] = path
            raise RuntimeError("upload failed")

        coro = save_and_upload(file, upload_fn)
        with pytest.raises(RuntimeError):
            asyncio.run(coro)
        assert not os.path.exists(captured_path["path"])

    def test_disallowed_content_type_raises_422_before_upload(self):
        """validate_upload rejects the file before upload_fn is ever called."""
        file = _fake_upload_file("doc.pdf", "application/pdf", b"data")

        def upload_fn(path: str) -> str:
            """Fail the test if called — validation should reject the file first."""
            raise AssertionError("upload_fn should not be called for a rejected file")

        coro = save_and_upload(file, upload_fn)
        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(coro)
        assert exc_info.value.status_code == 422


class TestLogoUrl:
    """logo_url assembles a full Cloudinary URL from a stored path."""

    def test_empty_string_passthrough(self):
        """Empty string returns empty string unchanged."""
        assert logo_url("") == ""

    def test_full_http_url_passthrough(self):
        """Legacy full http:// URLs are returned unchanged."""
        url = "http://cdn.maxpreps.com/logos/taylorsville.png"
        assert logo_url(url) == url

    def test_full_https_url_passthrough(self):
        """Legacy full https:// URLs are returned unchanged."""
        url = "https://cdn.maxpreps.com/logos/taylorsville.png"
        assert logo_url(url) == url

    def test_path_assembled_with_base_url(self, monkeypatch):
        """A bare path is prefixed with CLOUDINARY_BASE_URL."""
        monkeypatch.setenv("CLOUDINARY_BASE_URL", "https://res.cloudinary.com/mycloud/image/upload")
        assert logo_url("logos/primary/Taylorsville") == (
            "https://res.cloudinary.com/mycloud/image/upload/logos/primary/Taylorsville"
        )

    def test_trailing_slash_on_base_url_is_stripped(self, monkeypatch):
        """Trailing slash on CLOUDINARY_BASE_URL does not produce a double slash."""
        monkeypatch.setenv("CLOUDINARY_BASE_URL", "https://res.cloudinary.com/mycloud/image/upload/")
        assert logo_url("logos/primary/Taylorsville") == (
            "https://res.cloudinary.com/mycloud/image/upload/logos/primary/Taylorsville"
        )

    def test_missing_base_url_env_var(self, monkeypatch):
        """Missing CLOUDINARY_BASE_URL produces a leading-slash URL rather than raising."""
        monkeypatch.delenv("CLOUDINARY_BASE_URL", raising=False)
        assert logo_url("logos/primary/Taylorsville") == "/logos/primary/Taylorsville"


class TestLogoUrlR2:
    """logo_url on R2 paths."""

    def test_a_prefix_is_its_original(self, monkeypatch):
        """An R2 prefix becomes its original.png on IMAGE_BASE_URL."""
        monkeypatch.setenv("IMAGE_BASE_URL", "https://images.unisdatabase.com/")
        assert (
            logo_url("engine/logos/7/abcd1234/")
            == "https://images.unisdatabase.com/engine/logos/7/abcd1234/original.png"
        )
        assert logo_url("archive/marks/football/raleigh/x/1a2b3c4d/") == (
            "https://images.unisdatabase.com/archive/marks/football/raleigh/x/1a2b3c4d/original.png"
        )

    def test_a_key_is_itself(self, monkeypatch):
        """A full R2 key (a submission's image) is served as it is."""
        monkeypatch.setenv("IMAGE_BASE_URL", "https://images.unisdatabase.com")
        assert (
            logo_url("engine/submissions/1/0/original.jpg")
            == "https://images.unisdatabase.com/engine/submissions/1/0/original.jpg"
        )


class TestSniffImage:
    """sniff_image trusts the bytes, not the declared type."""

    @pytest.mark.parametrize(
        ("fmt", "mime", "ext"),
        [
            ("PNG", "image/png", ".png"),
            ("JPEG", "image/jpeg", ".jpg"),
            ("GIF", "image/gif", ".gif"),
            ("WEBP", "image/webp", ".webp"),
        ],
    )
    def test_allowed_formats_are_recognized(self, fmt, mime, ext):
        """Each allowed format comes back as its real type and extension."""
        assert sniff_image(_image_bytes(fmt)) == (mime, ext)

    @pytest.mark.parametrize("contents", [b"<html><script>alert(1)</script></html>", b"", b"%PDF-1.7 not an image"])
    def test_non_images_are_refused(self, contents):
        """A script or document declared as an image is refused with 422."""
        with pytest.raises(HTTPException) as exc_info:
            sniff_image(contents)
        assert exc_info.value.status_code == 422

    def test_other_image_formats_are_refused(self):
        """A real image in a format we don't take (BMP) is refused."""
        with pytest.raises(HTTPException):
            sniff_image(_image_bytes("BMP"))

    def test_huge_dimensions_are_refused(self):
        """An image too large in pixels to be a real photo is refused."""
        with patch("backend.helpers.image_helpers.MAX_UPLOAD_PIXELS", 10):
            with pytest.raises(HTTPException):
                sniff_image(_image_bytes(size=(4, 4)))

    def test_a_disguised_file_gets_its_real_extension(self):
        """A PNG uploaded as photo.exe is saved with .png, not .exe."""
        file = _fake_upload_file("photo.exe", "image/png", PNG)
        seen = {}

        def upload_fn(path: str) -> str:
            """Record the temp path."""
            seen["path"] = path
            return "ok"

        asyncio.run(save_and_upload(file, upload_fn))
        assert seen["path"].endswith(".png")


class TestCheckUpload:
    """check_upload: refuse a file before anything is stored, and leave a good one readable."""

    @staticmethod
    def _file(contents: bytes, content_type: str = "image/png") -> UploadFile:
        """An uploaded file with *contents*."""
        from starlette.datastructures import Headers

        return UploadFile(io.BytesIO(contents), filename="x.png", headers=Headers({"content-type": content_type}))

    def test_a_real_image_passes_and_can_be_read_again(self):
        """After the check the file reads from the start, so the upload gets every byte."""
        from backend.helpers.image_helpers import check_upload

        f = self._file(PNG)
        asyncio.run(check_upload(f))
        assert asyncio.run(f.read()) == PNG

    @pytest.mark.parametrize(("contents", "content_type"), [(b"<html></html>", "image/png"), (PNG, "text/html")])
    def test_a_disguised_or_mistyped_file_is_refused(self, contents, content_type):
        """The bytes and the declared type both have to be an allowed image."""
        from backend.helpers.image_helpers import check_upload

        with pytest.raises(HTTPException) as err:
            asyncio.run(check_upload(self._file(contents, content_type)))
        assert err.value.status_code == 422
