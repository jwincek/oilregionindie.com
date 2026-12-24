#!/usr/bin/env bash
# Boot the production stack from scratch, run the first-deploy steps from
# DEPLOYMENT-CHECKLIST.md, and check that the site answers. CI runs this.
#
# To run it locally, use a fresh clone: it needs to write its own .env. The
# project name keeps its containers and volumes apart from any other stack.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ -e .env ]; then
    echo "Refusing to run: .env already exists. Use a fresh clone." >&2
    exit 1
fi

export HUB_PORT="${HUB_PORT:-8080}"
dc() { docker compose -p oilregion-smoke -f docker-compose.prod.yml -f docker-compose.server.yml "$@"; }
manage() { dc exec -T web python manage.py "$@"; }

cleanup() {
    status=$?
    if [ "$status" -ne 0 ]; then
        dc ps -a || true
        dc logs --tail 80 || true
    fi
    dc down -v --timeout 5 || true
    rm -f .env
    exit "$status"
}
trap cleanup EXIT

cat > .env <<'ENV'
DJANGO_SECRET_KEY=smoke-test-only-0123456789-abcdefghijklmnopqrstuvwxyz
DJANGO_DEBUG=False
DJANGO_ALLOWED_HOSTS=hub.example.com
WAGTAILADMIN_BASE_URL=https://hub.example.com
POSTGRES_PASSWORD=smoke
DATABASE_URL=postgres://oilregion:smoke@db:5432/oilregion
REDIS_URL=redis://redis:6379/0
EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend
FEATURE_COMMERCE=False
ENV

dc up -d --build --wait --wait-timeout 240

dc exec -T -e DJANGO_SUPERUSER_PASSWORD=smoke-test-pass web \
    python manage.py createsuperuser --noinput --username smoke --email smoke@example.com
manage seed_data --pages
manage set_wagtail_site
manage setup_schedules
manage update_index

expect() {  # expect <status> <path>
    got=$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 \
        -H 'Host: hub.example.com' -H 'X-Forwarded-Proto: https' "http://127.0.0.1:${HUB_PORT}$2")
    echo "$2 -> $got"
    [ "$got" = "$1" ] || { echo "Expected $1 for $2" >&2; exit 1; }
}
for path in / /events/ /map/ '/search/?q=music' /accounts/login/ /cms/login/ /static/admin/css/base.css; do
    expect 200 "$path"
done

# Uploads are public; paid files must only go through the purchase check.
dc exec -T web sh -c 'mkdir -p media/commerce/downloads && echo x | tee media/smoke.txt > media/commerce/downloads/smoke.txt'
expect 200 /media/smoke.txt
expect 404 /media/commerce/downloads/smoke.txt

# Back up, lose something, and get it back.
export COMPOSE_PROJECT_NAME=oilregion-smoke
backups=$(mktemp -d)
bash docker/backup.sh "$backups"
bash docker/restore.sh --check "$backups"/hub-db-*.sql.gz
dc exec -T web rm media/smoke.txt
dc exec -T db psql -q -U oilregion oilregion -c "UPDATE auth_user SET username = 'lost'"
bash docker/restore.sh --yes "$backups"/hub-db-*.sql.gz "$backups"/hub-media-*.tar.gz
expect 200 /media/smoke.txt
[ "$(dc exec -T db psql -At -U oilregion oilregion -c 'SELECT username FROM auth_user')" = smoke ] \
    || { echo "The restore did not bring the account back" >&2; exit 1; }
if echo 'not a backup' | gzip > "$backups/bad.sql.gz" && bash docker/restore.sh --yes "$backups/bad.sql.gz"; then
    echo "A damaged backup was accepted" >&2; exit 1
fi
expect 200 /events/

# The worker has no health check, so make sure it isn't crash-looping.
worker=$(dc ps -q worker)
[ "$(docker inspect -f '{{.State.Running}} {{.RestartCount}}' "$worker")" = "true 0" ] \
    || { echo "The worker is not running steadily" >&2; exit 1; }

echo "Smoke test passed."
