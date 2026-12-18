#!/bin/sh
# Start the whole stack in a separate project, without published ports, and
# exchange messages through it. Then back it up, and restore it on new volumes.
# Usage: tests/e2e.sh [MODOBOA_IMAGE MODOBOA_VERSION]
set -eu

cd "$(dirname "$0")/.."
tmp=$(mktemp -d)

# Also read by backup.sh and restore.sh
export COMPOSE_PROJECT_NAME=modoboa-e2e
export COMPOSE_ENV_FILES="$tmp/env"
export COMPOSE_FILE=compose.yaml:tests/compose.test.yaml

compose() {
    docker compose --profile test "$@"
}

cleanup() {
    status=$?
    if [ $status -ne 0 ]; then
        compose ps -a || true
        compose logs --no-color --tail 60 || true
    fi
    compose down -v --remove-orphans >/dev/null 2>&1 || true
    rm -rf "$tmp"
    exit $status
}
trap cleanup EXIT

ENV_FILE="$tmp/env" ./setup.sh mail.example.test
if [ $# -eq 2 ]; then
    sed -i "s#^MODOBOA_VERSION=.*#MODOBOA_IMAGE=$1\nMODOBOA_VERSION=$2#" "$tmp/env"
fi

compose build --quiet
# Starts every service, and waits for them to be healthy
compose run --rm --use-aliases tester
for service in $(compose config --services | grep -vx -e init -e prepare -e tester); do
    if [ "$(compose ps --status running -q "$service" | wc -l)" -ne 1 ]; then
        echo "$service is not running" >&2
        exit 1
    fi
done

# The filter of fail2ban must find the refused logins, all of them with the
# address of the tester
docker build -q -t modoboa-e2e-fail2ban - >/dev/null <<'EOF'
FROM debian:trixie-slim
RUN apt-get update && apt-get install -y --no-install-recommends fail2ban
EOF
mkdir "$tmp/logs"
expected=
for service in api dovecot postfix radicale; do
    # Same prefix as in the journal of the host
    compose logs --no-log-prefix "$service" |
        sed "s/^/host modoboa-docker-$service-1[1]: /" >"$tmp/logs/$service"
    found=$(docker run --rm -v "$tmp/logs:/logs:ro" \
        -v "$PWD/fail2ban/filter.d:/etc/fail2ban/filter.d:ro" modoboa-e2e-fail2ban \
        fail2ban-regex -d '{NONE}' -o ip "/logs/$service" modoboa-docker | sort -u)
    expected=${expected:-$found}
    if [ "$(echo "$found" | grep -c .)" -ne 1 ] || [ "$found" != "$expected" ]; then
        echo "fail2ban: wrong addresses for $service: $found" >&2
        exit 1
    fi
done

./backup.sh "$tmp/backup"
compose down -v --remove-orphans
mv "$tmp/env" "$tmp/env.old"  # restored from the backup
./restore.sh "$tmp/backup"
compose run --rm --use-aliases -e TESTS=check_restored tester
echo "OK"
