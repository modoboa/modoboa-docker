#!/bin/sh
# Start the whole stack in a separate project, without published ports, and
# exchange messages through it.
# Usage: tests/e2e.sh [MODOBOA_IMAGE MODOBOA_VERSION]
set -eu

cd "$(dirname "$0")/.."
tmp=$(mktemp -d)

compose() {
    docker compose -p modoboa-e2e --env-file "$tmp/env" \
        -f compose.yaml -f tests/compose.test.yaml --profile test "$@"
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

compose build --quiet postfix
# Starts what the tests depend on, and waits for it to be healthy
compose run --rm --use-aliases tester
# Not needed by the tests above, but they must run too
compose up -d api worker scheduler
for service in api worker worker-dovecot scheduler policyd dovecot postfix; do
    if [ "$(compose ps --status running -q "$service" | wc -l)" -ne 1 ]; then
        echo "$service is not running" >&2
        exit 1
    fi
done
echo "OK"
