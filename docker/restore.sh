#!/usr/bin/env bash
# Restore a backup made by backup.sh. The site must be running; on a new
# server, start it first.
#
#   bash docker/restore.sh --check hub-db-....sql.gz
#       Load it into a spare database, show what's in it, and delete the spare.
#       The site isn't touched. Do this now and then.
#
#   bash docker/restore.sh hub-db-....sql.gz hub-media-....tar.gz
#       Replace the site's data. Leave out the second file to keep the uploads.
#       The old database is kept as <name>_before_restore until the next one.
set -euo pipefail
. "$(dirname "$0")/containers.sh"

usage() { sed -n '2,14s/^# \{0,1\}//p' "$0" >&2; exit 1; }
check=no; yes=no
while [ $# -gt 0 ]; do
    case "$1" in
        --check) check=yes ;;
        --yes) yes=yes ;;  # don't ask; for scripts
        -*) usage ;;
        *) break ;;
    esac
    shift
done
[ $# -ge 1 ] && [ $# -le 2 ] || usage
dump="$1"; media="${2:-}"
gzip -t "$dump"
[ -z "$media" ] || tar tzf "$media" > /dev/null

db=$(container db)
web=$(container web)
in_db() { docker exec -i -e PGOPTIONS='-c client_min_messages=warning' "$db" sh -c "$1"; }
sql() { printf '%s\n' "$1" | in_db 'psql -qAt -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" postgres'; }
name=$(in_db 'printf %s "$POSTGRES_DB"')
spare="${name}_restoring"

# Load into a spare database first, and stop at the first error, so a bad
# backup can't harm the live one.
sql "DROP DATABASE IF EXISTS \"$spare\";"
sql "CREATE DATABASE \"$spare\";"
in_spare() { in_db "psql -qAt -v ON_ERROR_STOP=1 --single-transaction -U \"\$POSTGRES_USER\" \"$spare\""; }
bad_backup() {
    sql "DROP DATABASE \"$spare\";"
    echo "This backup is damaged or empty. The site is unchanged." >&2
    exit 1
}
gzip -dc "$dump" | in_spare > /dev/null || bad_backup
contents=$(in_spare <<'SQL'
SELECT '  accounts: ' || count(*) FROM auth_user;
SELECT '  creators: ' || count(*) FROM creators_creatorprofile;
SELECT '  venues: ' || count(*) FROM venues_venueprofile;
SELECT '  events: ' || count(*) FROM events_event;
SELECT '  newest account: ' || coalesce(max(date_joined)::text, 'none') FROM auth_user;
SQL
) || bad_backup
echo "The backup contains:"
echo "$contents"

if [ "$check" = yes ]; then
    sql "DROP DATABASE \"$spare\";"
    echo "It loads without errors. The site is unchanged."
    exit 0
fi

if [ "$yes" = no ]; then
    printf 'Replace the data of the running site "%s" with this? Type yes: ' "$project"
    read -r answer
    if [ "$answer" != yes ]; then
        sql "DROP DATABASE \"$spare\";"
        echo "Nothing changed."
        exit 1
    fi
fi

worker=$(container worker)
if [ -n "$media" ]; then
    # Archives made with the older documented command start at app/media.
    top=/app
    [ "$(tar tzf "$media" | sed -n '1s#/.*##p')" = media ] || top=/
    docker exec -i "$web" tar xzf - -C "$top" < "$media"
fi
docker stop "$worker" "$web" > /dev/null
trap 'docker start "$web" "$worker" > /dev/null' EXIT
sql "DROP DATABASE IF EXISTS \"${name}_before_restore\";"
sql "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname IN ('$name', '$spare');" > /dev/null
sql "ALTER DATABASE \"$name\" RENAME TO \"${name}_before_restore\";"
sql "ALTER DATABASE \"$spare\" RENAME TO \"$name\";"

# Starting web also migrates a backup from an older version.
docker start "$web" > /dev/null
echo "Restored. Waiting for the site to start..."
for _ in $(seq 60); do
    [ "$(docker inspect -f '{{.State.Health.Status}}' "$web")" = healthy ] && break
    sleep 3
done
[ "$(docker inspect -f '{{.State.Health.Status}}' "$web")" = healthy ] \
    || { echo "The site did not start. See: docker logs $web" >&2; exit 1; }
# Redis still holds answers worked out from the old data.
if ! message=$(docker exec "$web" python manage.py shell -c 'from django.core.cache import cache; cache.clear()' 2>&1); then
    echo "$message" >&2
    echo "Restored, but the cache could not be cleared. Restart redis." >&2
fi
trap - EXIT
docker start "$worker" > /dev/null
echo "Done. The old database is kept as ${name}_before_restore."
