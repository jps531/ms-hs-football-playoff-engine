#!/bin/sh
# Nightly database backup: a compressed pg_dump of the app database, kept for
# KEEP_DAYS days. Run from the repo directory on the server, by cron:
#
#   17 3 * * * cd /home/ubuntu/ms-hs-football-playoff-engine && scripts/backup_db.sh >> /home/ubuntu/backups/backup.log 2>&1
#
# A backup on the same disk doesn't survive losing the server, so each one is
# also copied off it: to the private backups bucket on R2 when BACKUP_R2_BUCKET
# is set in the env file (backend/tools/upload_backup.py, run in the api
# container), and/or by OFFSITE_CMD, a command that takes the new file's path
# as its last argument. The bucket's lifecycle rule removes old copies there.
#
# Restore (into an empty database):
#   gunzip -c ~/backups/mshsfootball-YYYYMMDD-HHMMSS.sql.gz | \
#     docker compose --env-file .env.local --profile local-db exec -T db \
#     sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
set -eu

ENV_FILE="${ENV_FILE:-.env.local}"
BACKUP_DIR="${BACKUP_DIR:-$HOME/backups}"
KEEP_DAYS="${KEEP_DAYS:-14}"
NAME="${BACKUP_NAME:-mshsfootball}"

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"
umask 077
stamp=$(date -u +%Y%m%d-%H%M%S)
out="$BACKUP_DIR/$NAME-$stamp.sql.gz"
tmp="$out.partial"

# The db container already has POSTGRES_USER and POSTGRES_DB (and trusts its
# own socket), so no password passes through this script. Written to a
# .partial file first so a failed dump never looks like a good one.
docker compose --env-file "$ENV_FILE" --profile local-db exec -T db \
  sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
  | gzip -9 > "$tmp"
# pg_dump's exit status is lost in the pipe; a truncated dump lacks its last line.
if ! gunzip -c "$tmp" | tail -n 5 | grep -q 'PostgreSQL database dump complete'; then
  echo "$(date -u +%FT%TZ) backup FAILED: $tmp is incomplete" >&2
  rm -f "$tmp"
  exit 1
fi
mv "$tmp" "$out"
echo "$(date -u +%FT%TZ) backed up to $out ($(du -h "$out" | cut -f1))"

# A setting from the env file: its last NAME= line, without surrounding quotes.
env_value() {
  sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1 | sed -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'$/\1/"
}

offsite_failed=0
if [ -n "$(env_value BACKUP_R2_BUCKET)" ]; then
  # The bucket's token goes to this one command through the environment (never
  # its command line), and the dump through stdin.
  BACKUP_R2_BUCKET=$(env_value BACKUP_R2_BUCKET)
  BACKUP_R2_ACCESS_KEY_ID=$(env_value BACKUP_R2_ACCESS_KEY_ID)
  BACKUP_R2_SECRET_ACCESS_KEY=$(env_value BACKUP_R2_SECRET_ACCESS_KEY)
  export BACKUP_R2_BUCKET BACKUP_R2_ACCESS_KEY_ID BACKUP_R2_SECRET_ACCESS_KEY
  if docker compose --env-file "$ENV_FILE" exec -T \
      -e BACKUP_R2_BUCKET -e BACKUP_R2_ACCESS_KEY_ID -e BACKUP_R2_SECRET_ACCESS_KEY \
      api python -m backend.tools.upload_backup "$(basename "$out")" < "$out"; then
    :
  else
    echo "$(date -u +%FT%TZ) offsite copy FAILED: $out is only on this server" >&2
    offsite_failed=1
  fi
fi

if [ -n "${OFFSITE_CMD:-}" ]; then
  # shellcheck disable=SC2086 # OFFSITE_CMD is a command line on purpose
  if ! $OFFSITE_CMD "$out"; then
    echo "$(date -u +%FT%TZ) OFFSITE_CMD FAILED for $out" >&2
    offsite_failed=1
  fi
fi

find "$BACKUP_DIR" -name "$NAME-*.sql.gz" -mtime "+$KEEP_DAYS" -delete
exit "$offsite_failed"
