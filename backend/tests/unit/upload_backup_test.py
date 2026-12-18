"""Unit tests for backend.tools.upload_backup: stream a backup from stdin to the private backups bucket."""

import hashlib
import io

import pytest

from backend.tools import upload_backup

NAME = "mshsfootball-20261218-031701.sql.gz"


class FakeBucket:
    """An S3 client for one bucket that keeps uploads in memory; *short* stores one byte fewer than sent."""

    def __init__(self, short: bool = False):
        """Start empty."""
        self.objects: dict[str, dict] = {}
        self.short = short

    def upload_fileobj(self, Fileobj, Bucket, Key, ExtraArgs, Config):  # noqa: N803 - boto3's names
        """Read the stream to its end, as boto3 does, and keep it."""
        assert not Fileobj.seekable()
        body = b"".join(iter(lambda: Fileobj.read(5), b""))
        self.objects[Key] = {"Bucket": Bucket, "Body": body[:-1] if self.short else body, **ExtraArgs}

    def head_object(self, Bucket, Key):  # noqa: N803
        """The stored object's size."""
        return {"ContentLength": len(self.objects[Key]["Body"])}

    def delete_object(self, Bucket, Key):  # noqa: N803
        """Drop one object."""
        self.objects.pop(Key, None)


@pytest.fixture
def settings(monkeypatch):
    """Every backup setting set, with a public images bucket of a different name."""
    for name, value in {
        "R2_ACCOUNT_ID": "acct",
        "BACKUP_R2_ACCESS_KEY_ID": "key",
        "BACKUP_R2_SECRET_ACCESS_KEY": "secret",
        "BACKUP_R2_BUCKET": "mshs-backups",
        "R2_BUCKET": "unisdatabase-images",
    }.items():
        monkeypatch.setenv(name, value)


def _fake(monkeypatch, fake: FakeBucket) -> FakeBucket:
    """Make *fake* the client for the backups bucket."""
    monkeypatch.setattr(upload_backup, "_client", lambda: (fake, "mshs-backups"))
    return fake


def test_the_whole_dump_arrives_under_its_name(monkeypatch):
    """The stream is stored whole, as gzip, under the file's name; its size and sha256 come back."""
    fake = _fake(monkeypatch, FakeBucket())
    size, digest = upload_backup.upload(NAME, io.BytesIO(b"compressed dump bytes"))
    assert fake.objects[NAME]["Body"] == b"compressed dump bytes"
    assert fake.objects[NAME]["ContentType"] == "application/gzip"
    assert size == 21
    assert digest == hashlib.sha256(b"compressed dump bytes").hexdigest()


def test_a_short_upload_fails(monkeypatch):
    """When R2 holds fewer bytes than were read, the upload fails."""
    _fake(monkeypatch, FakeBucket(short=True))
    with pytest.raises(ValueError, match="R2 holds 3 bytes"):
        upload_backup.upload(NAME, io.BytesIO(b"dump"))


def test_an_empty_stream_fails_and_leaves_nothing(monkeypatch):
    """Nothing on stdin: a failure, and no empty object left in the bucket."""
    fake = _fake(monkeypatch, FakeBucket())
    with pytest.raises(ValueError, match="nothing arrived"):
        upload_backup.upload(NAME, io.BytesIO(b""))
    assert fake.objects == {}


@pytest.mark.parametrize("name", ["../etc.sql.gz", "dump.sql", "a/b-20261218.sql.gz", ""])
def test_only_backup_file_names_are_taken(monkeypatch, name):
    """A name backup_db.sh wouldn't write is refused before anything is sent."""
    fake = _fake(monkeypatch, FakeBucket())
    with pytest.raises(ValueError, match="isn't a backup's file name"):
        upload_backup.upload(name, io.BytesIO(b"dump"))
    assert fake.objects == {}


def test_missing_settings_are_named(monkeypatch, settings):
    """Without the token, the error names what's missing."""
    monkeypatch.delenv("BACKUP_R2_SECRET_ACCESS_KEY")
    with pytest.raises(upload_backup.BackupStorageNotConfigured, match="BACKUP_R2_SECRET_ACCESS_KEY missing"):
        upload_backup._client()


def test_the_public_images_bucket_is_refused(monkeypatch, settings):
    """Backups never go to the public images bucket, even when the settings say so."""
    monkeypatch.setenv("BACKUP_R2_BUCKET", "unisdatabase-images")
    with pytest.raises(upload_backup.BackupStorageNotConfigured, match="public images bucket"):
        upload_backup._client()


def test_the_client_uses_the_backup_token(monkeypatch, settings):
    """The client talks to the account's R2 endpoint with the backup token, not the images one."""
    seen = {}
    monkeypatch.setattr(upload_backup.boto3, "client", lambda service, **kwargs: seen.update(kwargs) or "client")
    assert upload_backup._client() == ("client", "mshs-backups")
    assert seen["endpoint_url"] == "https://acct.r2.cloudflarestorage.com"
    assert (seen["aws_access_key_id"], seen["aws_secret_access_key"]) == ("key", "secret")


def test_main_reports_success_and_failure(monkeypatch, capsys):
    """main exits 0 and says what it copied; 1 with the reason when the upload fails; 2 without a name."""
    _fake(monkeypatch, FakeBucket())
    monkeypatch.setattr(upload_backup.sys, "stdin", io.TextIOWrapper(io.BytesIO(b"dump")))
    assert upload_backup.main([NAME]) == 0
    assert f"copied {NAME} to the backup bucket (4 bytes" in capsys.readouterr().out
    _fake(monkeypatch, FakeBucket(short=True))
    monkeypatch.setattr(upload_backup.sys, "stdin", io.TextIOWrapper(io.BytesIO(b"dump")))
    assert upload_backup.main([NAME]) == 1
    assert "offsite copy FAILED: R2 holds 3 bytes" in capsys.readouterr().err
    assert upload_backup.main([]) == 2
