#!/bin/sh
set -eu
. /usr/local/bin/backup-common.sh
umask 077
database=${1:-$POSTGRES_DB}
valid_database_name "$database" || { echo "Invalid database name" >&2; exit 1; }
directory=/backups/$database
mkdir -p "$directory"
tmp=$(mktemp "$directory/bookclub_$(date -u +%Y%m%dT%H%M%SZ)_XXXXXX")
trap 'rm -f -- "$tmp"' EXIT
export PGPASSWORD="$POSTGRES_PASSWORD"
pg_dump --host=127.0.0.1 --username="$POSTGRES_USER" --dbname="$database" \
    --format=custom --no-owner --no-privileges --file="$tmp"
pg_restore --list "$tmp" >/dev/null
archive=$tmp.dump
mv -- "$tmp" "$archive"
sha256sum "$archive" > "$archive.sha256.part"
mv -- "$archive.sha256.part" "$archive.sha256"
printf '%s\n' "$archive"
