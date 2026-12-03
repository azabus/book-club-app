#!/bin/sh
set -eu
. /usr/local/bin/backup-common.sh
mode=${1:---dry-run}
directory=$(realpath "${2:-/backups/$POSTGRES_DB}")
case "$mode" in --dry-run|--apply) ;; *) echo "Usage: prune.sh [--dry-run|--apply] [DIRECTORY]" >&2; exit 1 ;; esac
case "$directory" in /backups|/backups/*) ;; *) echo "Cleanup is restricted to /backups" >&2; exit 1 ;; esac
list=$(mktemp)
trap 'rm -f -- "$list"' EXIT
find "$directory" -maxdepth 1 -type f -name 'bookclub_*.dump' | sort -r > "$list"
keep=
while IFS= read -r archive; do
    if verify_backup "$archive"; then keep=$archive; break; fi
done < "$list"
[ -n "$keep" ] || { echo "No valid backup; refusing cleanup" >&2; exit 1; }
printf 'KEEP %s\n' "$keep"
# -mtime +13 means at least fourteen complete days old.
find "$directory" -maxdepth 1 -type f -name 'bookclub_*.dump' -mtime +13 | sort > "$list"
while IFS= read -r archive; do
    [ "$archive" != "$keep" ] || continue
    printf 'DELETE %s\n' "$archive"
    if [ "$mode" = --apply ]; then rm -f -- "$archive" "$archive.sha256"; fi
done < "$list"
