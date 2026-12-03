#!/bin/sh
set -eu
. /usr/local/bin/backup-common.sh
[ "$#" -eq 2 ] || { echo "Usage: restore.sh ARCHIVE NEW_DATABASE" >&2; exit 1; }
archive=$1
target=$2
valid_database_name "$target" || { echo "Invalid database name" >&2; exit 1; }
case "$target" in
    "$POSTGRES_DB"|postgres|template0|template1)
        echo "Use a new database name; restoring over the application database is forbidden" >&2
        exit 1 ;;
esac
verify_backup "$archive" || { echo "Backup checksum or archive validation failed" >&2; exit 1; }
export PGPASSWORD="$POSTGRES_PASSWORD"
# createdb fails if the target already exists; no --clean or DROP is used.
createdb --host=127.0.0.1 --username="$POSTGRES_USER" --template=template0 -- "$target"
pg_restore --host=127.0.0.1 --username="$POSTGRES_USER" --dbname="$target" \
    --single-transaction --exit-on-error --no-owner --no-privileges "$archive"
printf 'Restored %s into %s\n' "$archive" "$target"
