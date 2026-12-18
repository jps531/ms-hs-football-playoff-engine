"""Copy a database backup off the server: stream it from stdin to the private backups bucket on R2.

``scripts/backup_db.sh`` runs it after each night's dump, when ``BACKUP_R2_BUCKET`` is set in the env
file, passing the dump on stdin and the backup settings only to this one command:

    docker compose --env-file .env.local exec -T -e BACKUP_R2_BUCKET -e BACKUP_R2_ACCESS_KEY_ID \\
      -e BACKUP_R2_SECRET_ACCESS_KEY api python -m backend.tools.upload_backup NAME.sql.gz < NAME.sql.gz

The bucket is a private one of its own, not the public images bucket (``R2_BUCKET``), with its own token
(Object Read & Write on that bucket only). It's in the same Cloudflare account, ``R2_ACCOUNT_ID``. The
object's key is the file's name. Exit status 0 when the whole file arrived (R2's size matches what was
read); old copies are removed by the bucket's own lifecycle rule, not here.
"""

import hashlib
import os
import re
import sys
from typing import BinaryIO

import boto3
from boto3.s3.transfer import TransferConfig

# What backup_db.sh writes: NAME-YYYYMMDD-HHMMSS.sql.gz.
NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.sql\.gz$")
SETTINGS = ("R2_ACCOUNT_ID", "BACKUP_R2_ACCESS_KEY_ID", "BACKUP_R2_SECRET_ACCESS_KEY", "BACKUP_R2_BUCKET")
# 16 MB parts: a 120 MB dump is 8 of them, and at most 4 are held in memory at once.
TRANSFER = TransferConfig(multipart_chunksize=16 * 1024 * 1024, max_concurrency=4)


class BackupStorageNotConfigured(RuntimeError):
    """The backup bucket's settings aren't all set, or name the public images bucket."""


class _Counted:
    """A read-only, non-seekable stream that counts and hashes what's read through it."""

    def __init__(self, raw: BinaryIO):
        """Wrap *raw*."""
        self.raw = raw
        self.size = 0
        self.sha256 = hashlib.sha256()

    def read(self, n: int = -1) -> bytes:
        """Read up to *n* bytes, counting and hashing them."""
        chunk = self.raw.read(n)
        self.size += len(chunk)
        self.sha256.update(chunk)
        return chunk

    def seekable(self) -> bool:
        """Never: stdin can't be rewound, so the upload reads it once, in parts."""
        return False


def _client():
    """``(client, bucket)`` for the backup bucket; BackupStorageNotConfigured when a setting is missing or
    the bucket is the public images bucket."""
    values = [os.environ.get(n, "") for n in SETTINGS]
    missing = [n for n, v in zip(SETTINGS, values, strict=True) if not v]
    if missing:
        raise BackupStorageNotConfigured(f"Backup storage isn't set up: {', '.join(missing)} missing")
    account_id, key_id, secret, bucket = values
    if bucket == os.environ.get("R2_BUCKET"):
        raise BackupStorageNotConfigured(f"BACKUP_R2_BUCKET is the public images bucket ({bucket}); use a private one")
    client = boto3.client(
        "s3",
        endpoint_url=f"https://{account_id}.r2.cloudflarestorage.com",
        aws_access_key_id=key_id,
        aws_secret_access_key=secret,
        region_name="auto",
    )
    return client, bucket


def upload(name: str, source: BinaryIO) -> tuple[int, str]:
    """Upload *source* to the backup bucket as *name*, then check R2 holds every byte read: ``(size, sha256)``.
    ValueError for a name backup_db.sh wouldn't write, or an empty or short upload."""
    if not NAME_PATTERN.match(name):
        raise ValueError(f"{name!r} isn't a backup's file name (NAME-YYYYMMDD-HHMMSS.sql.gz)")
    client, bucket = _client()
    counted = _Counted(source)
    client.upload_fileobj(counted, bucket, name, ExtraArgs={"ContentType": "application/gzip"}, Config=TRANSFER)
    if counted.size == 0:
        client.delete_object(Bucket=bucket, Key=name)
        raise ValueError("nothing arrived on stdin")
    stored = client.head_object(Bucket=bucket, Key=name)["ContentLength"]
    if stored != counted.size:
        raise ValueError(f"R2 holds {stored} bytes of {name}, but {counted.size} were sent")
    return counted.size, counted.sha256.hexdigest()


def main(argv: list[str]) -> int:
    """Upload stdin as ``argv[0]``, printing the outcome; 0 when it arrived whole."""
    if len(argv) != 1:
        print("usage: python -m backend.tools.upload_backup NAME.sql.gz < NAME.sql.gz", file=sys.stderr)
        return 2
    try:
        size, digest = upload(argv[0], sys.stdin.buffer)
    except Exception as exc:  # noqa: BLE001 - report any failure, whatever it is
        print(f"offsite copy FAILED: {exc}", file=sys.stderr)
        return 1
    print(f"copied {argv[0]} to the backup bucket ({size} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
