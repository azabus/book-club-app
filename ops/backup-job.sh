#!/bin/sh
# Future Linux deployment: BACKUP_DIR must be the NAS mount used by Compose.
set -eu
trap 'code=$?; if [ "$code" -ne 0 ]; then echo "BOOK-CLUB BACKUP FAILED ($code)" >&2; fi' EXIT
: "${BACKUP_DIR:?Set the absolute path of the external backup mount}"
mountpoint -q "$BACKUP_DIR"
cd "$(dirname "$0")/.."
storage=$(docker compose ps -q storage)
actual=$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/backups"}}{{.Source}}{{end}}{{end}}' "$storage")
[ "$(realpath "$actual")" = "$(realpath "$BACKUP_DIR")" ]
docker compose exec -T storage backup.sh
docker compose exec -T storage prune.sh --dry-run
docker compose exec -T storage prune.sh --apply
