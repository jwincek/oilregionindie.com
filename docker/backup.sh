#!/usr/bin/env bash
# Back up the database and uploads. Safe to run while the site is up.
#
#   bash docker/backup.sh /backups
#
# KEEP_DAYS=30 also deletes this script's own files older than 30 days.
# On Coolify, or if you chose your own project name, set COMPOSE_PROJECT_NAME.
# The files hold people's personal data: keep copies encrypted, off the server.
set -euo pipefail
umask 077
. "$(dirname "$0")/containers.sh"

dir="${1:?Usage: bash docker/backup.sh <folder>}"
mkdir -p "$dir"
stamp=$(date +%Y%m%d-%H%M%S)
db=$(container db)
web=$(container web)

# Files get their real names only once complete, so a failed backup never
# looks like a good one.
trap 'rm -f "$dir"/*-"$stamp".*.partial' EXIT

docker exec "$db" sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' \
    | gzip > "$dir/hub-db-$stamp.sql.gz.partial"
docker exec "$web" tar czf - -C /app media > "$dir/hub-media-$stamp.tar.gz.partial"

for file in "hub-db-$stamp.sql.gz" "hub-media-$stamp.tar.gz"; do
    mv "$dir/$file.partial" "$dir/$file"
    echo "$dir/$file ($(du -h "$dir/$file" | cut -f1))"
done

if [ -n "${KEEP_DAYS:-}" ]; then
    find "$dir" -maxdepth 1 -type f \( -name 'hub-db-*.sql.gz' -o -name 'hub-media-*.tar.gz' \) \
        -mtime "+$KEEP_DAYS" -delete
fi
